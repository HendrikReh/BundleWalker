# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Storing the raw source of a review among the raw sources of the workspace."""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from pathlib import Path, PurePosixPath

from bundlewalker.coordination import open_workspace_directory
from bundlewalker.errors import TransactionError
from bundlewalker.transactions import disk, journal
from bundlewalker.transactions.journal import Manifest
from bundlewalker.transactions.plan import RawDestination
from bundlewalker.workspace import RawSource, Workspace

# The raw source on its way to its place, on a volume that has no hard links.
_RAW_COPY_NAME = "raw-source.copy"
# How the systems say that a volume has no hard links: exFAT and network shares among them.
_NO_HARD_LINKS = frozenset({errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.ENOSYS})


class RawDestinationCompatibilityError(TransactionError):
    pass


class _RawPersistenceAmbiguityError(TransactionError):
    pass


def verify_pending_raw_payload(transaction_dir: Path, manifest: Manifest) -> None:
    payload = transaction_dir / journal.RAW_PAYLOAD_NAME
    if manifest.raw_sha256 is None:
        if payload.exists() or payload.is_symlink():
            raise TransactionError("transaction raw payload has no manifest identity")
        return
    if payload.is_symlink() or not payload.is_file():
        raise TransactionError("transaction raw payload is missing")
    if disk.file_digest(payload) != manifest.raw_sha256:
        raise TransactionError("transaction raw payload has a different digest")


def raw_destination(workspace: Workspace, manifest: Manifest) -> RawDestination:
    """Say what stands at the path that the raw source of a review is stored at."""
    try:
        stored = require_compatible_raw_destination(workspace, manifest)
    except RawDestinationCompatibilityError:
        return RawDestination.TAKEN
    return RawDestination.STORED if stored else RawDestination.FREE


def require_compatible_raw_destination(workspace: Workspace, manifest: Manifest) -> bool:
    """Return whether the raw source of a review is stored, or fail if it cannot be."""
    if (manifest.raw_path is None) != (manifest.raw_sha256 is None):
        raise TransactionError("transaction raw identity is incomplete")
    if manifest.raw_path is None or manifest.raw_sha256 is None:
        return False
    relative = PurePosixPath(
        journal.validated_raw_manifest_relative(workspace, Path(manifest.raw_path))
    )
    try:
        with open_workspace_directory(
            workspace,
            relative.parts[:-1],
            label="raw destination parent",
        ) as parent_descriptor:
            stored = _compatible_raw_destination_stat_at(
                parent_descriptor,
                relative.name,
                manifest.raw_sha256,
            )
    except RawDestinationCompatibilityError:
        raise
    except TransactionError as exc:
        raise RawDestinationCompatibilityError(
            "raw destination parent is missing, linked, or not a directory"
        ) from exc
    return stored is not None


def _authenticated_raw_payload_stat(
    transaction_dir: Path,
    manifest: Manifest,
) -> os.stat_result:
    if manifest.raw_path is None or manifest.raw_sha256 is None:
        raise TransactionError("transaction does not have an authenticated raw payload")
    verify_pending_raw_payload(transaction_dir, manifest)
    payload = transaction_dir / journal.RAW_PAYLOAD_NAME
    try:
        metadata = os.stat(payload, follow_symlinks=False)
    except OSError as exc:
        raise TransactionError("transaction raw payload could not be authenticated") from exc
    if not stat.S_ISREG(metadata.st_mode):
        raise TransactionError("transaction raw payload is not a regular file")
    return metadata


def require_authenticated_raw_payload_links(
    transaction_dir: Path,
    manifest: Manifest,
    *,
    expected_links: int,
) -> os.stat_result:
    metadata = _authenticated_raw_payload_stat(transaction_dir, manifest)
    if metadata.st_nlink != expected_links:
        raise TransactionError("transaction raw payload link state is ambiguous")
    return metadata


def _same_file_identity(first: os.stat_result, second: os.stat_result) -> bool:
    return (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)


