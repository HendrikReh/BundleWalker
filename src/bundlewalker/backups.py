# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import errno
import hashlib
import io
import os
import shutil
import stat
import struct
import unicodedata
import zipfile
import zlib
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from tempfile import mkdtemp, mkstemp
from typing import IO, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from bundlewalker import __version__
from bundlewalker.compatibility import CURRENT_WORKSPACE_FORMAT
from bundlewalker.errors import (
    BackupError,
    BackupVerificationError,
    BundleWalkerError,
    RestoreTargetError,
)
from bundlewalker.files import NO_HARD_LINKS, flush_directory, flush_drive, remove_tree
from bundlewalker.paths import is_os_metadata_name
from bundlewalker.transactions import QuiescentWorkspace, quiescent_workspace
from bundlewalker.workspace import (
    CONFIG_FILENAME,
    MAX_WORKSPACE_CONFIG_BYTES,
    Workspace,
    WorkspaceConfig,
    parse_workspace_config,
)

ARCHIVE_FORMAT = "bundlewalker-workspace-backup"
ARCHIVE_SCHEMA_VERSION = 1
MANIFEST_NAME = "bundlewalker-backup.json"
PAYLOAD_PREFIX = "workspace/"
MAX_MANIFEST_BYTES = 32 * 1024 * 1024
MAX_BACKUP_ENTRIES = 100_000
MAX_BACKUP_PATH_CHARACTERS = 4_096
MAX_BACKUP_PATH_COMPONENTS = 128
_SHA256_PATTERN = r"^[0-9a-f]{64}$"
_SUPPORTED_ZIP_FLAGS = 0x80E
_EOCD_SIGNATURE = b"PK\x05\x06"
_ZIP64_EOCD_SIGNATURE = b"PK\x06\x06"
_ZIP64_LOCATOR_SIGNATURE = b"PK\x06\x07"
_CENTRAL_DIRECTORY_SIGNATURE = b"PK\x01\x02"
_EOCD_SIZE = 22
_ZIP64_EOCD_SIZE = 56
_ZIP64_LOCATOR_SIZE = 20
_CENTRAL_DIRECTORY_HEADER_SIZE = 46
_MAX_ZIP_COMMENT_BYTES = 65_535
_MAX_CENTRAL_DIRECTORY_BYTES = MAX_MANIFEST_BYTES + MAX_BACKUP_ENTRIES * 128
_CHUNK_BYTES = 1024 * 1024
# What the ZIP library raises for a member that it cannot read.
_UNREADABLE_ZIP = (
    EOFError,
    NotImplementedError,
    RuntimeError,
    UnicodeDecodeError,
    zipfile.BadZipFile,
    zlib.error,
)
# What the systems answer when a directory is to replace something else than an empty one.
_TARGET_IS_TAKEN = frozenset({errno.EEXIST, errno.ENOTDIR, errno.ENOTEMPTY})


class BackupFileRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    path: str = Field(min_length=1, max_length=MAX_BACKUP_PATH_CHARACTERS)
    size: int = Field(ge=0)
    sha256: str = Field(pattern=_SHA256_PATTERN)

    @model_validator(mode="after")
    def validate_path(self) -> Self:
        if _canonical_relative_path(self.path) != self.path:
            raise ValueError("backup file path is not canonical")
        return self


class BackupManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    archive_format: Literal["bundlewalker-workspace-backup"]
    schema_version: Literal[1]
    created_at: datetime
    bundlewalker_version: str = Field(min_length=1, max_length=128)
    workspace_format_version: int
    directories: tuple[str, ...] = Field(max_length=MAX_BACKUP_ENTRIES)
    files: tuple[BackupFileRecord, ...] = Field(max_length=MAX_BACKUP_ENTRIES)

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.created_at.utcoffset() != timedelta(0):
            raise ValueError("backup timestamp must be UTC")
        if self.workspace_format_version != CURRENT_WORKSPACE_FORMAT:
            raise ValueError("unsupported backup workspace format")
        if len(self.directories) + len(self.files) > MAX_BACKUP_ENTRIES:
            raise ValueError("backup contains too many entries")
        canonical_directories = tuple(_canonical_relative_path(path) for path in self.directories)
        if canonical_directories != self.directories:
            raise ValueError("backup directory paths must be canonical and sorted")
        if tuple(sorted(self.directories)) != self.directories:
            raise ValueError("backup directory paths must be canonical and sorted")
        file_paths = tuple(record.path for record in self.files)
        if tuple(sorted(file_paths)) != file_paths:
            raise ValueError("backup file paths must be canonical and sorted")
        if len(set(self.directories)) != len(self.directories):
            raise ValueError("backup contains duplicate directory paths")
        if len(set(file_paths)) != len(file_paths):
            raise ValueError("backup contains duplicate file paths")
        if set(self.directories) & set(file_paths):
            raise ValueError("backup path is both a file and a directory")
        directories = {"", *self.directories}
        for path in (*self.directories, *file_paths):
            if path.rpartition("/")[0] not in directories:
                raise ValueError("backup entry is not in a directory of the backup")
        return self


