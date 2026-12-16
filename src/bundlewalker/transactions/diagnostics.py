# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Saying what state the journal is in without recovering or changing anything."""

from __future__ import annotations

import fcntl
import os
import stat
from enum import StrEnum
from pathlib import PurePosixPath

from bundlewalker.coordination import LOCK_NAME
from bundlewalker.errors import TransactionError
from bundlewalker.paths import is_os_metadata_name
from bundlewalker.transactions import journal, storage
from bundlewalker.transactions.journal import IncompleteManifestError, Manifest
from bundlewalker.workspace import PRIVATE_DIRECTORY, Workspace

_MAX_DIAGNOSTIC_MANIFEST_BYTES = 1_048_576
# identity.json contains only three SHA-256 values; 4 KiB leaves ample format headroom.
_MAX_DIAGNOSTIC_IDENTITY_BYTES = 4_096
_MAX_DIAGNOSTIC_TRANSACTION_ENTRIES = 64
_MAX_DIAGNOSTIC_QUARANTINE_NAME_ENTRIES = 64


class TransactionDiagnosticStatus(StrEnum):
    CLEAN = "clean"
    PENDING = "pending"
    INTERRUPTED = "interrupted"
    MALFORMED = "malformed"
    BUSY = "busy"


def inspect_transaction_state(workspace: Workspace) -> TransactionDiagnosticStatus:
    """Classify private transaction state without recovering or mutating it."""
    try:
        return _inspect_transaction_state(workspace)
    except (OSError, TransactionError, IncompleteManifestError):
        return TransactionDiagnosticStatus.MALFORMED


def _inspect_transaction_state(workspace: Workspace) -> TransactionDiagnosticStatus:
    directory_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    root_descriptor = os.open(workspace.root, directory_flags)
    try:
        if not stat.S_ISDIR(os.fstat(root_descriptor).st_mode):
            return TransactionDiagnosticStatus.MALFORMED
        private_descriptor = _open_optional_diagnostic_node(
            PRIVATE_DIRECTORY,
            directory_flags,
            dir_fd=root_descriptor,
        )
        if private_descriptor is None:
            return TransactionDiagnosticStatus.CLEAN
        try:
            if not stat.S_ISDIR(os.fstat(private_descriptor).st_mode):
                return TransactionDiagnosticStatus.MALFORMED
            return _inspect_private_transaction_state(
                workspace,
                root_descriptor,
                private_descriptor,
            )
        finally:
            os.close(private_descriptor)
    finally:
        os.close(root_descriptor)


