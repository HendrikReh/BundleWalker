# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Writing the archive of a workspace."""

from __future__ import annotations

import os
import shutil
import stat
import zipfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from tempfile import mkstemp

from bundlewalker import __version__
from bundlewalker.backups.archive import copy_stream, verify_backup_archive
from bundlewalker.backups.manifest import (
    ARCHIVE_FORMAT,
    ARCHIVE_SCHEMA_VERSION,
    MANIFEST_NAME,
    MAX_BACKUP_ENTRIES,
    PAYLOAD_PREFIX,
    BackupFileRecord,
    BackupManifest,
    VerifiedBackup,
    canonical_relative_path,
    portable_path_component,
)
from bundlewalker.compatibility import CURRENT_WORKSPACE_FORMAT
from bundlewalker.errors import BackupError
from bundlewalker.files import NO_HARD_LINKS, flush_drive
from bundlewalker.transactions import QuiescentWorkspace, quiescent_workspace
from bundlewalker.workspace import CONFIG_FILENAME, Workspace


@dataclass(frozen=True, slots=True)
class _ManagedEntry:
    """A file or a directory of a workspace, and what it was when it was listed."""

    relative: str
    path: Path
    listed: os.stat_result

    @property
    def is_directory(self) -> bool:
        return stat.S_ISDIR(self.listed.st_mode)

    def require_unchanged(self, now: os.stat_result) -> None:
        if _state(now) != _state(self.listed):
            raise BackupError(f"managed path changed during the backup: {self.relative}")


def create_workspace_backup(
    workspace: Workspace,
    output: Path,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    bundlewalker_version: str = __version__,
) -> VerifiedBackup:
    with quiescent_workspace(workspace) as quiescent:
        return create_quiescent_backup(
            quiescent,
            output,
            clock=clock,
            bundlewalker_version=bundlewalker_version,
        )


def create_quiescent_backup(
    quiescent: QuiescentWorkspace,
    output: Path,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    bundlewalker_version: str = __version__,
) -> VerifiedBackup:
    """Write a verified archive of a workspace to a new path outside of it.

    It is built in a private file beside that path and gets its name when it is complete, so
    that no part of it is ever to be seen there.
    """
    workspace = quiescent.workspace
    if workspace.config.version != CURRENT_WORKSPACE_FORMAT:
        raise BackupError("workspace is not current")
    destination = _free_backup_output(output, workspace.root)
    created_at = clock()
    if created_at.utcoffset() is None:
        raise BackupError("backup clock must return a timezone-aware timestamp")
    temporary: Path | None = None
    try:
        entries = _managed_entries(workspace)
        byte_count = sum(entry.listed.st_size for entry in entries if not entry.is_directory)
        if shutil.disk_usage(destination.parent).free < byte_count:
            raise BackupError("backup destination has insufficient free space")
        descriptor, name = mkstemp(prefix=".bundlewalker-backup-", dir=destination.parent)
        temporary = Path(name)
        with os.fdopen(descriptor, "w+b") as file:
            with zipfile.ZipFile(file, "w") as archive:
                manifest = BackupManifest(
                    archive_format=ARCHIVE_FORMAT,
                    schema_version=ARCHIVE_SCHEMA_VERSION,
                    created_at=created_at.astimezone(UTC),
                    bundlewalker_version=bundlewalker_version,
                    workspace_format_version=workspace.config.version,
                    directories=_archive_directories(archive, entries),
                    files=_archive_files(archive, entries),
                )
                for entry in entries:
                    entry.require_unchanged(entry.path.lstat())
                archive.writestr(
                    _archive_info(MANIFEST_NAME), manifest.model_dump_json(indent=2) + "\n"
                )
            file.flush()
            os.fsync(descriptor)
        verified = verify_backup_archive(temporary)
        _publish_backup(temporary, destination)
    except OSError as exc:
        raise BackupError(f"workspace backup failed: {exc}") from exc
    finally:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
    return VerifiedBackup(destination, verified.archive_sha256, verified.manifest)


def _free_backup_output(output: Path, workspace_root: Path) -> Path:
    """Return where an archive is to be written, with every link on the way there followed."""
    try:
        requested = output.expanduser().absolute()
        destination = requested.resolve()
        if destination.is_relative_to(workspace_root.resolve()):
            raise BackupError("backup output must be outside the workspace")
        if requested.is_symlink() or destination.exists():
            raise BackupError("backup output already exists")
        if not destination.parent.is_dir():
            raise BackupError("backup output parent must be a directory")
    except (OSError, RuntimeError, ValueError) as exc:
        raise BackupError(f"backup output could not be inspected: {exc}") from exc
    return destination