@dataclass(frozen=True, slots=True)
class VerifiedBackup:
    archive_path: Path
    archive_sha256: str
    manifest: BackupManifest

    @property
    def file_count(self) -> int:
        return len(self.manifest.files)

    @property
    def byte_count(self) -> int:
        return sum(record.size for record in self.manifest.files)


@dataclass(frozen=True, slots=True)
class RestoredWorkspace:
    workspace: Workspace
    backup: VerifiedBackup


@dataclass(frozen=True, slots=True)
class _OpenArchive:
    """An archive in which everything was checked, still open to read its files from."""

    backup: VerifiedBackup
    config: WorkspaceConfig
    members: zipfile.ZipFile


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


def restore_workspace_backup(archive: Path, target: Path) -> RestoredWorkspace:
    """Restore the workspace of a backup into a new or empty directory.

    It is built in a private directory beside the target and read back there. Then it takes
    the place of the target in one rename, so that no part of it is ever to be seen there.
    """
    destination = _free_restore_target(target)
    with _open_archive(archive) as opened:
        staging: Path | None = None
        try:
            if shutil.disk_usage(destination.parent).free < opened.backup.byte_count:
                raise BackupError("restore destination has insufficient free space")
            staging = Path(mkdtemp(prefix=".bundlewalker-restore-", dir=destination.parent))
            _extract(opened, staging)
            _require_restored(staging, opened.backup.manifest)
            _publish_restored(staging, destination)
        except _UNREADABLE_ZIP as exc:
            raise BackupVerificationError("backup archive changed during the restore") from exc
        except OSError as exc:
            raise BackupError(f"workspace restore failed: {exc}") from exc
        finally:
            if staging is not None:
                with suppress(OSError):
                    remove_tree(staging)
        return RestoredWorkspace(
            Workspace(root=destination, config=opened.config),
            opened.backup,
        )


def _free_restore_target(target: Path) -> Path:
    """Return where a workspace is to be restored, with every link on the way there followed.

    The target itself must not be a link. It must not exist, or be an empty directory.
    """
    try:
        requested = target.expanduser().absolute()
        destination = requested.resolve()
        if not destination.parent.is_dir():
            raise RestoreTargetError("restore target parent must be a directory")
        if requested.is_symlink() or (
            destination.exists() and (not destination.is_dir() or any(destination.iterdir()))
        ):
            raise RestoreTargetError("restore target must be a new or empty directory")
    except (OSError, RuntimeError, ValueError) as exc:
        raise RestoreTargetError(f"restore target could not be inspected: {exc}") from exc
    return destination


def _extract(archive: _OpenArchive, root: Path) -> None:
    """Write the entries of an archive below a root: directories and regular files, all private."""
    manifest = archive.backup.manifest
    try:
        # The manifest is sorted, so a directory comes before everything that is in it.
        for relative in manifest.directories:
            os.mkdir(root / relative, 0o700)
        for record in manifest.files:
            try:
                _extract_file(archive.members, record, root / record.path)
            except FileExistsError:
                if not _is_kept_by_the_system(record):
                    raise
    except FileExistsError as exc:
        relative = Path(exc.filename).relative_to(root).as_posix()
        raise BackupError(
            f"the restore target cannot tell another entry of the backup from this: {relative}"
        ) from exc
    for relative in manifest.directories:
        flush_directory(root / relative)
    flush_directory(root)