def _inspect_private_transaction_state(
    workspace: Workspace,
    root_descriptor: int,
    private_descriptor: int,
) -> TransactionDiagnosticStatus:
    lock_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    lock_descriptor = _open_optional_diagnostic_node(
        LOCK_NAME,
        lock_flags,
        dir_fd=private_descriptor,
    )
    if lock_descriptor is None:
        return _inspect_transaction_entries(
            workspace,
            root_descriptor,
            private_descriptor,
        )

    locked = False
    try:
        if not stat.S_ISREG(os.fstat(lock_descriptor).st_mode):
            return TransactionDiagnosticStatus.MALFORMED
        try:
            fcntl.flock(lock_descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return TransactionDiagnosticStatus.BUSY
        locked = True
        return _inspect_transaction_entries(
            workspace,
            root_descriptor,
            private_descriptor,
        )
    finally:
        try:
            if locked:
                fcntl.flock(lock_descriptor, fcntl.LOCK_UN)
        finally:
            os.close(lock_descriptor)


def _open_optional_diagnostic_node(
    name: str,
    flags: int,
    *,
    dir_fd: int,
) -> int | None:
    try:
        return os.open(name, flags, dir_fd=dir_fd)
    except FileNotFoundError:
        return None


def _inspect_transaction_entries(
    workspace: Workspace,
    root_descriptor: int,
    private_descriptor: int,
) -> TransactionDiagnosticStatus:
    """Inspect transaction entries while any existing shared lock is held."""
    directory_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    transactions_descriptor = _open_optional_diagnostic_node(
        "transactions",
        directory_flags,
        dir_fd=private_descriptor,
    )
    if transactions_descriptor is None:
        return TransactionDiagnosticStatus.CLEAN
    try:
        if not stat.S_ISDIR(os.fstat(transactions_descriptor).st_mode):
            return TransactionDiagnosticStatus.MALFORMED
        entries = _bounded_diagnostic_names(
            transactions_descriptor,
            _MAX_DIAGNOSTIC_TRANSACTION_ENTRIES,
        )

        prepared = 0
        interrupted = 0
        for transaction_name in entries:
            if (
                is_os_metadata_name(transaction_name)
                and _diagnostic_node_kind(transactions_descriptor, transaction_name) == "regular"
            ):
                continue
            transaction_descriptor = os.open(
                transaction_name,
                directory_flags,
                dir_fd=transactions_descriptor,
            )
            try:
                if not stat.S_ISDIR(os.fstat(transaction_descriptor).st_mode):
                    return TransactionDiagnosticStatus.MALFORMED
                manifest = _load_diagnostic_manifest(
                    workspace,
                    transaction_name,
                    transaction_descriptor,
                )
                _check_diagnostic_identity(transaction_descriptor, manifest)
                live_kind = _diagnostic_workspace_node_kind(
                    root_descriptor,
                    PurePosixPath(workspace.config.wiki_dir).parts,
                )
                if not _diagnostic_topology_is_valid(
                    transaction_descriptor,
                    manifest,
                    live_kind,
                ):
                    return TransactionDiagnosticStatus.MALFORMED
                if (
                    manifest.schema_version == journal.SCHEMA_VERSION
                    and manifest.phase == "prepared"
                ):
                    prepared += 1
                else:
                    interrupted += 1
            finally:
                os.close(transaction_descriptor)

        if prepared == 0 and interrupted == 0:
            return TransactionDiagnosticStatus.CLEAN
        if prepared == 1 and interrupted == 0:
            return TransactionDiagnosticStatus.PENDING
        if prepared == 0 and interrupted >= 1:
            return TransactionDiagnosticStatus.INTERRUPTED
        return TransactionDiagnosticStatus.MALFORMED
    finally:
        os.close(transactions_descriptor)


def _diagnostic_topology_is_valid(
    transaction_descriptor: int,
    manifest: Manifest,
    live_kind: str,
) -> bool:
    if journal.REVIEW_ID.fullmatch(manifest.transaction_id) is None:
        return False
    if _diagnostic_node_kind(transaction_descriptor, journal.IDENTITY_NAME) != "regular":
        return False
    expected_review_kind = (
        "regular" if manifest.schema_version == journal.SCHEMA_VERSION else "absent"
    )
    if _diagnostic_node_kind(transaction_descriptor, journal.REVIEW_NAME) != expected_review_kind:
        return False
    raw_kind = _diagnostic_node_kind(transaction_descriptor, journal.RAW_PAYLOAD_NAME)
    if raw_kind != ("absent" if manifest.raw_sha256 is None else "regular"):
        return False

    prospective_kind = _diagnostic_node_kind(transaction_descriptor, journal.PROSPECTIVE_NAME)
    backup_kind = _diagnostic_backup_kind(transaction_descriptor)
    if manifest.phase in {"prepared", "accepted", "raw-persisted"}:
        return (
            live_kind == "directory" and prospective_kind == "directory" and backup_kind == "absent"
        )
    if live_kind not in {"directory", "absent"}:
        return False
    if manifest.phase == "swapping":
        return (prospective_kind, backup_kind) in {
            ("directory", "absent"),
            ("directory", "directory"),
            ("absent", "directory"),
        }
    return prospective_kind == "absent" and backup_kind == "directory"


def _diagnostic_workspace_node_kind(
    root_descriptor: int,
    parts: tuple[str, ...],
) -> str:
    if not parts or any(not part or part in {".", ".."} or "/" in part for part in parts):
        return "unsafe"
    directory_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    current_descriptor = root_descriptor
    opened_descriptors: list[int] = []
    try:
        for part in parts[:-1]:
            try:
                current_descriptor = os.open(
                    part,
                    directory_flags,
                    dir_fd=current_descriptor,
                )
            except FileNotFoundError:
                return "absent"
            except OSError:
                return "unsafe"
            opened_descriptors.append(current_descriptor)
            if not stat.S_ISDIR(os.fstat(current_descriptor).st_mode):
                return "unsafe"
        return _diagnostic_node_kind(current_descriptor, parts[-1])
    finally:
        for descriptor in reversed(opened_descriptors):
            os.close(descriptor)


def _diagnostic_backup_kind(transaction_descriptor: int) -> str:
    backup_kind = _diagnostic_node_kind(transaction_descriptor, journal.BACKUP_NAME)
    quarantines = [
        name
        for name in _bounded_diagnostic_names(
            transaction_descriptor,
            _MAX_DIAGNOSTIC_QUARANTINE_NAME_ENTRIES,
        )
        if name.startswith(storage.RETIRED_BACKUP_PREFIX)
    ]
    if len(quarantines) > 1 or (quarantines and backup_kind != "absent"):
        return "unsafe"
    if quarantines:
        return _diagnostic_node_kind(transaction_descriptor, quarantines[0])
    return backup_kind


def _bounded_diagnostic_names(descriptor: int, limit: int) -> tuple[str, ...]:
    names: list[str] = []
    with os.scandir(descriptor) as entries:
        for entry in entries:
            if len(names) == limit:
                raise IncompleteManifestError
            names.append(entry.name)
    return tuple(sorted(names))


def _diagnostic_node_kind(parent_descriptor: int, name: str) -> str:
    try:
        metadata = os.stat(name, dir_fd=parent_descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return "absent"
    if stat.S_ISREG(metadata.st_mode):
        return "regular"
    if stat.S_ISDIR(metadata.st_mode):
        return "directory"
    return "unsafe"


def _load_diagnostic_manifest(
    workspace: Workspace,
    transaction_name: str,
    transaction_descriptor: int,
) -> Manifest:
    manifest = journal.parse_manifest(
        _read_diagnostic_record(
            transaction_descriptor,
            journal.MANIFEST_NAME,
            _MAX_DIAGNOSTIC_MANIFEST_BYTES,
        )
    )
    if manifest.base_wiki_digest is None or manifest.prospective_digest is None:
        raise IncompleteManifestError
    journal.require_own_manifest(workspace, transaction_name, manifest)
    return manifest


def _check_diagnostic_identity(transaction_descriptor: int, manifest: Manifest) -> None:
    identity = journal.parse_identity(
        _read_diagnostic_record(
            transaction_descriptor,
            journal.IDENTITY_NAME,
            _MAX_DIAGNOSTIC_IDENTITY_BYTES,
        )
    )
    if (identity.review_digest is None) != (manifest.schema_version == 1):
        raise TransactionError("transaction identity does not belong to its schema version")
    if (
        identity.base_wiki_digest != manifest.base_wiki_digest
        or identity.prospective_digest != manifest.prospective_digest
    ):
        raise TransactionError("manifest identities do not match transaction identity")


def _read_diagnostic_record(transaction_descriptor: int, name: str, limit: int) -> bytes:
    """Read a regular file of an opened entry, but never more than it may have."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(name, flags, dir_fd=transaction_descriptor)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > limit:
            raise IncompleteManifestError
        content = bytearray()
        while len(content) <= limit:
            chunk = os.read(descriptor, min(65_536, limit + 1 - len(content)))
            if not chunk:
                return bytes(content)
            content.extend(chunk)
        raise IncompleteManifestError
    finally:
        os.close(descriptor)
