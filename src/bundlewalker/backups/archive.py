# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Opening an archive that nobody vouches for, and checking everything in it."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import zipfile
import zlib
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO

from pydantic import ValidationError

from bundlewalker.backups.manifest import (
    MANIFEST_NAME,
    MAX_BACKUP_ENTRIES,
    MAX_MANIFEST_BYTES,
    PAYLOAD_PREFIX,
    BackupManifest,
    VerifiedBackup,
    canonical_relative_path,
    portable_path_component,
)
from bundlewalker.backups.zip_directory import preflight_archive
from bundlewalker.errors import BackupVerificationError, BundleWalkerError
from bundlewalker.workspace import (
    CONFIG_FILENAME,
    MAX_WORKSPACE_CONFIG_BYTES,
    WorkspaceConfig,
    parse_workspace_config,
)

_SUPPORTED_ZIP_FLAGS = 0x80E
_CHUNK_BYTES = 1024 * 1024
# What the ZIP library raises for a member that it cannot read.
UNREADABLE_ZIP = (
    EOFError,
    NotImplementedError,
    RuntimeError,
    UnicodeDecodeError,
    zipfile.BadZipFile,
    zlib.error,
)


@dataclass(frozen=True, slots=True)
class OpenArchive:
    """An archive in which everything was checked, still open to read its files from."""

    backup: VerifiedBackup
    config: WorkspaceConfig
    members: zipfile.ZipFile


def verify_backup_archive(path: Path) -> VerifiedBackup:
    """Check everything in an archive, and return what it is and what it lists."""
    with open_archive(path) as opened:
        return opened.backup


@contextmanager
def open_archive(path: Path) -> Generator[OpenArchive]:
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


def _verified_archive(source: IO[bytes], path: Path) -> OpenArchive:
    try:
        before = os.fstat(source.fileno())
        preflight_archive(source)
        source.seek(0)
        _, sha256 = copy_stream(source)
        members = zipfile.ZipFile(source)
        manifest = _verified_manifest(members)
        config = _verified_config(members, manifest, source=f"{path}:{CONFIG_FILENAME}")
        _validate_managed_payload(manifest, config)
        after = os.fstat(source.fileno())
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise BackupVerificationError("backup archive changed while it was verified")
        return OpenArchive(VerifiedBackup(path, sha256, manifest), config, members)
    except zipfile.BadZipFile as exc:
        raise BackupVerificationError("backup archive is not a valid ZIP") from exc
    except UNREADABLE_ZIP as exc:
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
            size, sha256 = copy_stream(member, content if record.path == CONFIG_FILENAME else None)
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
                canonical_relative_path(raw_name)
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
    reserved_key = portable_path_component(reserved.name)
    if any(
        root.parts and portable_path_component(root.parts[0]) == reserved_key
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


def copy_stream(source: IO[bytes], destination: IO[bytes] | None = None) -> tuple[int, str]:
    """Read a stream to its end, pass it on if asked to, and return its size and SHA-256."""
    digest = hashlib.sha256()
    size = 0
    while chunk := source.read(_CHUNK_BYTES):
        digest.update(chunk)
        size += len(chunk)
        if destination is not None:
            destination.write(chunk)
    return size, digest.hexdigest()