def _extract_file(members: zipfile.ZipFile, record: BackupFileRecord, path: Path) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as file:
        with members.open(f"{PAYLOAD_PREFIX}{record.path}") as member:
            identity = _copy(member, file)
        file.flush()
        os.fsync(descriptor)
    if identity != (record.size, record.sha256):
        raise BackupVerificationError(f"restored member identity mismatch: {record.path}")


def _is_kept_by_the_system(record: BackupFileRecord) -> bool:
    """Return whether the system writes this file on its own, and when it likes.

    On a volume such as exFAT, macOS keeps the attributes of ``NAME`` in ``._NAME``. There it
    makes such a file as soon as there is a ``NAME``, and changes the one from the backup.
    """
    return is_os_metadata_name(PurePosixPath(record.path).name)


def _require_restored(root: Path, manifest: BackupManifest) -> None:
    """Read back everything that was written, and fail unless it is what a manifest lists."""
    for relative in manifest.directories:
        if not (root / relative).is_dir():
            raise BackupVerificationError(f"restored workspace lacks a directory: {relative}")
    for record in manifest.files:
        if _is_kept_by_the_system(record):
            continue
        with (root / record.path).open("rb") as file:
            if _copy(file) != (record.size, record.sha256):
                raise BackupVerificationError(f"restored workspace differs at: {record.path}")


def _publish_restored(staging: Path, destination: Path) -> None:
    """Put a complete workspace in its place, where nothing or an empty directory is."""
    flush_drive(staging)
    replaced = destination.stat().st_mode if destination.exists() else None
    try:
        os.rename(staging, destination)
    except OSError as exc:
        if exc.errno in _TARGET_IS_TAKEN:
            raise RestoreTargetError("restore target was taken during the restore") from exc
        raise
    try:
        flush_drive(destination.parent)
    except OSError:
        os.rename(destination, staging)
        if replaced is not None:
            destination.mkdir(stat.S_IMODE(replaced))
        raise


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
    reserved = _portable_path_component(".bundlewalker")
    if any(_portable_path_component(root.parts[0]) == reserved for root in roots):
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
        _canonical_relative_path(relative)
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
                size, sha256 = _copy(source, member)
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


def verify_backup_archive(path: Path) -> VerifiedBackup:
    """Check everything in an archive, and return what it is and what it lists."""
    with _open_archive(path) as opened:
        return opened.backup


@contextmanager
def _open_archive(path: Path) -> Generator[_OpenArchive]:
    """Open an archive, check everything in it, and keep it open.

    Whoever reads its members afterwards reads the file that was checked, whatever happens to
    the path in the meantime.
    """
    try:
        requested = path.expanduser().absolute()
        if not stat.S_ISREG(requested.lstat().st_mode):
            raise BackupVerificationError("backup archive must be a regular file")
        source = requested.open("rb")
    except (OSError, RuntimeError, ValueError) as exc:
        raise BackupVerificationError(f"backup archive could not be opened: {exc}") from exc
    with source:
        yield _verified_archive(source, requested.resolve())


def _verified_archive(source: IO[bytes], path: Path) -> _OpenArchive:
    try:
        before = os.fstat(source.fileno())
        _preflight_archive(source)
        source.seek(0)
        _, sha256 = _copy(source)
        members = zipfile.ZipFile(source)
        manifest = _verified_manifest(members)
        config = _verified_config(members, manifest, source=f"{path}:{CONFIG_FILENAME}")
        _validate_managed_payload(manifest, config)
        after = os.fstat(source.fileno())
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise BackupVerificationError("backup archive changed while it was verified")
        return _OpenArchive(VerifiedBackup(path, sha256, manifest), config, members)
    except zipfile.BadZipFile as exc:
        raise BackupVerificationError("backup archive is not a valid ZIP") from exc
    except _UNREADABLE_ZIP as exc:
        raise BackupVerificationError("backup archive uses an unsupported ZIP feature") from exc
    except OSError as exc:
        raise BackupVerificationError(f"backup archive could not be read: {exc}") from exc


