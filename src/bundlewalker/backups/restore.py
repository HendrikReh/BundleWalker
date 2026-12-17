# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Putting the workspace of a backup into a new or empty directory."""

from __future__ import annotations

import errno
import os
import shutil
import stat
import zipfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import mkdtemp

from bundlewalker.backups.archive import UNREADABLE_ZIP, OpenArchive, copy_stream, open_archive
from bundlewalker.backups.manifest import (
    PAYLOAD_PREFIX,
    BackupFileRecord,
    BackupManifest,
    VerifiedBackup,
)
from bundlewalker.errors import BackupError, BackupVerificationError, RestoreTargetError
from bundlewalker.files import (
    flush_directory,
    flush_drive,
    path_exists,
    path_is_dir,
    path_is_symlink,
    remove_tree,
)
from bundlewalker.paths import is_os_metadata_name
from bundlewalker.workspace import Workspace

# What the systems answer when a directory is to replace something else than an empty one.
_TARGET_IS_TAKEN = frozenset({errno.EEXIST, errno.ENOTDIR, errno.ENOTEMPTY})


@dataclass(frozen=True, slots=True)
class RestoredWorkspace:
    workspace: Workspace
    backup: VerifiedBackup


def restore_workspace_backup(archive: Path, target: Path) -> RestoredWorkspace:
    """Restore the workspace of a backup into a new or empty directory.

    It is built in a private directory beside the target and read back there. Then it takes
    the place of the target in one rename, so that no part of it is ever to be seen there.
    """
    destination = _free_restore_target(target)
    with open_archive(archive) as opened:
        staging: Path | None = None
        try:
            if shutil.disk_usage(destination.parent).free < opened.backup.byte_count:
                raise BackupError("restore destination has insufficient free space")
            staging = Path(mkdtemp(prefix=".bundlewalker-restore-", dir=destination.parent))
            _extract(opened, staging)
            _require_restored(staging, opened.backup.manifest)
            _publish_restored(staging, destination)
        except UNREADABLE_ZIP as exc:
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
        if not path_is_dir(destination.parent):
            raise RestoreTargetError("restore target parent must be a directory")
        if path_is_symlink(requested) or (
            path_exists(destination)
            and (not path_is_dir(destination) or any(destination.iterdir()))
        ):
            raise RestoreTargetError("restore target must be a new or empty directory")
    except (OSError, RuntimeError, ValueError) as exc:
        raise RestoreTargetError(f"restore target could not be inspected: {exc}") from exc
    return destination


def _extract(archive: OpenArchive, root: Path) -> None:
    """Write the entries of an archive below a root: directories and regular files, all private."""
    manifest = archive.backup.manifest
    try:
        # The manifest is sorted, so a directory comes before everything that is in it.
        for relative in manifest.directories:
            (root / relative).mkdir(0o700)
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
            identity = copy_stream(member, file)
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
        if not path_is_dir(root / relative):
            raise BackupVerificationError(f"restored workspace lacks a directory: {relative}")
    for record in manifest.files:
        if _is_kept_by_the_system(record):
            continue
        with (root / record.path).open("rb") as file:
            if copy_stream(file) != (record.size, record.sha256):
                raise BackupVerificationError(f"restored workspace differs at: {record.path}")


def _publish_restored(staging: Path, destination: Path) -> None:
    """Put a complete workspace in its place, where nothing or an empty directory is."""
    flush_drive(staging)
    replaced = destination.stat().st_mode if path_exists(destination) else None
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