def _compatible_raw_destination_stat_at(
    parent_descriptor: int,
    name: str,
    expected_digest: str,
) -> os.stat_result | None:
    try:
        metadata = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RawDestinationCompatibilityError(
            "raw destination could not be authenticated"
        ) from exc
    if not stat.S_ISREG(metadata.st_mode):
        raise RawDestinationCompatibilityError("raw destination is not a regular file")
    try:
        digest = _file_digest_at(parent_descriptor, name)
    except TransactionError as exc:
        raise RawDestinationCompatibilityError(
            "raw destination could not be authenticated"
        ) from exc
    if digest != expected_digest:
        raise RawDestinationCompatibilityError("raw destination has a different digest")
    return metadata


def _payload_has_one_link(transaction_dir: Path, manifest: Manifest) -> bool:
    try:
        require_authenticated_raw_payload_links(transaction_dir, manifest, expected_links=1)
    except TransactionError:
        return False
    return True


def _link_raw_source(transaction_dir: Path, name: str, parent_descriptor: int) -> bool:
    """Put the raw source in its place, and return whether it is a hard link to the payload.

    It is none if another process was faster, or if the volume has no hard links.
    """
    try:
        os.link(
            transaction_dir / journal.RAW_PAYLOAD_NAME,
            name,
            dst_dir_fd=parent_descriptor,
            follow_symlinks=False,
        )
    except FileExistsError:
        return False
    except OSError as exc:
        if exc.errno not in _NO_HARD_LINKS:
            raise
        _store_raw_copy(transaction_dir, name, parent_descriptor)
        return False
    return True


def _store_raw_copy(transaction_dir: Path, name: str, parent_descriptor: int) -> None:
    """Store the raw source as a file of its own, on a volume that has no hard links.

    The copy is written within the transaction and takes its place in one rename, so that an
    interruption never leaves a part of it among the raw sources. The caller holds the lock
    and has just found the place free.
    """
    copy = transaction_dir / _RAW_COPY_NAME
    copy.unlink(missing_ok=True)
    descriptor = os.open(
        copy,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o644,
    )
    with os.fdopen(descriptor, "wb") as copy_file:
        copy_file.write((transaction_dir / journal.RAW_PAYLOAD_NAME).read_bytes())
        copy_file.flush()
        os.fsync(copy_file.fileno())
    os.rename(copy, name, dst_dir_fd=parent_descriptor)