def _verified_manifest(members: zipfile.ZipFile) -> BackupManifest:
    """Return the manifest of an archive whose members are exactly the ones that it lists."""
    infos = members.infolist()
    _validate_member_metadata(infos)
    by_name = {info.filename: info for info in infos}
    if len(by_name) != len(infos):
        raise BackupVerificationError("backup contains duplicate ZIP members")
    if MANIFEST_NAME not in by_name:
        raise BackupVerificationError("backup must contain exactly one manifest")
    if by_name[MANIFEST_NAME].file_size > MAX_MANIFEST_BYTES:
        raise BackupVerificationError("backup manifest is too large")
    try:
        manifest = BackupManifest.model_validate_json(members.read(MANIFEST_NAME), strict=True)
    except ValidationError as exc:
        raise BackupVerificationError("backup manifest is invalid") from exc
    listed = {f"{PAYLOAD_PREFIX}{path}/" for path in manifest.directories}
    listed.update(f"{PAYLOAD_PREFIX}{record.path}" for record in manifest.files)
    if by_name.keys() != {MANIFEST_NAME, *listed}:
        raise BackupVerificationError("backup members do not match its manifest")
    for record in manifest.files:
        if by_name[f"{PAYLOAD_PREFIX}{record.path}"].file_size != record.size:
            raise BackupVerificationError(f"backup size mismatch: {record.path}")
    return manifest


def _verified_config(
    members: zipfile.ZipFile,
    manifest: BackupManifest,
    *,
    source: str,
) -> WorkspaceConfig:
    """Compare every file of an archive with its manifest, and return the configuration."""
    sizes = {record.path: record.size for record in manifest.files}
    if CONFIG_FILENAME not in sizes:
        raise BackupVerificationError("backup does not contain bundlewalker.toml")
    if sizes[CONFIG_FILENAME] > MAX_WORKSPACE_CONFIG_BYTES:
        raise BackupVerificationError("backup workspace configuration is too large")
    content = io.BytesIO()
    for record in manifest.files:
        with members.open(f"{PAYLOAD_PREFIX}{record.path}") as member:
            size, sha256 = _copy(member, content if record.path == CONFIG_FILENAME else None)
        if size != record.size:
            raise BackupVerificationError(f"backup size mismatch: {record.path}")
        if sha256 != record.sha256:
            raise BackupVerificationError(f"backup digest mismatch: {record.path}")
    try:
        config = parse_workspace_config(content.getvalue().decode("utf-8"), source=source)
    except (BundleWalkerError, UnicodeDecodeError) as exc:
        raise BackupVerificationError("backup workspace configuration is invalid") from exc
    if config.version != manifest.workspace_format_version:
        raise BackupVerificationError("backup workspace version does not match its manifest")
    return config


def _copy(source: IO[bytes], destination: IO[bytes] | None = None) -> tuple[int, str]:
    """Read a stream to its end, pass it on if asked to, and return its size and SHA-256."""
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(_CHUNK_BYTES):
        digest.update(chunk)
        size += len(chunk)
        if destination is not None:
            destination.write(chunk)
    return size, digest.hexdigest()


def _canonical_relative_path(value: str) -> str:
    if (
        not value
        or len(value) > MAX_BACKUP_PATH_CHARACTERS
        or "\\" in value
        or "\x00" in value
        or value.endswith("/")
    ):
        raise ValueError("backup path is unsafe")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or path == PurePosixPath(".")
        or len(path.parts) > MAX_BACKUP_PATH_COMPONENTS
        or any(part in {"", ".", ".."} for part in path.parts)
        or any(
            len(part) >= 2 and part[0].isascii() and part[0].isalpha() and part[1] == ":"
            for part in path.parts
        )
        or path.as_posix() != value
    ):
        raise ValueError("backup path is unsafe")
    return value