def _managed_entries(workspace: Workspace) -> list[_ManagedEntry]:
    """List what a backup of a workspace holds, sorted by path.

    That is its configuration, its conventions, all that is in its raw and its wiki directory,
    and the directories on the way to these.
    """
    config = workspace.config
    roots = [
        PurePosixPath(path)
        for path in (CONFIG_FILENAME, config.conventions_file, config.raw_dir, config.wiki_dir)
    ]
    reserved = portable_path_component(".bundlewalker")
    if any(portable_path_component(root.parts[0]) == reserved for root in roots):
        raise BackupError("configured managed path overlaps reserved internal state")
    entries: dict[str, _ManagedEntry] = {}

    def add(path: Path) -> _ManagedEntry:
        entry = _managed_entry(path, path.relative_to(workspace.root).as_posix())
        entries[entry.relative] = entry
        return entry

    for root in roots:
        for parent in root.parents[:-1]:
            add(workspace.root / parent)
        pending = [workspace.root / root]
        while pending:
            # The state of a directory is taken before its names are. A name that is added
            # later changes that state, so the last comparison of all entries notices it.
            entry = add(pending.pop())
            if entry.is_directory:
                pending.extend(_names_in_directory(entry))
    if len(entries) > MAX_BACKUP_ENTRIES:
        raise BackupError(f"workspace has more than {MAX_BACKUP_ENTRIES} files and directories")
    return [entries[relative] for relative in sorted(entries)]


def _managed_entry(path: Path, relative: str) -> _ManagedEntry:
    try:
        canonical_relative_path(relative)
        relative.encode("utf-8")
    except ValueError as exc:
        raise BackupError(f"a backup cannot hold a file of this name: {relative!r}") from exc
    listed = path.lstat()
    if stat.S_ISLNK(listed.st_mode):
        raise BackupError(f"managed path is a symlink: {relative}")
    if not (stat.S_ISREG(listed.st_mode) or stat.S_ISDIR(listed.st_mode)):
        raise BackupError(f"managed path is not a regular file or directory: {relative}")
    return _ManagedEntry(relative, path, listed)


def _names_in_directory(entry: _ManagedEntry) -> list[Path]:
    """List a directory, or fail: what cannot be listed must not be missing without a word."""
    try:
        return [entry.path / name for name in os.listdir(entry.path)]
    except OSError as exc:
        raise BackupError(f"managed directory cannot be listed: {entry.relative}") from exc


def _archive_directories(
    archive: zipfile.ZipFile,
    entries: list[_ManagedEntry],
) -> tuple[str, ...]:
    directories = tuple(entry.relative for entry in entries if entry.is_directory)
    for relative in directories:
        archive.writestr(_archive_info(f"{PAYLOAD_PREFIX}{relative}/"), b"")
    return directories


def _archive_files(
    archive: zipfile.ZipFile,
    entries: list[_ManagedEntry],
) -> tuple[BackupFileRecord, ...]:
    return tuple(_archive_file(archive, entry) for entry in entries if not entry.is_directory)


def _archive_file(archive: zipfile.ZipFile, entry: _ManagedEntry) -> BackupFileRecord:
    """Copy a file into an archive, and fail unless it is and stays the one that was listed."""
    try:
        # Something else may have taken its place by now. A link is not followed, and a named
        # pipe is opened without waiting for somebody who writes to it.
        descriptor = os.open(entry.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            entry.require_unchanged(os.fstat(descriptor))
            info = _archive_info(f"{PAYLOAD_PREFIX}{entry.relative}")
            with archive.open(info, "w", force_zip64=True) as member:
                size, sha256 = copy_stream(source, member)
            entry.require_unchanged(os.fstat(descriptor))
    except OSError as exc:
        raise BackupError(f"workspace backup failed at {entry.relative}: {exc}") from exc
    if size != entry.listed.st_size:
        raise BackupError(f"managed file was not read to its end: {entry.relative}")
    return BackupFileRecord(path=entry.relative, size=size, sha256=sha256)


def _state(metadata: os.stat_result) -> tuple[int, int, int, int, int, int, int]:
    return (
        metadata.st_mode,
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_nlink,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _archive_info(name: str) -> zipfile.ZipInfo:
    """Describe a member so that the same workspace always makes the same archive."""
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.create_system = 3
    if info.is_dir():
        info.external_attr = (stat.S_IFDIR | 0o700) << 16
        info.compress_type = zipfile.ZIP_STORED
    else:
        info.external_attr = (stat.S_IFREG | 0o600) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
    return info


def _publish_backup(temporary: Path, destination: Path) -> None:
    """Give a complete archive its name, unless something has that name by now."""
    flush_drive(destination.parent)
    named = _name_backup(temporary, destination)
    try:
        if not named:
            os.replace(temporary, destination)
        flush_drive(destination.parent)
    except BaseException:
        destination.unlink()
        raise


def _name_backup(temporary: Path, destination: Path) -> bool:
    """Give an archive its name, or take the name with an empty file and return ``False``.

    Either fails where something has that name. Renaming the archive would replace it. Only a
    volume that has no hard links needs the empty file.
    """
    try:
        try:
            os.link(temporary, destination)
        except OSError as exc:
            if exc.errno not in NO_HARD_LINKS:
                raise
            os.close(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            return False
    except FileExistsError as exc:
        raise BackupError("backup output already exists") from exc
    return True