def persist_raw_source(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: Manifest,
    *,
    require_existing: bool = False,
) -> None:
    if manifest.raw_path is None:
        if manifest.raw_sha256 is not None:
            raise TransactionError("transaction raw identity is incomplete")
        payload = transaction_dir / journal.RAW_PAYLOAD_NAME
        if payload.exists() or payload.is_symlink():
            raise TransactionError("transaction raw payload has no manifest identity")
        return
    if manifest.raw_sha256 is None:
        raise TransactionError("transaction raw identity is incomplete")

    initial_payload = _authenticated_raw_payload_stat(transaction_dir, manifest)
    relative_value = journal.validated_raw_manifest_relative(workspace, Path(manifest.raw_path))
    relative = PurePosixPath(relative_value)
    configured = PurePosixPath(workspace.config.raw_dir)
    parent_parts = relative.parts[:-1]
    link_created = False
    destination_uses_payload = False
    try:
        with open_workspace_directory(
            workspace,
            parent_parts,
            create_from=None if require_existing else len(configured.parts),
            label="raw destination parent",
        ) as parent_descriptor:
            destination_stat = _compatible_raw_destination_stat_at(
                parent_descriptor,
                relative.name,
                manifest.raw_sha256,
            )
            if destination_stat is None:
                if require_existing:
                    raise RawDestinationCompatibilityError("persisted raw destination is missing")
                current_payload = require_authenticated_raw_payload_links(
                    transaction_dir,
                    manifest,
                    expected_links=1,
                )
                if not _same_file_identity(initial_payload, current_payload):
                    raise _RawPersistenceAmbiguityError(
                        "transaction raw payload identity changed during persistence"
                    )
                link_created = _link_raw_source(transaction_dir, relative.name, parent_descriptor)
                destination_stat = _compatible_raw_destination_stat_at(
                    parent_descriptor,
                    relative.name,
                    manifest.raw_sha256,
                )
                if destination_stat is None:
                    raise RawDestinationCompatibilityError(
                        "raw destination disappeared during persistence"
                    )

            destination_uses_payload = _same_file_identity(
                initial_payload,
                destination_stat,
            )
            if link_created and not destination_uses_payload:
                raise _RawPersistenceAmbiguityError(
                    "created raw destination identity changed during persistence"
                )
            expected_links = 2 if destination_uses_payload else 1
            current_payload = require_authenticated_raw_payload_links(
                transaction_dir,
                manifest,
                expected_links=expected_links,
            )
            if not _same_file_identity(initial_payload, current_payload):
                raise _RawPersistenceAmbiguityError(
                    "transaction raw payload identity changed during persistence"
                )
            os.fsync(parent_descriptor)

        with open_workspace_directory(
            workspace,
            parent_parts,
            label="current raw destination parent",
        ) as current_parent_descriptor:
            canonical_stat = _compatible_raw_destination_stat_at(
                current_parent_descriptor,
                relative.name,
                manifest.raw_sha256,
            )
            if canonical_stat is None:
                raise RawDestinationCompatibilityError(
                    "raw destination is missing from its canonical path"
                )
            canonical_uses_payload = _same_file_identity(initial_payload, canonical_stat)
            if canonical_uses_payload != destination_uses_payload:
                raise _RawPersistenceAmbiguityError(
                    "canonical raw destination identity changed during persistence"
                )
            expected_links = 2 if canonical_uses_payload else 1
            current_payload = require_authenticated_raw_payload_links(
                transaction_dir,
                manifest,
                expected_links=expected_links,
            )
            if not _same_file_identity(initial_payload, current_payload):
                raise _RawPersistenceAmbiguityError(
                    "transaction raw payload identity changed during persistence"
                )
            os.fsync(current_parent_descriptor)
    except _RawPersistenceAmbiguityError:
        raise
    except (OSError, TransactionError) as exc:
        if (
            link_created
            or destination_uses_payload
            or not _payload_has_one_link(transaction_dir, manifest)
        ):
            raise _RawPersistenceAmbiguityError(
                "raw persistence may have created an unaccounted hard link"
            ) from exc
        if isinstance(exc, RawDestinationCompatibilityError):
            raise
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        raise RawDestinationCompatibilityError(
            f"raw destination could not be safely persisted: {reason}"
        ) from exc


def _file_digest_at(directory_descriptor: int, name: str) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=directory_descriptor)
        with os.fdopen(descriptor, "rb") as source_file:
            return hashlib.sha256(source_file.read()).hexdigest()
    except OSError as exc:
        raise TransactionError(f"could not verify raw file descriptor: {name}") from exc


def write_raw_payload(
    transaction_dir: Path,
    raw_source: RawSource | None,
) -> None:
    if raw_source is None:
        return
    payload = transaction_dir / journal.RAW_PAYLOAD_NAME
    try:
        with payload.open("xb") as raw_file:
            raw_file.write(raw_source.content)
            raw_file.flush()
            os.fsync(raw_file.fileno())
        disk.sync_directory(transaction_dir)
    except OSError as exc:
        raise TransactionError("could not stage transaction raw payload") from exc
    if disk.file_digest(payload) != raw_source.sha256:
        raise TransactionError("staged raw payload failed digest verification")


def validated_raw_relative(workspace: Workspace, value: Path) -> str:
    relative = journal.validated_raw_manifest_relative(workspace, value)
    _configured_raw_root(workspace)
    return relative


def _configured_raw_root(workspace: Workspace) -> Path:
    configured = PurePosixPath(workspace.config.raw_dir)
    current = workspace.root
    for part in configured.parts:
        current /= part
        if current.is_symlink():
            raise TransactionError(f"configured raw path contains a symlink: {current}")
        if not current.is_dir():
            raise TransactionError(f"configured raw path is not a directory: {current}")
    resolved_workspace = workspace.root.resolve(strict=False)
    resolved_raw = current.resolve(strict=False)
    if not resolved_raw.is_relative_to(resolved_workspace):
        raise TransactionError("configured raw path escapes workspace")
    return current