def _validate_member_metadata(infos: list[zipfile.ZipInfo]) -> None:
    if len(infos) - 1 > MAX_BACKUP_ENTRIES:
        raise BackupVerificationError("backup contains too many entries")
    for info in infos:
        if info.flag_bits & 0x1:
            raise BackupVerificationError("encrypted backup members are unsupported")
        if info.flag_bits & ~_SUPPORTED_ZIP_FLAGS:
            raise BackupVerificationError("backup contains unsupported ZIP flags")
        if info.compress_type != zipfile.ZIP_DEFLATED and not (
            info.is_dir() and info.compress_type == zipfile.ZIP_STORED
        ):
            raise BackupVerificationError("backup contains unsupported compression")
        if info.orig_filename != info.filename:
            raise BackupVerificationError("backup contains an unsafe member path")
        if info.filename != MANIFEST_NAME:
            raw_name = info.filename.removeprefix(PAYLOAD_PREFIX).removesuffix("/")
            try:
                _canonical_relative_path(raw_name)
            except ValueError as exc:
                raise BackupVerificationError("backup contains an unsafe member path") from exc
            if not info.filename.startswith(PAYLOAD_PREFIX):
                raise BackupVerificationError("backup contains a member outside workspace/")
        mode = (info.external_attr >> 16) & 0xFFFF
        file_type = stat.S_IFMT(mode)
        if file_type and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise BackupVerificationError("backup contains a symlink or special file")
        if file_type and stat.S_ISDIR(mode) != info.is_dir():
            raise BackupVerificationError("backup member name and type disagree")
        if info.is_dir() and info.file_size != 0:
            raise BackupVerificationError("backup directory member contains data")


def _validate_managed_payload(manifest: BackupManifest, config: WorkspaceConfig) -> None:
    files = {record.path for record in manifest.files}
    directories = set(manifest.directories)
    required_files = {CONFIG_FILENAME, config.conventions_file}
    required_directories = {config.raw_dir, config.wiki_dir}
    if not required_files <= files or not required_directories <= directories:
        raise BackupVerificationError("backup is missing a configured managed path")
    reserved = PurePosixPath(".bundlewalker")
    managed_roots = (
        PurePosixPath(config.conventions_file),
        PurePosixPath(config.raw_dir),
        PurePosixPath(config.wiki_dir),
    )
    reserved_key = _portable_path_component(reserved.name)
    if any(
        root.parts and _portable_path_component(root.parts[0]) == reserved_key
        for root in managed_roots
    ):
        raise BackupVerificationError("backup configuration overlaps reserved internal state")
    for value in files:
        path = PurePosixPath(value)
        if path == PurePosixPath(CONFIG_FILENAME) or path == managed_roots[0]:
            continue
        if not any(root in path.parents for root in managed_roots[1:]):
            raise BackupVerificationError("backup contains an unmanaged file")
    for value in directories:
        path = PurePosixPath(value)
        if not any(
            path == root or root in path.parents or path in root.parents for root in managed_roots
        ):
            raise BackupVerificationError("backup contains an unmanaged directory")


def _portable_path_component(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _preflight_archive(source: IO[bytes]) -> None:
    source.seek(0, 2)
    archive_size = source.tell()
    if archive_size < _EOCD_SIZE:
        raise BackupVerificationError("backup archive is not a valid ZIP")
    tail_size = min(archive_size, _EOCD_SIZE + _MAX_ZIP_COMMENT_BYTES)
    source.seek(archive_size - tail_size)
    tail = _read_exact(source, tail_size)
    eocd_position = _find_eocd(tail)
    eocd_offset = archive_size - tail_size + eocd_position
    (
        _,
        disk_number,
        directory_disk,
        disk_entries,
        total_entries,
        directory_size,
        directory_offset,
        _,
    ) = struct.unpack_from("<4sHHHHIIH", tail, eocd_position)
    directory_end = eocd_offset
    if (
        directory_size == 0xFFFFFFFF
        or directory_offset == 0xFFFFFFFF
        or _has_zip64_locator(source, eocd_offset)
    ):
        (
            disk_entries,
            total_entries,
            directory_size,
            directory_offset,
            directory_end,
        ) = _read_zip64_directory_metadata(source, eocd_offset)
    elif disk_number != 0 or directory_disk != 0 or disk_entries != total_entries:
        raise BackupVerificationError("multi-disk backup archives are unsupported")
    _preflight_central_directory(
        source,
        directory_offset=directory_offset,
        directory_size=directory_size,
        directory_end=directory_end,
        declared_entries=total_entries,
    )


def _find_eocd(tail: bytes) -> int:
    search_end = len(tail)
    while True:
        position = tail.rfind(_EOCD_SIGNATURE, 0, search_end)
        if position < 0:
            raise BackupVerificationError("backup archive is not a valid ZIP")
        if position + _EOCD_SIZE <= len(tail):
            comment_size = struct.unpack_from("<H", tail, position + 20)[0]
            if position + _EOCD_SIZE + comment_size == len(tail):
                return position
        search_end = position


def _has_zip64_locator(source: IO[bytes], eocd_offset: int) -> bool:
    locator_offset = eocd_offset - _ZIP64_LOCATOR_SIZE
    if locator_offset < 0:
        return False
    source.seek(locator_offset)
    return source.read(len(_ZIP64_LOCATOR_SIGNATURE)) == _ZIP64_LOCATOR_SIGNATURE


def _read_zip64_directory_metadata(
    source: IO[bytes],
    eocd_offset: int,
) -> tuple[int, int, int, int, int]:
    locator_offset = eocd_offset - _ZIP64_LOCATOR_SIZE
    if locator_offset < 0:
        raise BackupVerificationError("backup ZIP64 metadata is invalid")
    source.seek(locator_offset)
    locator = _read_exact(source, _ZIP64_LOCATOR_SIZE)
    signature, directory_disk, zip64_offset, disk_count = struct.unpack(
        "<4sIQI",
        locator,
    )
    if signature != _ZIP64_LOCATOR_SIGNATURE or directory_disk != 0 or disk_count != 1:
        raise BackupVerificationError("backup ZIP64 metadata is invalid")
    source.seek(zip64_offset)
    record = _read_exact(source, _ZIP64_EOCD_SIZE)
    (
        signature,
        record_size,
        _,
        _,
        disk_number,
        central_directory_disk,
        disk_entries,
        total_entries,
        directory_size,
        directory_offset,
    ) = struct.unpack("<4sQHHIIQQQQ", record)
    if (
        signature != _ZIP64_EOCD_SIGNATURE
        or record_size != 44
        or disk_number != 0
        or central_directory_disk != 0
        or disk_entries != total_entries
        or zip64_offset + _ZIP64_EOCD_SIZE != locator_offset
    ):
        raise BackupVerificationError("backup ZIP64 metadata is invalid")
    return disk_entries, total_entries, directory_size, directory_offset, zip64_offset


def _preflight_central_directory(
    source: IO[bytes],
    *,
    directory_offset: int,
    directory_size: int,
    directory_end: int,
    declared_entries: int,
) -> None:
    if declared_entries - 1 > MAX_BACKUP_ENTRIES:
        raise BackupVerificationError("backup contains too many entries")
    if directory_size > _MAX_CENTRAL_DIRECTORY_BYTES:
        raise BackupVerificationError("backup central directory is too large")
    if directory_offset + directory_size != directory_end:
        raise BackupVerificationError("backup central directory is invalid")
    source.seek(directory_offset)
    remaining = directory_size
    actual_entries = 0
    while remaining:
        if remaining < _CENTRAL_DIRECTORY_HEADER_SIZE:
            raise BackupVerificationError("backup central directory is invalid")
        header = _read_exact(source, _CENTRAL_DIRECTORY_HEADER_SIZE)
        if header[:4] != _CENTRAL_DIRECTORY_SIGNATURE:
            raise BackupVerificationError("backup central directory is invalid")
        name_size, extra_size, comment_size = struct.unpack_from("<HHH", header, 28)
        disk_number = struct.unpack_from("<H", header, 34)[0]
        variable_size = name_size + extra_size + comment_size
        record_size = _CENTRAL_DIRECTORY_HEADER_SIZE + variable_size
        if disk_number != 0 or record_size > remaining:
            raise BackupVerificationError("backup central directory is invalid")
        source.seek(variable_size, 1)
        remaining -= record_size
        actual_entries += 1
        if actual_entries - 1 > MAX_BACKUP_ENTRIES:
            raise BackupVerificationError("backup contains too many entries")
    if actual_entries != declared_entries:
        raise BackupVerificationError("backup central directory entry count is invalid")


def _read_exact(source: IO[bytes], size: int) -> bytes:
    content = source.read(size)
    if len(content) != size:
        raise BackupVerificationError("backup archive is truncated")
    return content
