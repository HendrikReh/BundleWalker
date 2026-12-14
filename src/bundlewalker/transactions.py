# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import uuid
from collections.abc import Generator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Literal, cast

from bundlewalker.changes import ChangeValidationContext, build_prospective_wiki
from bundlewalker.coordination import LOCK_NAME, open_workspace_directory, workspace_lock
from bundlewalker.domain import (
    MAX_CHANGESET_DRAFTS,
    MAX_CHANGESET_SUMMARY_CHARACTERS,
    ChangeOperation,
    ChangeSet,
)
from bundlewalker.errors import (
    OkfError,
    ReviewMismatchError,
    ReviewNotFoundError,
    ReviewPendingError,
    ReviewStaleError,
    TransactionError,
)
from bundlewalker.okf.derived import tree_diff
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.paths import (
    belongs_to_another_program,
    is_os_metadata_name,
    names_of_other_programs,
)
from bundlewalker.workspace import RawSource, Workspace

_SCHEMA_VERSION = 2
_TRANSACTIONS_PATH = PurePosixPath(".bundlewalker/transactions")
# Scratch storage holds only disposable work: a review that is still being staged and
# finished transactions on their way to deletion. Nothing in it is ever authoritative.
_SCRATCH_PATH = PurePosixPath(".bundlewalker/scratch")
_STAGING_PREFIX = "staging-"
_RETIRED_PREFIX = "retired-"
# Quarantine storage keeps what an explicit repair set aside. BundleWalker never deletes it.
_QUARANTINE_PATH = PurePosixPath(".bundlewalker/quarantine")
_MANIFEST_NAME = "manifest.json"
_IDENTITY_NAME = "identity.json"
_REVIEW_NAME = "review.json"
_REVIEW_SCHEMA_VERSION = 1
_PROSPECTIVE_NAME = "prospective-wiki"
_BACKUP_NAME = "backup-wiki"
_VALIDATION_WORKSPACE_NAME = "validation-workspace"
_RAW_PAYLOAD_NAME = "raw-source"
_QUARANTINE_PREFIX = ".retired-backup-"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REVIEW_ID = re.compile(r"^[0-9a-f]{32}$")
_Phase = Literal["prepared", "accepted", "raw-persisted", "swapping", "new-live"]
_SCHEMA_V1_PHASES = frozenset({"prepared", "raw-persisted", "swapping", "new-live"})
_SCHEMA_V2_PHASES = frozenset({"prepared", "accepted", "raw-persisted", "swapping", "new-live"})
_MAX_DIAGNOSTIC_MANIFEST_BYTES = 1_048_576
# identity.json contains only three SHA-256 values; 4 KiB leaves ample format headroom.
_MAX_DIAGNOSTIC_IDENTITY_BYTES = 4_096
_MAX_DIAGNOSTIC_TRANSACTION_ENTRIES = 64
_UNREADABLE_REVIEW_DIFF = (
    "The stored records of this review are damaged, so its changes can be neither shown nor "
    "applied. Discard the review and prepare the change again.\n"
)
_MAX_DIAGNOSTIC_QUARANTINE_NAME_ENTRIES = 64


@dataclass(frozen=True, slots=True)
class PreparedTransaction:
    transaction_id: str
    workspace: Workspace
    transaction_dir: Path
    prospective_wiki: Path
    backup_wiki: Path
    change_set: ChangeSet
    raw_source: RawSource | None
    summary: str
    diff: str
    _identity: _Identity = field(init=False, repr=False, compare=False)

    @property
    def prospective_digest(self) -> str:
        return self._identity.prospective_digest

    @property
    def base_wiki_digest(self) -> str:
        return self._identity.base_wiki_digest

    @property
    def review_digest(self) -> str | None:
        return self._identity.review_digest


@dataclass(frozen=True, slots=True)
class QuiescentWorkspace:
    """Proof that recovery and review checks passed while the workspace lock is held."""

    workspace: Workspace


class ReviewKind(StrEnum):
    INGESTION = "ingestion"
    SYNTHESIS = "synthesis"
    REFRESH = "refresh"


class ReviewStatus(StrEnum):
    PENDING = "pending"
    STALE = "stale"


class TransactionDiagnosticStatus(StrEnum):
    CLEAN = "clean"
    PENDING = "pending"
    INTERRUPTED = "interrupted"
    MALFORMED = "malformed"
    BUSY = "busy"


class _RawDestinationCompatibility(StrEnum):
    COMPATIBLE = "compatible"
    DIFFERENT_DIGEST = "different-digest"
    INVALID_PARENT = "invalid-parent"
    NON_REGULAR = "non-regular"
    UNREADABLE = "unreadable"


@dataclass(frozen=True, slots=True)
class TransactionReview:
    review_id: str
    kind: ReviewKind
    status: ReviewStatus
    summary: str
    diff: str
    changed_paths: tuple[str, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class QuarantinedTransactionEntry:
    """One journal entry that an explicit repair moved out of the way without deleting it."""

    name: str
    quarantine_path: Path
    reason: str


@dataclass(frozen=True, slots=True)
class TransactionRepair:
    """What an explicit repair changed; empty when the workspace needed none."""

    quarantined: tuple[QuarantinedTransactionEntry, ...]
    restored_wiki_from: str | None


@dataclass(frozen=True, slots=True)
class _ReviewRecord:
    schema_version: int
    transaction_id: str
    kind: ReviewKind
    summary: str
    diff: str
    changed_paths: tuple[str, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class _DraftRecord:
    path: str
    operation: ChangeOperation
    base_digest: str | None


@dataclass(frozen=True, slots=True)
class _Manifest:
    schema_version: int
    transaction_id: str
    phase: _Phase
    prospective_path: str
    backup_path: str
    raw_path: str | None
    raw_sha256: str | None
    summary: str
    drafts: tuple[_DraftRecord, ...]
    prospective_digest: str | None = None
    base_wiki_digest: str | None = None


@dataclass(frozen=True, slots=True)
class _Identity:
    base_wiki_digest: str
    prospective_digest: str
    review_digest: str | None = None


class _IncompleteManifestError(Exception):
    pass


class _TreeContainsSymlinkError(TransactionError):
    """A tree that was to be hashed where it is holds a symbolic link."""


class _ConcurrentLiveEditError(Exception):
    pass


class _RawDestinationCompatibilityError(TransactionError):
    pass


class _RawPersistenceAmbiguityError(TransactionError):
    pass


def inspect_transaction_state(workspace: Workspace) -> TransactionDiagnosticStatus:
    """Classify private transaction state without recovering or mutating it."""
    try:
        return _inspect_transaction_state(workspace)
    except (OSError, TransactionError, _IncompleteManifestError):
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
            ".bundlewalker",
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
                _load_diagnostic_identity(transaction_descriptor, manifest)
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
                if manifest.schema_version == _SCHEMA_VERSION and manifest.phase == "prepared":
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
    manifest: _Manifest,
    live_kind: str,
) -> bool:
    if _REVIEW_ID.fullmatch(manifest.transaction_id) is None:
        return False
    if _diagnostic_node_kind(transaction_descriptor, _IDENTITY_NAME) != "regular":
        return False
    expected_review_kind = "regular" if manifest.schema_version == _SCHEMA_VERSION else "absent"
    if _diagnostic_node_kind(transaction_descriptor, _REVIEW_NAME) != expected_review_kind:
        return False
    raw_kind = _diagnostic_node_kind(transaction_descriptor, _RAW_PAYLOAD_NAME)
    if raw_kind != ("absent" if manifest.raw_sha256 is None else "regular"):
        return False

    prospective_kind = _diagnostic_node_kind(transaction_descriptor, _PROSPECTIVE_NAME)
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
    backup_kind = _diagnostic_node_kind(transaction_descriptor, _BACKUP_NAME)
    quarantines = [
        name
        for name in _bounded_diagnostic_names(
            transaction_descriptor,
            _MAX_DIAGNOSTIC_QUARANTINE_NAME_ENTRIES,
        )
        if name.startswith(_QUARANTINE_PREFIX)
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
                raise _IncompleteManifestError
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


def prepare_transaction(
    workspace: Workspace,
    change_set: ChangeSet,
    context: ChangeValidationContext,
    raw_source: RawSource | None,
    occurred_at: datetime,
    *,
    kind: ReviewKind,
) -> PreparedTransaction:
    """Build a reviewed wiki tree and durable journal without changing live knowledge."""
    with workspace_lock(workspace):
        transactions_root = _ensure_transactions_root(workspace)
        _recover_transactions_locked(workspace, transactions_root)
        existing = _get_pending_review_locked(workspace, transactions_root)
        if existing is not None:
            raise ReviewPendingError(existing.review_id)
        return _prepare_transaction_locked(
            workspace,
            change_set,
            context,
            raw_source,
            occurred_at,
            kind=kind,
            transactions_root=transactions_root,
        )


def _prepare_transaction_locked(
    workspace: Workspace,
    change_set: ChangeSet,
    context: ChangeValidationContext,
    raw_source: RawSource | None,
    occurred_at: datetime,
    *,
    kind: ReviewKind,
    transactions_root: Path,
) -> PreparedTransaction:
    _validate_source_pair(context, raw_source)
    _validate_configured_wiki(workspace)
    transaction_id = uuid.uuid4().hex
    transaction_dir = transactions_root / transaction_id
    prospective_wiki = transaction_dir / _PROSPECTIVE_NAME
    backup_wiki = transaction_dir / _BACKUP_NAME
    if transaction_dir.exists() or transaction_dir.is_symlink():
        raise TransactionError(f"transaction ID is already in use: {transaction_id}")

    # Staging takes many steps and is not atomic, so it happens in scratch storage. The
    # journal only ever gains a complete, authenticated entry, in one rename; an interrupted
    # preparation leaves nothing behind that recovery would have to interpret.
    scratch_root = _ensure_scratch_root(workspace)
    staging_dir = scratch_root / f"{_STAGING_PREFIX}{transaction_id}"
    staged_prospective = staging_dir / _PROSPECTIVE_NAME
    validation_root = staging_dir / _VALIDATION_WORKSPACE_NAME
    owns_staging_dir = False

    try:
        staging_dir.mkdir()
        owns_staging_dir = True
        _sync_directory(scratch_root)
        validation_workspace = Workspace(root=validation_root, config=workspace.config)
        _stage_validation_workspace(workspace, validation_workspace, raw_source)
        build_prospective_wiki(
            validation_workspace,
            change_set,
            context,
            staged_prospective,
            occurred_at,
        )
        diff = tree_diff(workspace.wiki_dir, staged_prospective)
        prospective_digest = _tree_digest(staged_prospective)
        base_wiki_digest = _tree_digest(validation_workspace.wiki_dir)
        review = _ReviewRecord(
            schema_version=_REVIEW_SCHEMA_VERSION,
            transaction_id=transaction_id,
            kind=kind,
            summary=change_set.summary,
            diff=diff,
            changed_paths=tuple(_canonical_concept_id(draft.path) for draft in change_set.drafts),
            created_at=occurred_at,
        )
        manifest = _Manifest(
            schema_version=_SCHEMA_VERSION,
            transaction_id=transaction_id,
            phase="prepared",
            prospective_path=_workspace_relative(workspace, prospective_wiki),
            backup_path=_workspace_relative(workspace, backup_wiki),
            raw_path=(
                _validated_raw_relative(workspace, raw_source.stored_relative_path)
                if raw_source is not None
                else None
            ),
            raw_sha256=raw_source.sha256 if raw_source is not None else None,
            summary=change_set.summary,
            drafts=tuple(
                _DraftRecord(
                    path=_canonical_concept_id(draft.path),
                    operation=draft.operation,
                    base_digest=draft.base_digest,
                )
                for draft in change_set.drafts
            ),
            prospective_digest=prospective_digest,
            base_wiki_digest=base_wiki_digest,
        )
        _write_raw_payload(staging_dir, raw_source)
        _remove_tree(validation_root)
        _write_review(staging_dir, review)
        identity = _Identity(
            base_wiki_digest=base_wiki_digest,
            prospective_digest=prospective_digest,
            review_digest=_review_digest(staging_dir),
        )
        _write_identity(staging_dir, identity)
        _write_manifest(staging_dir, manifest)
        _publish_staged_transaction(staging_dir, transaction_dir)
        owns_staging_dir = False
    except OSError as exc:
        if owns_staging_dir:
            _remove_scratch_entry(staging_dir)
        raise TransactionError("could not prepare transaction staging") from exc
    except BaseException:
        if owns_staging_dir:
            _remove_scratch_entry(staging_dir)
        raise

    prepared = PreparedTransaction(
        transaction_id=transaction_id,
        workspace=workspace,
        transaction_dir=transaction_dir,
        prospective_wiki=prospective_wiki,
        backup_wiki=backup_wiki,
        change_set=change_set,
        raw_source=raw_source,
        summary=change_set.summary,
        diff=diff,
    )
    object.__setattr__(prepared, "_identity", identity)
    return prepared


def commit_transaction(prepared: PreparedTransaction) -> None:
    """Apply a review through its validated legacy in-memory handle."""
    with workspace_lock(prepared.workspace):
        manifest = _load_manifest(prepared.workspace, prepared.transaction_dir)
        prospective, backup = _manifest_paths(
            prepared.workspace,
            prepared.transaction_dir,
            manifest,
        )
        _validate_prepared_handle(prepared, manifest, prospective, backup)
        _accept_and_commit_locked(prepared.workspace, prepared.transaction_dir, manifest)


def apply_pending_review(workspace: Workspace, review_id: str) -> None:
    """Apply the current durable review selected by its opaque identity."""
    with workspace_lock(workspace):
        transaction_dir, manifest = _require_pending_manifest_locked(workspace, review_id)
        review = _load_transaction_review(workspace, transaction_dir, manifest)
        if review.status is ReviewStatus.STALE:
            raise ReviewStaleError(f"pending review is stale: {review_id}")
        _accept_and_commit_locked(
            workspace,
            transaction_dir,
            manifest,
            content_is_current=True,
        )


def _accept_and_commit_locked(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
    *,
    content_is_current: bool = False,
) -> None:
    """Make the last checks on a pending review, accept it, and carry the commit out.

    ``content_is_current`` says that the caller has just found the review pending: under the
    lock it still holds, the staged proposal, the live wiki and the live concepts all matched
    what was reviewed. They are then not read a second time before the review is accepted.
    The commit reads the proposal again before the swap and the replaced wiki after it.
    """
    if manifest.phase != "prepared":
        raise TransactionError(f"transaction is not pending: {manifest.phase}")
    try:
        _verify_pending_transaction(
            workspace,
            transaction_dir,
            manifest,
            content_is_current=content_is_current,
        )
    except _RawDestinationCompatibilityError as exc:
        raise ReviewStaleError(f"pending review is stale because {exc}") from exc
    # The commit carries over what other programs keep in the wiki right before the swap.
    # Doing it here as well shows whether it can be done while the review can still wait.
    prospective, _ = _manifest_paths(workspace, transaction_dir, manifest)
    _carry_over_other_programs_entries(workspace, prospective)
    manifest = replace(manifest, phase="accepted")
    _write_manifest(transaction_dir, manifest)
    _resume_accepted_commit_locked(workspace, transaction_dir, manifest)


def _resume_accepted_commit_locked(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
) -> None:
    if manifest.phase not in {"accepted", "raw-persisted", "swapping"}:
        raise TransactionError(f"transaction decision cannot resume from phase: {manifest.phase}")
    identity = _load_authenticated_identity(transaction_dir, manifest)
    prospective, backup = _manifest_paths(workspace, transaction_dir, manifest)

    if manifest.phase == "accepted":
        try:
            _persist_raw_source(workspace, transaction_dir, manifest)
        except _RawDestinationCompatibilityError as exc:
            _restore_accepted_review_after_raw_conflict(
                workspace,
                transaction_dir,
                manifest,
            )
            raise ReviewStaleError(f"pending review is stale because {exc}") from exc
        manifest = replace(manifest, phase="raw-persisted")
        _write_manifest(transaction_dir, manifest)
    else:
        _persist_raw_source(
            workspace,
            transaction_dir,
            manifest,
            require_existing=True,
        )
    _verify_prospective(
        prospective,
        workspace,
        identity.prospective_digest,
        lint=True,
    )
    _sync_tree(prospective)
    # The last look at the live wiki comes before the swap and not in the middle of it:
    # whatever runs between the two renames runs while the workspace has no wiki directory.
    _sync_tree(workspace.wiki_dir)
    if _materialized_tree_digest(workspace.wiki_dir, transaction_dir) != identity.base_wiki_digest:
        _cleanup_transaction(workspace, transaction_dir)
        raise TransactionError("live wiki changed during swap")

    if manifest.phase != "swapping":
        manifest = replace(manifest, phase="swapping")
        _write_manifest(transaction_dir, manifest)
    try:
        # The swap replaces the whole directory. Last of all before it, the new wiki gets
        # what other programs keep in the live one, as it is at this moment.
        _carry_over_other_programs_entries(workspace, prospective)
        _rename_workspace_entries(
            workspace,
            ((workspace.wiki_dir, backup), (prospective, workspace.wiki_dir)),
        )
        _sync_tree(workspace.wiki_dir)
        manifest = replace(manifest, phase="new-live")
        _write_manifest(transaction_dir, manifest)
        _verify_prospective(
            workspace.wiki_dir,
            workspace,
            identity.prospective_digest,
            lint=True,
        )
        _sync_tree(backup)
        final_base = _materialized_tree_digest(backup, transaction_dir)
        if final_base != identity.base_wiki_digest:
            _restore_concurrent_backup(workspace, transaction_dir, backup)
            raise _ConcurrentLiveEditError("live wiki changed during swap")
        _quarantine_backup_and_cleanup(
            workspace,
            transaction_dir,
            backup,
            identity.base_wiki_digest,
        )
    except _ConcurrentLiveEditError as exc:
        raise TransactionError(str(exc)) from exc
    except (OSError, TransactionError) as exc:
        if _swap_has_not_begun(workspace, prospective, backup):
            # Nothing has moved, so there is nothing to put right. Recovery would resume
            # this accepted commit, which is the very thing that has just failed, and would
            # do so from inside every one of its own failures. The review stays accepted,
            # and the next command tries the commit again.
            raise TransactionError(
                f"transaction commit failed before the wiki was replaced: {exc}"
            ) from exc
        _recover_after_commit_error(workspace, transaction_dir, identity, exc)


def _swap_has_not_begun(workspace: Workspace, prospective: Path, backup: Path) -> bool:
    """Whether the live wiki and the new one are both still where the commit found them."""
    return (
        workspace.wiki_dir.is_dir()
        and not workspace.wiki_dir.is_symlink()
        and prospective.is_dir()
        and not prospective.is_symlink()
        and not backup.exists()
        and not backup.is_symlink()
    )


def discard_transaction(prepared: PreparedTransaction) -> None:
    """Discard a review through its validated legacy in-memory handle."""
    with workspace_lock(prepared.workspace):
        manifest = _load_manifest(prepared.workspace, prepared.transaction_dir)
        prospective, backup = _manifest_paths(
            prepared.workspace,
            prepared.transaction_dir,
            manifest,
        )
        _validate_prepared_handle(prepared, manifest, prospective, backup)
        _discard_pending_manifest_locked(
            prepared.workspace,
            prepared.transaction_dir,
            manifest,
        )


def discard_pending_review(workspace: Workspace, review_id: str) -> None:
    """Discard the current durable review selected by its opaque identity.

    Discarding deletes only the private staged proposal, and a ``prepared`` manifest proves
    that BundleWalker has not touched live content for it. A damaged staged tree, raw payload,
    or review record therefore never prevents a proposal from being thrown away.
    """
    with workspace_lock(workspace):
        transaction_dir, manifest = _require_pending_manifest_locked(workspace, review_id)
        _discard_pending_manifest_locked(workspace, transaction_dir, manifest)


def _discard_pending_manifest_locked(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
) -> None:
    if manifest.phase != "prepared":
        raise TransactionError(f"only a pending review can be discarded: {manifest.phase}")
    _cleanup_transaction(workspace, transaction_dir)


def recover_transactions(workspace: Workspace) -> None:
    """Recover every interrupted transaction in stable order; safe to call repeatedly."""
    transactions_root = workspace.root.joinpath(*_TRANSACTIONS_PATH.parts)
    if not transactions_root.exists():
        return
    with workspace_lock(workspace):
        _recover_transactions_locked(workspace, transactions_root)


def repair_transactions(
    workspace: Workspace,
    *,
    occurred_at: datetime,
) -> TransactionRepair:
    """Set aside journal entries that automatic recovery refuses to act on.

    Automatic recovery fails closed whenever it cannot authenticate an entry, which keeps it
    from guessing but also blocks every later operation. This explicit, user-invoked step is
    the way out. Each such entry moves, unchanged, to quarantine storage; nothing is deleted,
    and pending reviews and recoverable transactions are left exactly as they are.

    If the live wiki directory is missing, an interrupted swap moved it into a transaction
    entry. Repair puts it back, provided exactly one unrecoverable entry holds exactly one
    displaced wiki; in any other case it refuses, because it would have to guess.
    """
    transactions_root = workspace.root.joinpath(*_TRANSACTIONS_PATH.parts)
    if not transactions_root.exists() and not transactions_root.is_symlink():
        return TransactionRepair(quarantined=(), restored_wiki_from=None)
    with workspace_lock(workspace):
        _validate_transactions_root(workspace, transactions_root)
        _sweep_scratch(workspace)
        unrecoverable = _unrecoverable_entries(workspace, transactions_root)
        if not unrecoverable:
            return TransactionRepair(quarantined=(), restored_wiki_from=None)
        restored_wiki_from: str | None = None
        if not _validate_configured_wiki(workspace, allow_missing=True):
            displaced = _displaced_wiki(unrecoverable)
            _rename_workspace_entry(workspace, displaced, workspace.wiki_dir)
            _sync_tree(workspace.wiki_dir)
            restored_wiki_from = displaced.parent.name
        quarantine_root = _ensure_quarantine_root(workspace)
        stamp = occurred_at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        return TransactionRepair(
            quarantined=tuple(
                _quarantine_entry(quarantine_root, entry, reason, stamp)
                for entry, reason in unrecoverable
            ),
            restored_wiki_from=restored_wiki_from,
        )


def _unrecoverable_entries(
    workspace: Workspace,
    transactions_root: Path,
) -> list[tuple[Path, str]]:
    try:
        entries = sorted(transactions_root.iterdir(), key=lambda path: path.name)
    except OSError as exc:
        raise TransactionError("could not inspect transaction storage") from exc
    unrecoverable: list[tuple[Path, str]] = []
    pending: list[Path] = []
    for entry in entries:
        if _is_os_metadata_file(entry):
            continue
        if entry.is_symlink() or not entry.is_dir():
            unrecoverable.append((entry, "entry is not a transaction directory"))
            continue
        try:
            pending_review_id = _recover_transaction_entry(workspace, entry)
        except TransactionError as exc:
            unrecoverable.append((entry, str(exc)))
            continue
        if pending_review_id is not None:
            pending.append(entry)
    if len(pending) > 1:
        unrecoverable.extend(
            (entry, "workspace contains more than one pending review") for entry in pending
        )
    return unrecoverable


def _displaced_wiki(unrecoverable: list[tuple[Path, str]]) -> Path:
    """Return the one wiki tree that an interrupted swap moved out of the live location."""
    candidates: list[Path] = []
    for entry, _reason in unrecoverable:
        if entry.is_symlink() or not entry.is_dir():
            continue
        try:
            names = sorted(path.name for path in entry.iterdir())
        except OSError as exc:
            raise TransactionError(f"could not inspect transaction entry: {entry.name}") from exc
        for name in names:
            if name != _BACKUP_NAME and not name.startswith(_QUARANTINE_PREFIX):
                continue
            candidate = entry / name
            if candidate.is_dir() and not candidate.is_symlink():
                candidates.append(candidate)
    if len(candidates) != 1:
        raise TransactionError(
            "repair refused: the live wiki directory is missing and "
            f"{len(candidates)} displaced wiki trees were found where exactly one is required; "
            "restore the wiki directory before repairing"
        )
    return candidates[0]


def _ensure_quarantine_root(workspace: Workspace) -> Path:
    private_root = workspace.root / ".bundlewalker"
    quarantine_root = workspace.root.joinpath(*_QUARANTINE_PATH.parts)
    if quarantine_root.is_symlink():
        raise TransactionError(f"transaction quarantine path is a symlink: {quarantine_root}")
    try:
        if not quarantine_root.exists():
            quarantine_root.mkdir(mode=0o700)
            _sync_directory(private_root)
        elif not quarantine_root.is_dir():
            raise TransactionError("transaction quarantine storage is not a regular directory")
    except OSError as exc:
        raise TransactionError("could not create transaction quarantine storage") from exc
    return quarantine_root


def _quarantine_entry(
    quarantine_root: Path,
    entry: Path,
    reason: str,
    stamp: str,
) -> QuarantinedTransactionEntry:
    destination = quarantine_root / f"{stamp}-{entry.name}"
    collision = 2
    while destination.exists() or destination.is_symlink():
        destination = quarantine_root / f"{stamp}-{entry.name}-{collision}"
        collision += 1
    try:
        os.rename(entry, destination)
    except OSError as exc:
        raise TransactionError(f"could not set aside transaction entry: {entry.name}") from exc
    _sync_directory(entry.parent)
    _sync_directory(quarantine_root)
    return QuarantinedTransactionEntry(
        name=entry.name,
        quarantine_path=destination,
        reason=reason,
    )


def get_pending_review(workspace: Workspace) -> TransactionReview | None:
    """Return the workspace's durable pending review, including live staleness."""
    transactions_root = workspace.root.joinpath(*_TRANSACTIONS_PATH.parts)
    if not transactions_root.exists():
        return None
    with workspace_lock(workspace):
        _recover_transactions_locked(workspace, transactions_root)
        return _get_pending_review_locked(workspace, transactions_root)


def ensure_no_pending_review(workspace: Workspace) -> None:
    """Raise when the workspace already contains a durable pending review."""
    pending = get_pending_review(workspace)
    if pending is not None:
        raise ReviewPendingError(pending.review_id)


@contextmanager
def quiescent_workspace(workspace: Workspace) -> Generator[QuiescentWorkspace]:
    """Recover and retain the workspace lock while no durable review remains."""
    transactions_root = workspace.root.joinpath(*_TRANSACTIONS_PATH.parts)
    with workspace_lock(workspace):
        if transactions_root.exists() or transactions_root.is_symlink():
            _recover_transactions_locked(workspace, transactions_root)
            pending = _get_pending_review_locked(workspace, transactions_root)
            if pending is not None:
                raise ReviewPendingError(pending.review_id)
        yield QuiescentWorkspace(workspace)


def _require_pending_manifest_locked(
    workspace: Workspace,
    review_id: object,
) -> tuple[Path, _Manifest]:
    if not isinstance(review_id, str) or _REVIEW_ID.fullmatch(review_id) is None:
        raise ReviewMismatchError("review ID does not match the pending review")
    transactions_root = workspace.root.joinpath(*_TRANSACTIONS_PATH.parts)
    if not transactions_root.exists():
        raise ReviewNotFoundError("workspace has no pending review")
    _recover_transactions_locked(workspace, transactions_root)

    found: tuple[Path, _Manifest] | None = None
    for transaction_dir in _transaction_directories(transactions_root):
        try:
            manifest = _load_manifest(workspace, transaction_dir)
        except _IncompleteManifestError as exc:
            raise TransactionError("pending transaction manifest is unavailable") from exc
        if manifest.schema_version != _SCHEMA_VERSION or manifest.phase != "prepared":
            continue
        if found is not None:
            raise TransactionError("workspace contains more than one pending review")
        found = transaction_dir, manifest

    if found is None:
        raise ReviewNotFoundError("workspace has no pending review")
    transaction_dir, manifest = found
    if manifest.transaction_id != review_id:
        raise ReviewMismatchError("review ID does not match the pending review")
    return transaction_dir, manifest


def _load_transaction_review(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
) -> TransactionReview:
    return _pending_review_from_manifest(workspace, transaction_dir, manifest)


def _recover_transactions_locked(
    workspace: Workspace,
    transactions_root: Path,
) -> None:
    _validate_transactions_root(workspace, transactions_root)
    _sweep_scratch(workspace)

    pending_review_ids: list[str] = []
    for transaction_dir in _transaction_directories(transactions_root):
        pending_review_id = _recover_transaction_entry(workspace, transaction_dir)
        if pending_review_id is None:
            continue
        pending_review_ids.append(pending_review_id)
        if len(pending_review_ids) > 1:
            raise TransactionError("workspace contains more than one pending review")


def _validate_transactions_root(workspace: Workspace, transactions_root: Path) -> None:
    if transactions_root.is_symlink() or not transactions_root.is_dir():
        raise TransactionError("transaction storage is not a regular directory")
    if not transactions_root.resolve(strict=False).is_relative_to(
        workspace.root.resolve(strict=False)
    ):
        raise TransactionError("transaction storage escapes workspace")


def _transaction_directories(transactions_root: Path) -> list[Path]:
    """Return journal entries in stable order, skipping operating-system metadata files."""
    try:
        entries = sorted(transactions_root.iterdir(), key=lambda path: path.name)
    except OSError as exc:
        raise TransactionError("could not inspect transaction storage") from exc
    directories: list[Path] = []
    for entry in entries:
        if _is_os_metadata_file(entry):
            continue
        if entry.is_symlink() or not entry.is_dir():
            raise TransactionError(f"invalid transaction entry: {entry.name}")
        directories.append(entry)
    return directories


def _is_os_metadata_file(path: Path) -> bool:
    if not is_os_metadata_name(path.name):
        return False
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _recover_transaction_entry(workspace: Workspace, transaction_dir: Path) -> str | None:
    """Recover one journal entry; return its review ID when it is a pending review.

    A pending review is inert: its ``prepared`` manifest records that no live content has
    been touched for it. Recovery therefore only confirms that nothing contradicts that and
    leaves the proposal alone. Whether the proposal can still be shown or applied is decided
    where it is used, so a damaged proposal never blocks reading, recovery, or its discard.
    """
    try:
        try:
            manifest = _load_manifest(workspace, transaction_dir)
        except _IncompleteManifestError:
            _recover_transaction(workspace, transaction_dir)
            return None
        if manifest.schema_version == _SCHEMA_VERSION and manifest.phase == "prepared":
            _validate_pending_topology(workspace, transaction_dir, manifest)
            return manifest.transaction_id
        _recover_transaction(workspace, transaction_dir)
    except OSError as exc:
        raise TransactionError(f"could not recover transaction: {transaction_dir.name}") from exc
    return None


def _validate_pending_topology(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
) -> None:
    """Reject a pending entry that shows any sign of a wiki swap.

    A missing or altered staged tree is not checked here: it makes the review stale and
    discardable, but it is not evidence that live content was touched.
    """
    _prospective, backup = _manifest_paths(workspace, transaction_dir, manifest)
    backup = _recovery_backup_path(transaction_dir, backup)
    if _directory_exists(backup, "transaction backup"):
        raise TransactionError("pending transaction unexpectedly contains a backup wiki")


def _get_pending_review_locked(
    workspace: Workspace,
    transactions_root: Path,
) -> TransactionReview | None:
    pending: TransactionReview | None = None
    for transaction_dir in _transaction_directories(transactions_root):
        try:
            manifest = _load_manifest(workspace, transaction_dir)
        except _IncompleteManifestError as exc:
            raise TransactionError("pending transaction manifest is unavailable") from exc
        if manifest.schema_version != _SCHEMA_VERSION or manifest.phase != "prepared":
            continue
        loaded = _pending_review_from_manifest(workspace, transaction_dir, manifest)
        if pending is not None:
            raise TransactionError("workspace contains more than one pending review")
        pending = loaded
    return pending


def _pending_review_from_manifest(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
) -> TransactionReview:
    try:
        identity, review = _authenticated_review_records(transaction_dir, manifest)
    except TransactionError:
        return _unreadable_review(transaction_dir, manifest)
    prospective, _backup = _manifest_paths(workspace, transaction_dir, manifest)
    staged_proposal_intact = _staged_proposal_is_intact(
        workspace,
        transaction_dir,
        manifest,
        prospective,
        identity,
    )
    raw_destination_compatible = (
        _raw_destination_compatibility(workspace, manifest)
        is _RawDestinationCompatibility.COMPATIBLE
    )

    live_matches_base = _directory_exists(workspace.wiki_dir, "live wiki") and (
        _materialized_tree_digest(workspace.wiki_dir, transaction_dir) == identity.base_wiki_digest
    )
    preconditions_match = live_matches_base and _draft_preconditions_match(
        workspace,
        manifest.drafts,
    )
    return TransactionReview(
        review_id=review.transaction_id,
        kind=review.kind,
        status=(
            ReviewStatus.PENDING
            if (
                staged_proposal_intact
                and live_matches_base
                and preconditions_match
                and raw_destination_compatible
            )
            else ReviewStatus.STALE
        ),
        summary=review.summary,
        diff=review.diff,
        changed_paths=review.changed_paths,
        created_at=review.created_at,
    )


def _unreadable_review(transaction_dir: Path, manifest: _Manifest) -> TransactionReview:
    """Describe a pending review whose own records no longer vouch for each other.

    Its stored diff and metadata cannot be trusted, so none of them is shown. The review is
    reported from the manifest alone and as stale, which is what it is to the user: a
    proposal that cannot be applied any more and has to be discarded.
    """
    try:
        written_at = (transaction_dir / _MANIFEST_NAME).stat().st_mtime
    except OSError as exc:
        raise TransactionError("could not inspect pending transaction manifest") from exc
    if manifest.raw_path is not None:
        kind = ReviewKind.INGESTION
    elif any(draft.operation is ChangeOperation.REPLACE for draft in manifest.drafts):
        kind = ReviewKind.REFRESH
    else:
        kind = ReviewKind.SYNTHESIS
    return TransactionReview(
        review_id=manifest.transaction_id,
        kind=kind,
        status=ReviewStatus.STALE,
        summary=manifest.summary,
        diff=_UNREADABLE_REVIEW_DIFF,
        changed_paths=tuple(draft.path for draft in manifest.drafts),
        created_at=datetime.fromtimestamp(written_at, tz=UTC),
    )


def _staged_proposal_is_intact(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
    prospective: Path,
    identity: _Identity,
) -> bool:
    """Return whether the staged raw payload and wiki tree still match the reviewed bytes.

    Damage to staged content makes a review impossible to apply, exactly like a live edit
    does, so it is reported as a stale review that stays inspectable and discardable instead
    of an error that blocks every operation on the workspace.
    """
    try:
        _verify_pending_raw_payload(transaction_dir, manifest)
        _verify_prospective(prospective, workspace, identity.prospective_digest, lint=False)
    except TransactionError:
        return False
    return True


def _verify_pending_raw_payload(transaction_dir: Path, manifest: _Manifest) -> None:
    payload = transaction_dir / _RAW_PAYLOAD_NAME
    if manifest.raw_sha256 is None:
        if payload.exists() or payload.is_symlink():
            raise TransactionError("transaction raw payload has no manifest identity")
        return
    if payload.is_symlink() or not payload.is_file():
        raise TransactionError("transaction raw payload is missing")
    if _file_digest(payload) != manifest.raw_sha256:
        raise TransactionError("transaction raw payload has a different digest")


def _load_authenticated_identity(
    transaction_dir: Path,
    manifest: _Manifest,
) -> _Identity:
    identity, _review = _authenticated_review_records(transaction_dir, manifest)
    return identity


def _authenticated_review_records(
    transaction_dir: Path,
    manifest: _Manifest,
) -> tuple[_Identity, _ReviewRecord]:
    """Load the identity and review record that the manifest and each other vouch for."""
    try:
        identity = _load_identity(transaction_dir)
    except _IncompleteManifestError as exc:
        raise TransactionError("transaction review identity is unavailable") from exc
    if identity.review_digest is None:
        raise TransactionError("transaction review identity is missing its review digest")
    if (
        manifest.base_wiki_digest != identity.base_wiki_digest
        or manifest.prospective_digest != identity.prospective_digest
    ):
        raise TransactionError("manifest identities do not match transaction review identity")
    review = _validate_manifest_review(transaction_dir, manifest)
    if review is None:
        raise TransactionError("pending transaction does not contain a durable review")
    return identity, review


def _verify_pending_transaction(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
    *,
    content_is_current: bool = False,
) -> None:
    """Check what has to hold before a pending review is accepted.

    The checks that read a whole tree are the ones a review's status is worked out from, so a
    caller that has just found the review pending passes ``content_is_current`` to leave them
    out. Where the trees are, and whether the raw destination is still free, is always checked.
    """
    if manifest.schema_version != _SCHEMA_VERSION or manifest.phase != "prepared":
        raise TransactionError(f"transaction is not pending: {manifest.phase}")
    identity = _load_authenticated_identity(transaction_dir, manifest)
    prospective, backup = _manifest_paths(workspace, transaction_dir, manifest)
    if not content_is_current:
        _verify_pending_raw_payload(transaction_dir, manifest)
    _validate_configured_wiki(workspace)
    if not content_is_current:
        _verify_prospective(prospective, workspace, identity.prospective_digest, lint=False)
        _revalidate_operations(workspace, manifest.drafts)
        _verify_live_base(workspace, transaction_dir, manifest)
    if backup.exists() or backup.is_symlink():
        raise TransactionError(f"transaction backup already exists: {backup}")
    if workspace.wiki_dir.is_symlink() or not workspace.wiki_dir.is_dir():
        raise TransactionError("live wiki is not a regular directory")
    _require_compatible_raw_destination(workspace, manifest)


def _raw_destination_compatibility(
    workspace: Workspace,
    manifest: _Manifest,
) -> _RawDestinationCompatibility:
    if manifest.raw_path is None:
        if manifest.raw_sha256 is not None:
            raise TransactionError("transaction raw identity is incomplete")
        return _RawDestinationCompatibility.COMPATIBLE
    if manifest.raw_sha256 is None:
        raise TransactionError("transaction raw identity is incomplete")

    relative_value = _validated_raw_manifest_relative(workspace, Path(manifest.raw_path))
    relative = PurePosixPath(relative_value)
    try:
        with open_workspace_directory(
            workspace,
            relative.parts[:-1],
            label="raw destination parent",
        ) as parent_descriptor:
            try:
                metadata = os.stat(
                    relative.name,
                    dir_fd=parent_descriptor,
                    follow_symlinks=False,
                )
            except FileNotFoundError:
                return _RawDestinationCompatibility.COMPATIBLE
            except OSError:
                return _RawDestinationCompatibility.UNREADABLE
            if not stat.S_ISREG(metadata.st_mode):
                return _RawDestinationCompatibility.NON_REGULAR
            try:
                digest = _file_digest_at(parent_descriptor, relative.name)
            except TransactionError:
                return _RawDestinationCompatibility.UNREADABLE
            if digest != manifest.raw_sha256:
                return _RawDestinationCompatibility.DIFFERENT_DIGEST
    except TransactionError:
        return _RawDestinationCompatibility.INVALID_PARENT
    return _RawDestinationCompatibility.COMPATIBLE


def _require_compatible_raw_destination(
    workspace: Workspace,
    manifest: _Manifest,
) -> None:
    compatibility = _raw_destination_compatibility(workspace, manifest)
    if compatibility is not _RawDestinationCompatibility.COMPATIBLE:
        raise _raw_destination_compatibility_error(compatibility)


def _raw_destination_compatibility_error(
    compatibility: _RawDestinationCompatibility,
) -> _RawDestinationCompatibilityError:
    messages = {
        _RawDestinationCompatibility.DIFFERENT_DIGEST: ("raw destination has a different digest"),
        _RawDestinationCompatibility.INVALID_PARENT: (
            "raw destination parent is missing, linked, or not a directory"
        ),
        _RawDestinationCompatibility.NON_REGULAR: ("raw destination is not a regular file"),
        _RawDestinationCompatibility.UNREADABLE: ("raw destination could not be authenticated"),
    }
    if compatibility is _RawDestinationCompatibility.COMPATIBLE:
        raise AssertionError("compatible raw destination has no compatibility error")
    return _RawDestinationCompatibilityError(messages[compatibility])


def _draft_preconditions_match(
    workspace: Workspace,
    drafts: tuple[_DraftRecord, ...],
) -> bool:
    try:
        live_documents = OkfRepository(workspace.wiki_dir).scan()
    except OkfError:
        return False
    folded_live = {concept_id.casefold(): concept_id for concept_id in live_documents}
    for draft in drafts:
        if draft.operation is ChangeOperation.REPLACE:
            existing = live_documents.get(draft.path)
            if existing is None or existing.digest != draft.base_digest:
                return False
        elif draft.path.casefold() in folded_live:
            return False
    return True


def _recover_transaction(
    workspace: Workspace,
    transaction_dir: Path,
    expected_identity: _Identity | None = None,
) -> None:
    try:
        identity = _load_identity(transaction_dir)
    except _IncompleteManifestError:
        if expected_identity is None:
            try:
                manifest_without_identity = _load_manifest(workspace, transaction_dir)
            except _IncompleteManifestError:
                if _has_durable_transaction_state(transaction_dir):
                    raise TransactionError(
                        "schema-v2 transaction authentication state is unavailable"
                    ) from None
            else:
                if (
                    manifest_without_identity.schema_version == _SCHEMA_VERSION
                    or _has_review_artifact(transaction_dir)
                ):
                    raise TransactionError(
                        "schema-v2 transaction identity is unavailable"
                    ) from None
            _recover_without_identity(workspace, transaction_dir)
            return
        identity = expected_identity
    if expected_identity is not None and identity != expected_identity:
        raise TransactionError("transaction identity does not match the prepared review")

    try:
        manifest = _load_manifest(workspace, transaction_dir)
    except _IncompleteManifestError:
        if transaction_dir.exists() and (
            identity.review_digest is not None or _has_review_artifact(transaction_dir)
        ):
            raise TransactionError("schema-v2 transaction manifest is unavailable") from None
        _recover_known_topology(
            workspace,
            transaction_dir,
            None,
            transaction_dir / _PROSPECTIVE_NAME,
            transaction_dir / _BACKUP_NAME,
            identity,
        )
        return

    if manifest.schema_version == 1 and (
        identity.review_digest is not None or _has_review_artifact(transaction_dir)
    ):
        raise TransactionError("legacy transaction contains schema-v2 authentication state")

    prospective, backup = _manifest_paths(workspace, transaction_dir, manifest)
    if (
        manifest.base_wiki_digest != identity.base_wiki_digest
        or manifest.prospective_digest != identity.prospective_digest
    ):
        raise TransactionError("manifest identities do not match transaction identity")
    _validate_manifest_review(transaction_dir, manifest)
    if manifest.schema_version == _SCHEMA_VERSION and manifest.phase != "prepared":
        _recover_accepted_transaction(workspace, transaction_dir, manifest, identity)
        return
    _recover_known_topology(
        workspace,
        transaction_dir,
        manifest.phase,
        prospective,
        backup,
        identity,
    )


def _has_review_artifact(transaction_dir: Path) -> bool:
    review_path = transaction_dir / _REVIEW_NAME
    return review_path.exists() or review_path.is_symlink()


def _has_durable_transaction_state(transaction_dir: Path) -> bool:
    fixed_artifacts = (
        transaction_dir / _MANIFEST_NAME,
        transaction_dir / _IDENTITY_NAME,
        transaction_dir / _REVIEW_NAME,
        transaction_dir / _PROSPECTIVE_NAME,
        transaction_dir / _BACKUP_NAME,
        transaction_dir / _RAW_PAYLOAD_NAME,
    )
    if any(path.exists() or path.is_symlink() for path in fixed_artifacts):
        return True
    try:
        return any(path.name.startswith(_QUARANTINE_PREFIX) for path in transaction_dir.iterdir())
    except OSError as exc:
        raise TransactionError("could not inspect incomplete transaction state") from exc


def _recover_accepted_transaction(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
    identity: _Identity,
) -> None:
    prospective, backup = _manifest_paths(workspace, transaction_dir, manifest)
    recovery_backup = _recovery_backup_path(transaction_dir, backup)
    resumes_before_swap = False
    if manifest.phase != "accepted":
        live_exists = _directory_exists(workspace.wiki_dir, "live wiki")
        prospective_exists = _directory_exists(prospective, "prospective wiki")
        backup_exists = _directory_exists(recovery_backup, "transaction backup")
        resumes_before_swap = (
            manifest.phase in {"raw-persisted", "swapping"}
            and live_exists
            and prospective_exists
            and not backup_exists
        )
        if not resumes_before_swap:
            invalid_pre_swap = manifest.phase == "raw-persisted" or (
                manifest.phase == "swapping"
                and live_exists
                and not backup_exists
                and _classify_tree(workspace.wiki_dir, transaction_dir, identity) == "base"
            )
            if invalid_pre_swap:
                raise TransactionError("later accepted transaction has invalid pre-swap topology")
            _recover_known_topology(
                workspace,
                transaction_dir,
                manifest.phase,
                prospective,
                backup,
                identity,
            )
            return

    backup = recovery_backup
    _verify_pending_raw_payload(transaction_dir, manifest)
    _verify_prospective(prospective, workspace, identity.prospective_digest, lint=False)
    if _directory_exists(backup, "transaction backup"):
        raise TransactionError("accepted transaction unexpectedly contains a backup wiki")
    if not _directory_exists(workspace.wiki_dir, "live wiki"):
        raise TransactionError("accepted transaction has no authenticated live wiki")

    live_identity = _classify_tree(workspace.wiki_dir, transaction_dir, identity)
    if resumes_before_swap:
        if live_identity != "base":
            raise TransactionError("later accepted transaction live wiki identity is invalid")
        _validate_configured_wiki(workspace)
        _revalidate_operations(workspace, manifest.drafts)
        _resume_accepted_commit_locked(workspace, transaction_dir, manifest)
        return
    if live_identity == "base":
        _validate_configured_wiki(workspace)
        _revalidate_operations(workspace, manifest.drafts)
        if (
            _raw_destination_compatibility(workspace, manifest)
            is not _RawDestinationCompatibility.COMPATIBLE
        ):
            _restore_accepted_review_after_raw_conflict(
                workspace,
                transaction_dir,
                manifest,
            )
            return
        _resume_accepted_commit_locked(workspace, transaction_dir, manifest)
        return
    if live_identity == "new" and _new_tree_lints(workspace.wiki_dir, workspace):
        _persist_raw_source(workspace, transaction_dir, manifest)
        _cleanup_transaction(workspace, transaction_dir)
        return

    # The accepted marker precedes every BundleWalker-owned raw/wiki mutation. An
    # otherwise authenticated transaction with a different live tree therefore
    # represents an external edit. Rollback is safe only when raw persistence has
    # provably not crossed its own manifest boundary.
    if _raw_destination_exists(workspace, manifest):
        raise TransactionError("accepted transaction raw persistence is ambiguous")
    _cleanup_transaction(workspace, transaction_dir)


def _restore_accepted_review_after_raw_conflict(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
) -> None:
    if manifest.schema_version != _SCHEMA_VERSION or manifest.phase != "accepted":
        raise TransactionError("only an accepted schema-v2 review can be restored")
    identity = _load_authenticated_identity(transaction_dir, manifest)
    prospective, backup = _manifest_paths(workspace, transaction_dir, manifest)
    backup = _recovery_backup_path(transaction_dir, backup)
    _verify_pending_raw_payload(transaction_dir, manifest)
    _verify_prospective(prospective, workspace, identity.prospective_digest, lint=False)
    if _directory_exists(backup, "transaction backup"):
        raise TransactionError("accepted transaction unexpectedly contains a backup wiki")
    _validate_configured_wiki(workspace)
    if not _directory_exists(workspace.wiki_dir, "live wiki"):
        raise TransactionError("accepted transaction has no authenticated live wiki")
    _verify_live_base(workspace, transaction_dir, manifest)
    _revalidate_operations(workspace, manifest.drafts)
    if (
        _raw_destination_compatibility(workspace, manifest)
        is _RawDestinationCompatibility.COMPATIBLE
    ):
        raise TransactionError("accepted transaction raw persistence is ambiguous")
    _require_authenticated_raw_payload_links(transaction_dir, manifest, expected_links=1)
    _write_manifest(transaction_dir, replace(manifest, phase="prepared"))


def _recover_known_topology(
    workspace: Workspace,
    transaction_dir: Path,
    phase: _Phase | None,
    prospective: Path,
    backup: Path,
    identity: _Identity,
) -> None:
    _validate_configured_wiki(workspace, allow_missing=True)
    backup = _recovery_backup_path(transaction_dir, backup)
    live_exists = _directory_exists(workspace.wiki_dir, "live wiki")
    backup_exists = _directory_exists(backup, "transaction backup")
    prospective_exists = _directory_exists(prospective, "prospective wiki")
    live_identity = (
        _classify_tree(workspace.wiki_dir, transaction_dir, identity) if live_exists else None
    )
    backup_identity = _classify_tree(backup, transaction_dir, identity) if backup_exists else None
    prospective_identity = (
        _classify_tree(prospective, transaction_dir, identity) if prospective_exists else None
    )

    if backup_exists:
        if backup_identity != "base":
            raise TransactionError("transaction backup wiki identity does not match reviewed base")
        if not live_exists:
            _restore_exact_backup(workspace, transaction_dir, backup, identity)
            return
        if live_identity == "new" and _new_tree_lints(workspace.wiki_dir, workspace):
            _cleanup_transaction(workspace, transaction_dir)
            return
        if live_identity == "base":
            _cleanup_transaction(workspace, transaction_dir)
            return
        _restore_exact_backup(workspace, transaction_dir, backup, identity)
        return

    if live_exists:
        if live_identity == "base":
            _cleanup_transaction(workspace, transaction_dir)
            return
        if live_identity == "new" and _new_tree_lints(workspace.wiki_dir, workspace):
            _cleanup_transaction(workspace, transaction_dir)
            return
        raise TransactionError("live wiki identity matches neither reviewed base nor new tree")

    if (
        phase in {"swapping", "new-live"}
        and prospective_identity == "new"
        and _new_tree_lints(prospective, workspace)
    ):
        _sync_tree(prospective)
        _rename_workspace_entry(workspace, prospective, workspace.wiki_dir)
        _sync_tree(workspace.wiki_dir)
        _cleanup_transaction(workspace, transaction_dir)
        return
    raise TransactionError("transaction has no authenticated recoverable wiki tree")


def _recovery_backup_path(transaction_dir: Path, backup: Path) -> Path:
    if not transaction_dir.exists():
        return backup
    try:
        quarantines = sorted(
            path for path in transaction_dir.iterdir() if path.name.startswith(_QUARANTINE_PREFIX)
        )
    except OSError as exc:
        raise TransactionError("could not inspect quarantined transaction backup") from exc
    if len(quarantines) > 1 or (quarantines and (backup.exists() or backup.is_symlink())):
        raise TransactionError("transaction has ambiguous backup topology")
    return quarantines[0] if quarantines else backup


def _recover_without_identity(workspace: Workspace, transaction_dir: Path) -> None:
    backup = transaction_dir / _BACKUP_NAME
    live_exists = _directory_exists(workspace.wiki_dir, "live wiki")
    backup_exists = _directory_exists(backup, "transaction backup")
    if backup_exists:
        raise TransactionError("incomplete transaction backup identity is unavailable")
    if not live_exists:
        raise TransactionError("incomplete transaction has no live wiki or authenticated backup")
    _cleanup_transaction(workspace, transaction_dir)


def _classify_tree(
    path: Path,
    transaction_dir: Path,
    identity: _Identity,
) -> Literal["base", "new", "unknown"]:
    try:
        digest = _materialized_tree_digest(path, transaction_dir)
    except TransactionError:
        return "unknown"
    if digest == identity.base_wiki_digest:
        return "base"
    if digest == identity.prospective_digest:
        return "new"
    return "unknown"


def _new_tree_lints(path: Path, workspace: Workspace) -> bool:
    return not has_errors(lint_bundle(path, workspace.root))


def _restore_exact_backup(
    workspace: Workspace,
    transaction_dir: Path,
    backup: Path,
    identity: _Identity,
) -> None:
    if not _tree_matches_identity(backup, identity.base_wiki_digest, transaction_dir):
        raise TransactionError("transaction backup wiki identity does not match reviewed base")
    _sync_tree(backup)
    if _validate_configured_wiki(workspace, allow_missing=True):
        _remove_live_wiki(workspace)
    _rename_workspace_entry(workspace, backup, workspace.wiki_dir)
    _sync_tree(workspace.wiki_dir)
    _cleanup_transaction(workspace, transaction_dir)


def _restore_concurrent_backup(
    workspace: Workspace,
    transaction_dir: Path,
    backup: Path,
) -> None:
    _sync_tree(backup)
    if _validate_configured_wiki(workspace, allow_missing=True):
        _remove_live_wiki(workspace)
    _rename_workspace_entry(workspace, backup, workspace.wiki_dir)
    _sync_tree(workspace.wiki_dir)
    _cleanup_transaction(workspace, transaction_dir)


def _quarantine_backup_and_cleanup(
    workspace: Workspace,
    transaction_dir: Path,
    backup: Path,
    expected_digest: str,
) -> None:
    quarantine = transaction_dir / f"{_QUARANTINE_PREFIX}{uuid.uuid4().hex}"
    _rename_workspace_entry(workspace, backup, quarantine)
    _sync_tree(quarantine)
    if _materialized_tree_digest(quarantine, transaction_dir) != expected_digest:
        _restore_concurrent_backup(workspace, transaction_dir, quarantine)
        raise _ConcurrentLiveEditError("live wiki changed during swap")
    _cleanup_transaction(workspace, transaction_dir)


def _cleanup_transaction(workspace: Workspace, transaction_dir: Path) -> None:
    if workspace.wiki_dir.is_dir() and not workspace.wiki_dir.is_symlink():
        _sync_tree(workspace.wiki_dir)
    if transaction_dir.is_dir() and not transaction_dir.is_symlink():
        backup_candidates = [transaction_dir / _BACKUP_NAME]
        backup_candidates.extend(
            path for path in transaction_dir.iterdir() if path.name.startswith(_QUARANTINE_PREFIX)
        )
        for backup in backup_candidates:
            if backup.is_dir() and not backup.is_symlink():
                _sync_tree(backup)
    if transaction_dir.is_dir() and not transaction_dir.is_symlink():
        _sync_directory(transaction_dir)
        _retire_transaction_directory(workspace, transaction_dir)
    _sync_directory(transaction_dir.parent)


def _retire_transaction_directory(workspace: Workspace, transaction_dir: Path) -> None:
    """Take a finished transaction out of the journal in one rename, then delete it.

    Deleting a directory tree is not atomic. Removing an entry in place lets an interruption
    leave a half-deleted journal entry that recovery can no longer authenticate, so the entry
    first moves to scratch storage, where leftovers carry no meaning and are simply swept.
    """
    scratch_root = _ensure_scratch_root(workspace)
    tombstone = scratch_root / f"{_RETIRED_PREFIX}{transaction_dir.name}-{secrets.token_hex(8)}"
    try:
        os.rename(transaction_dir, tombstone)
    except OSError as exc:
        raise TransactionError(f"could not retire transaction: {transaction_dir.name}") from exc
    # The rename must be durable before any content disappears; otherwise a power loss could
    # resurrect the journal entry with part of its files already gone.
    _sync_directory(transaction_dir.parent)
    _sync_directory(scratch_root)
    _remove_scratch_entry(tombstone)


def _publish_staged_transaction(staging_dir: Path, transaction_dir: Path) -> None:
    """Move a completely staged review into the journal with one atomic rename."""
    if transaction_dir.exists() or transaction_dir.is_symlink():
        raise TransactionError(f"transaction ID is already in use: {transaction_dir.name}")
    _sync_directory(staging_dir)
    try:
        os.rename(staging_dir, transaction_dir)
    except OSError as exc:
        raise TransactionError("could not publish the staged transaction") from exc
    _sync_directory(transaction_dir.parent)
    _sync_directory(staging_dir.parent)


def _ensure_scratch_root(workspace: Workspace) -> Path:
    private_root = workspace.root / ".bundlewalker"
    scratch_root = workspace.root.joinpath(*_SCRATCH_PATH.parts)
    if scratch_root.is_symlink():
        raise TransactionError(f"transaction scratch path is a symlink: {scratch_root}")
    try:
        if not scratch_root.exists():
            scratch_root.mkdir(mode=0o700)
            _sync_directory(private_root)
        elif not scratch_root.is_dir():
            raise TransactionError("transaction scratch storage is not a regular directory")
    except OSError as exc:
        raise TransactionError("could not create transaction scratch storage") from exc
    return scratch_root


def _sweep_scratch(workspace: Workspace) -> None:
    """Delete what an interrupted staging or retirement left behind; never raises.

    Every writer creates and removes its scratch entries while it holds the workspace lock,
    so whatever the current lock holder finds here belongs to a process that no longer runs.
    """
    scratch_root = workspace.root.joinpath(*_SCRATCH_PATH.parts)
    if scratch_root.is_symlink() or not scratch_root.is_dir():
        return
    with suppress(OSError):
        for entry in list(scratch_root.iterdir()):
            _remove_scratch_entry(entry)


def _remove_scratch_entry(path: Path) -> None:
    """Delete one disposable entry on a best-effort basis; the next sweep retries."""
    with suppress(OSError):
        if path.is_symlink() or not path.is_dir():
            path.unlink(missing_ok=True)
        else:
            shutil.rmtree(path, ignore_errors=True)


def _stage_validation_workspace(
    workspace: Workspace,
    validation_workspace: Workspace,
    raw_source: RawSource | None,
) -> None:
    validation_workspace.root.mkdir(parents=True)
    _copy_tree_materialized(workspace.wiki_dir, validation_workspace.wiki_dir)
    if workspace.raw_dir.is_dir() and not workspace.raw_dir.is_symlink():
        _copy_tree_materialized(workspace.raw_dir, validation_workspace.raw_dir)
    else:
        validation_workspace.raw_dir.mkdir(parents=True)

    config_source = workspace.root / "bundlewalker.toml"
    config_destination = validation_workspace.root / "bundlewalker.toml"
    try:
        config_destination.write_bytes(config_source.read_bytes())
    except OSError as exc:
        raise TransactionError("could not stage workspace configuration") from exc

    if raw_source is None:
        return
    relative = _validated_raw_relative(workspace, raw_source.stored_relative_path)
    destination = validation_workspace.root.joinpath(*PurePosixPath(relative).parts)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if destination.is_symlink() or not destination.is_file():
            raise TransactionError(f"staged raw destination is occupied: {relative}")
        if _file_digest(destination) != raw_source.sha256:
            raise TransactionError(f"staged raw destination has a different digest: {relative}")
    else:
        destination.write_bytes(raw_source.content)


def _copy_tree_materialized(source: Path, destination: Path) -> None:
    """Copy a tree with every symbolic link replaced by what it points to.

    What another program keeps in the tree is not copied.
    """
    if source.is_symlink() or not source.is_dir():
        raise TransactionError(f"workspace tree is not a regular directory: {source}")
    resolved_source = source.resolve(strict=False)
    try:
        for _, entry in _tree_entries(source):
            if entry.is_symlink():
                target = Path(entry.path).resolve(strict=True)
                if not target.is_relative_to(resolved_source):
                    raise TransactionError(f"workspace symlink escapes its tree: {entry.path}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, destination, symlinks=False, ignore=names_of_other_programs)
    except (OSError, RuntimeError) as exc:
        raise TransactionError(f"could not stage workspace tree: {source}") from exc


# How often the files of other programs are copied before an apply gives up on a program
# that writes to them every time.
_CARRY_OVER_ATTEMPTS = 3


def _carry_over_other_programs_entries(workspace: Workspace, prospective: Path) -> None:
    """Give the new wiki what other programs keep in the live one, as it is right now.

    A file manager, an editor or a note-taking app keeps files of its own in a wiki. They
    are no part of a review: the new wiki is staged without them, and they may come, change
    and go while a review waits. The swap replaces the whole directory, though, and would
    take them away with the old wiki. So they are copied into the new one.

    A program may write while its files are copied. The copy is therefore repeated until
    those files are the same after it as before it, and given up after a few attempts.
    """
    live = workspace.wiki_dir
    try:
        for _ in range(_CARRY_OVER_ATTEMPTS):
            before = _other_programs_state(live)
            _replace_other_programs_entries(live, prospective)
            if _other_programs_state(live) == before:
                return
    except OSError as exc:
        raise TransactionError(
            "could not carry over what another program keeps in the wiki: "
            f"{_entry_and_reason(exc, live, prospective)}"
        ) from exc
    raise TransactionError(
        "what other programs keep in the wiki kept changing while it was carried over"
    )


def _entry_and_reason(error: OSError, *trees: Path) -> str:
    """Name what an error is about by its path below a wiki tree, followed by the reason."""
    reason = error.strerror or type(error).__name__
    filename: object = error.filename
    if not isinstance(filename, str | Path):
        return reason
    name = os.fspath(filename)
    for tree in trees:
        if name.startswith(f"{tree}{os.sep}"):
            name = name[len(f"{tree}{os.sep}") :]
            break
    return f"{name}: {reason}"


def _other_programs_entries(root: Path) -> list[tuple[str, Path]]:
    """Find what other programs keep in a wiki tree, by relative POSIX path.

    An entry of theirs is found wherever it lies in the tree. It is listed as one entry,
    whatever it holds.
    """
    found: list[tuple[str, Path]] = []
    pending = [("", root)]
    while pending:
        prefix, directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                relative = f"{prefix}{entry.name}"
                if belongs_to_another_program(entry.name):
                    found.append((relative, Path(entry.path)))
                elif entry.is_dir(follow_symlinks=False):
                    pending.append((f"{relative}/", Path(entry.path)))
    found.sort()
    return found


def _other_programs_state(root: Path) -> list[tuple[str, str, int, int]]:
    """Describe what other programs keep in a wiki tree, to tell whether it has changed.

    A file is described by its size and the time it was last written, a link by where it
    points. Reading none of the files keeps this cheap enough to do twice for every copy.
    """
    state: list[tuple[str, str, int, int]] = []
    pending = _other_programs_entries(root)
    while pending:
        relative, path = pending.pop()
        try:
            status = path.lstat()
            if stat.S_ISLNK(status.st_mode):
                state.append((relative, f"link to {os.readlink(path)}", 0, 0))
            elif stat.S_ISDIR(status.st_mode):
                state.append((relative, "directory", 0, 0))
                with os.scandir(path) as entries:
                    pending.extend(
                        (f"{relative}/{entry.name}", Path(entry.path)) for entry in entries
                    )
            elif stat.S_ISREG(status.st_mode):
                state.append((relative, "file", status.st_size, status.st_mtime_ns))
        except FileNotFoundError:
            # Gone since it was listed. It is missing from this description, and the one
            # it is compared with says whether that is a change.
            continue
    state.sort()
    return state


def _replace_other_programs_entries(live: Path, prospective: Path) -> None:
    """Put a copy of what other programs keep in the live wiki into the new one.

    Whatever an earlier or interrupted attempt left in the new wiki is removed first, so
    that the outcome depends on the live wiki alone.
    """
    changed: set[Path] = set()
    for _, left_over in _other_programs_entries(prospective):
        if left_over.is_dir() and not left_over.is_symlink():
            shutil.rmtree(left_over)
        else:
            left_over.unlink()
        changed.add(left_over.parent)
    for relative, source in _other_programs_entries(live):
        destination = prospective.joinpath(*relative.split("/"))
        if not destination.parent.is_dir():
            # The new wiki has no such directory, and so no place for what was kept in it.
            continue
        if _copy_other_programs_entry(source, destination):
            changed.add(destination.parent)
    for directory in changed:
        _sync_directory(directory)


def _copy_other_programs_entry(source: Path, destination: Path) -> bool:
    """Copy one entry as it is, never following a link; say whether there is a copy now.

    An entry that has gone since it was listed has no copy. Neither has a socket, a pipe or
    a device: the program that owns it makes a new one.
    """
    try:
        status = source.lstat()
        if stat.S_ISLNK(status.st_mode):
            os.symlink(os.readlink(source), destination)
        elif stat.S_ISDIR(status.st_mode):
            destination.mkdir()
            with os.scandir(source) as entries:
                names = sorted(entry.name for entry in entries)
            for name in names:
                _copy_other_programs_entry(source / name, destination / name)
            shutil.copystat(source, destination, follow_symlinks=False)
            # Whatever the directory allowed its owner, the copy can be replaced next time.
            destination.chmod(stat.S_IMODE(status.st_mode) | stat.S_IRWXU)
            _sync_directory(destination)
        elif stat.S_ISREG(status.st_mode):
            shutil.copy2(source, destination, follow_symlinks=False)
            _sync_file(destination)
        else:
            return False
    except FileNotFoundError:
        if destination.is_dir() and not destination.is_symlink():
            shutil.rmtree(destination)
        else:
            destination.unlink(missing_ok=True)
        return False
    return True


def _validate_source_pair(
    context: ChangeValidationContext,
    raw_source: RawSource | None,
) -> None:
    if context.source != raw_source:
        raise TransactionError("transaction raw source does not match validation context")
    if raw_source is None:
        return
    digest = hashlib.sha256(raw_source.content).hexdigest()
    if digest != raw_source.sha256:
        raise TransactionError("raw source content does not match its SHA-256 digest")


def _authenticated_raw_payload_stat(
    transaction_dir: Path,
    manifest: _Manifest,
) -> os.stat_result:
    if manifest.raw_path is None or manifest.raw_sha256 is None:
        raise TransactionError("transaction does not have an authenticated raw payload")
    _verify_pending_raw_payload(transaction_dir, manifest)
    payload = transaction_dir / _RAW_PAYLOAD_NAME
    try:
        metadata = os.stat(payload, follow_symlinks=False)
    except OSError as exc:
        raise TransactionError("transaction raw payload could not be authenticated") from exc
    if not stat.S_ISREG(metadata.st_mode):
        raise TransactionError("transaction raw payload is not a regular file")
    return metadata


def _require_authenticated_raw_payload_links(
    transaction_dir: Path,
    manifest: _Manifest,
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
        raise _RawDestinationCompatibilityError(
            "raw destination could not be authenticated"
        ) from exc
    if not stat.S_ISREG(metadata.st_mode):
        raise _RawDestinationCompatibilityError("raw destination is not a regular file")
    try:
        digest = _file_digest_at(parent_descriptor, name)
    except TransactionError as exc:
        raise _RawDestinationCompatibilityError(
            "raw destination could not be authenticated"
        ) from exc
    if digest != expected_digest:
        raise _RawDestinationCompatibilityError("raw destination has a different digest")
    return metadata


def _raw_persistence_live_error(
    transaction_dir: Path,
    manifest: _Manifest,
    *,
    mutation_may_exist: bool,
) -> TransactionError:
    if not mutation_may_exist:
        try:
            _require_authenticated_raw_payload_links(
                transaction_dir,
                manifest,
                expected_links=1,
            )
        except TransactionError:
            mutation_may_exist = True
    if mutation_may_exist:
        return _RawPersistenceAmbiguityError(
            "raw persistence may have created an unaccounted hard link"
        )
    return _RawDestinationCompatibilityError("raw destination could not be safely persisted")


def _persist_raw_source(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
    *,
    require_existing: bool = False,
) -> None:
    if manifest.raw_path is None:
        if manifest.raw_sha256 is not None:
            raise TransactionError("transaction raw identity is incomplete")
        payload = transaction_dir / _RAW_PAYLOAD_NAME
        if payload.exists() or payload.is_symlink():
            raise TransactionError("transaction raw payload has no manifest identity")
        return
    if manifest.raw_sha256 is None:
        raise TransactionError("transaction raw identity is incomplete")

    payload = transaction_dir / _RAW_PAYLOAD_NAME
    initial_payload = _authenticated_raw_payload_stat(transaction_dir, manifest)
    relative_value = _validated_raw_manifest_relative(workspace, Path(manifest.raw_path))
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
                    raise _RawDestinationCompatibilityError("persisted raw destination is missing")
                current_payload = _require_authenticated_raw_payload_links(
                    transaction_dir,
                    manifest,
                    expected_links=1,
                )
                if not _same_file_identity(initial_payload, current_payload):
                    raise _RawPersistenceAmbiguityError(
                        "transaction raw payload identity changed during persistence"
                    )
                try:
                    os.link(
                        payload,
                        relative.name,
                        dst_dir_fd=parent_descriptor,
                        follow_symlinks=False,
                    )
                except FileExistsError:
                    destination_stat = _compatible_raw_destination_stat_at(
                        parent_descriptor,
                        relative.name,
                        manifest.raw_sha256,
                    )
                    if destination_stat is None:
                        raise _RawDestinationCompatibilityError(
                            "raw destination disappeared during persistence"
                        ) from None
                except OSError as exc:
                    raise _RawDestinationCompatibilityError(
                        "raw destination could not be linked"
                    ) from exc
                else:
                    link_created = True
                    destination_stat = _compatible_raw_destination_stat_at(
                        parent_descriptor,
                        relative.name,
                        manifest.raw_sha256,
                    )
                    if destination_stat is None:
                        raise _RawPersistenceAmbiguityError(
                            "created raw destination is no longer reachable"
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
            current_payload = _require_authenticated_raw_payload_links(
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
                raise _RawDestinationCompatibilityError(
                    "raw destination is missing from its canonical path"
                )
            canonical_uses_payload = _same_file_identity(initial_payload, canonical_stat)
            if canonical_uses_payload != destination_uses_payload:
                raise _RawPersistenceAmbiguityError(
                    "canonical raw destination identity changed during persistence"
                )
            expected_links = 2 if canonical_uses_payload else 1
            current_payload = _require_authenticated_raw_payload_links(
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
        if isinstance(exc, _RawDestinationCompatibilityError):
            compatibility_error = exc
        else:
            compatibility_error = _RawDestinationCompatibilityError(
                "raw destination could not be safely persisted"
            )
        failure = _raw_persistence_live_error(
            transaction_dir,
            manifest,
            mutation_may_exist=link_created or destination_uses_payload,
        )
        raise failure from compatibility_error


def _raw_destination_exists(workspace: Workspace, manifest: _Manifest) -> bool:
    if manifest.raw_path is None:
        return False
    relative_value = _validated_raw_relative(workspace, Path(manifest.raw_path))
    relative = PurePosixPath(relative_value)
    with open_workspace_directory(
        workspace,
        relative.parts[:-1],
        label="raw destination parent",
    ) as parent_descriptor:
        try:
            os.stat(
                relative.name,
                dir_fd=parent_descriptor,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise TransactionError(
                f"could not inspect raw destination: {manifest.raw_path}"
            ) from exc
    return True


def _file_digest_at(directory_descriptor: int, name: str) -> str:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, dir_fd=directory_descriptor)
        with os.fdopen(descriptor, "rb") as source_file:
            return hashlib.sha256(source_file.read()).hexdigest()
    except OSError as exc:
        raise TransactionError(f"could not verify raw file descriptor: {name}") from exc


def _write_raw_payload(
    transaction_dir: Path,
    raw_source: RawSource | None,
) -> None:
    if raw_source is None:
        return
    payload = transaction_dir / _RAW_PAYLOAD_NAME
    try:
        with payload.open("xb") as raw_file:
            raw_file.write(raw_source.content)
            raw_file.flush()
            os.fsync(raw_file.fileno())
        _sync_directory(transaction_dir)
    except OSError as exc:
        raise TransactionError("could not stage transaction raw payload") from exc
    if _file_digest(payload) != raw_source.sha256:
        raise TransactionError("staged raw payload failed digest verification")


def _revalidate_operations(
    workspace: Workspace,
    drafts: tuple[_DraftRecord, ...],
) -> None:
    try:
        live_documents = OkfRepository(workspace.wiki_dir).scan()
    except OkfError as exc:
        raise TransactionError("could not revalidate live concepts") from exc
    folded_live = {concept_id.casefold(): concept_id for concept_id in live_documents}
    for draft in drafts:
        if draft.operation is ChangeOperation.REPLACE:
            existing = live_documents.get(draft.path)
            if existing is None or existing.digest != draft.base_digest:
                raise TransactionError(f"replacement has a stale base digest: {draft.path}")
        elif collision := folded_live.get(draft.path.casefold()):
            raise TransactionError(f"create target now exists: {collision}")


def _verify_live_base(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
) -> None:
    if manifest.base_wiki_digest is None:
        raise TransactionError("transaction manifest is missing its base wiki digest")
    current_digest = _materialized_tree_digest(workspace.wiki_dir, transaction_dir)
    if current_digest != manifest.base_wiki_digest:
        raise TransactionError("live wiki changed since preparation")


def _verify_prospective(
    path: Path,
    workspace: Workspace,
    expected_digest: str,
    *,
    lint: bool,
) -> None:
    if path.is_symlink() or not path.is_dir():
        raise TransactionError(f"prospective wiki is missing: {path}")
    actual = _tree_digest(path)
    if actual != expected_digest:
        raise TransactionError("prospective wiki no longer matches the reviewed tree")
    if lint and has_errors(lint_bundle(path, workspace.root)):
        raise TransactionError("prospective wiki failed deterministic lint")


def _validate_prepared_handle(
    prepared: PreparedTransaction,
    manifest: _Manifest,
    prospective: Path,
    backup: Path,
) -> None:
    if prepared.transaction_id != manifest.transaction_id:
        raise TransactionError("prepared transaction ID does not match its manifest")
    if prepared.transaction_dir.resolve(strict=False) != (
        prepared.workspace.root / ".bundlewalker" / "transactions" / manifest.transaction_id
    ).resolve(strict=False):
        raise TransactionError("prepared transaction directory is outside transaction storage")
    if prepared.prospective_wiki.resolve(strict=False) != prospective.resolve(strict=False):
        raise TransactionError("prepared prospective path does not match its manifest")
    if prepared.backup_wiki.resolve(strict=False) != backup.resolve(strict=False):
        raise TransactionError("prepared backup path does not match its manifest")
    if prepared.summary != manifest.summary:
        raise TransactionError("prepared summary does not match its manifest")
    if prepared.change_set.summary != prepared.summary:
        raise TransactionError("prepared change set summary does not match")
    expected_drafts = tuple(
        _DraftRecord(
            path=_canonical_concept_id(draft.path),
            operation=draft.operation,
            base_digest=draft.base_digest,
        )
        for draft in prepared.change_set.drafts
    )
    if manifest.drafts != expected_drafts:
        raise TransactionError("prepared change set does not match its manifest")
    if manifest.prospective_digest != prepared.prospective_digest:
        raise TransactionError("manifest does not match the reviewed prospective identity")
    if manifest.base_wiki_digest != prepared.base_wiki_digest:
        raise TransactionError("manifest does not match the reviewed base identity")
    if prepared.raw_source is None:
        if manifest.raw_path is not None or manifest.raw_sha256 is not None:
            raise TransactionError("prepared transaction unexpectedly contains a raw path")
    else:
        expected_raw_path = _validated_raw_relative(
            prepared.workspace,
            prepared.raw_source.stored_relative_path,
        )
        if (
            manifest.raw_path != expected_raw_path
            or manifest.raw_sha256 != prepared.raw_source.sha256
        ):
            raise TransactionError("prepared raw path does not match its source")
        if hashlib.sha256(prepared.raw_source.content).hexdigest() != prepared.raw_source.sha256:
            raise TransactionError("raw source content does not match its SHA-256 digest")
    _validate_manifest_review(prepared.transaction_dir, manifest)


def _ensure_transactions_root(workspace: Workspace) -> Path:
    root = workspace.root.resolve(strict=False)
    bundlewalker_root = workspace.root / ".bundlewalker"
    transactions_root = workspace.root.joinpath(*_TRANSACTIONS_PATH.parts)
    for existing in (bundlewalker_root, transactions_root):
        if existing.is_symlink():
            raise TransactionError(f"transaction path is a symlink: {existing}")
    try:
        if not bundlewalker_root.exists():
            bundlewalker_root.mkdir()
            _sync_directory(workspace.root)
        elif not bundlewalker_root.is_dir():
            raise TransactionError("transaction parent is not a regular directory")
        if not transactions_root.exists():
            transactions_root.mkdir()
            _sync_directory(bundlewalker_root)
        elif not transactions_root.is_dir():
            raise TransactionError("transaction storage is not a regular directory")
    except OSError as exc:
        raise TransactionError("could not create transaction storage") from exc
    if not transactions_root.resolve(strict=False).is_relative_to(root):
        raise TransactionError("transaction storage escapes workspace")
    return transactions_root


def _manifest_paths(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: _Manifest,
) -> tuple[Path, Path]:
    prospective = _resolve_workspace_relative(workspace, manifest.prospective_path)
    backup = _resolve_workspace_relative(workspace, manifest.backup_path)
    expected_dir = workspace.root / ".bundlewalker" / "transactions" / manifest.transaction_id
    if transaction_dir.resolve(strict=False) != expected_dir.resolve(strict=False):
        raise TransactionError("transaction directory does not match manifest ID")
    if prospective.resolve(strict=False) != (expected_dir / _PROSPECTIVE_NAME).resolve(
        strict=False
    ):
        raise TransactionError("prospective path is not a safe workspace-relative path")
    if backup.resolve(strict=False) != (expected_dir / _BACKUP_NAME).resolve(strict=False):
        raise TransactionError("backup path is not a safe workspace-relative path")
    if prospective.is_symlink() or backup.is_symlink():
        raise TransactionError("transaction wiki paths must not be symlinks")
    if manifest.raw_path is not None:
        _validated_raw_manifest_relative(workspace, Path(manifest.raw_path))
    return prospective, backup


def _load_manifest(workspace: Workspace, transaction_dir: Path) -> _Manifest:
    path = transaction_dir / _MANIFEST_NAME
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise _IncompleteManifestError from exc
    manifest = _parse_manifest_bytes(content)
    _manifest_paths(workspace, transaction_dir, manifest)
    return manifest


def _load_diagnostic_manifest(
    workspace: Workspace,
    transaction_name: str,
    transaction_descriptor: int,
) -> _Manifest:
    descriptor: int | None = None
    try:
        descriptor = os.open(
            _MANIFEST_NAME,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
            dir_fd=transaction_descriptor,
        )
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise _IncompleteManifestError
        if metadata.st_size > _MAX_DIAGNOSTIC_MANIFEST_BYTES:
            raise _IncompleteManifestError

        content = bytearray()
        remaining = _MAX_DIAGNOSTIC_MANIFEST_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, min(65_536, remaining))
            if not chunk:
                break
            content.extend(chunk)
            remaining -= len(chunk)
        if len(content) > _MAX_DIAGNOSTIC_MANIFEST_BYTES:
            raise _IncompleteManifestError
    except OSError as exc:
        raise _IncompleteManifestError from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
    try:
        manifest = _parse_manifest_bytes(bytes(content))
    except (RecursionError, ValueError) as exc:
        raise _IncompleteManifestError from exc
    if manifest.base_wiki_digest is None or manifest.prospective_digest is None:
        raise _IncompleteManifestError
    _validate_diagnostic_manifest_relationships(workspace, transaction_name, manifest)
    return manifest


def _validate_diagnostic_manifest_relationships(
    workspace: Workspace,
    transaction_name: str,
    manifest: _Manifest,
) -> None:
    if manifest.transaction_id != transaction_name:
        raise TransactionError("transaction directory does not match manifest ID")
    expected_dir = PurePosixPath(".bundlewalker", "transactions", transaction_name)
    if PurePosixPath(manifest.prospective_path) != expected_dir / _PROSPECTIVE_NAME:
        raise TransactionError("prospective path is not a safe workspace-relative path")
    if PurePosixPath(manifest.backup_path) != expected_dir / _BACKUP_NAME:
        raise TransactionError("backup path is not a safe workspace-relative path")
    if manifest.raw_path is not None:
        _validated_raw_manifest_relative(workspace, Path(manifest.raw_path))


def _load_diagnostic_identity(
    transaction_descriptor: int,
    manifest: _Manifest,
) -> _Identity:
    descriptor: int | None = None
    try:
        descriptor = os.open(
            _IDENTITY_NAME,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
            dir_fd=transaction_descriptor,
        )
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > _MAX_DIAGNOSTIC_IDENTITY_BYTES:
            raise _IncompleteManifestError
        content = bytearray()
        remaining = _MAX_DIAGNOSTIC_IDENTITY_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, min(4_096, remaining))
            if not chunk:
                break
            content.extend(chunk)
            remaining -= len(chunk)
        if len(content) > _MAX_DIAGNOSTIC_IDENTITY_BYTES:
            raise _IncompleteManifestError
    except OSError as exc:
        raise _IncompleteManifestError from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)

    try:
        parsed: object = json.loads(bytes(content).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise _IncompleteManifestError from exc
    if not isinstance(parsed, dict):
        raise _IncompleteManifestError
    untyped_values = cast(dict[object, object], parsed)
    if not all(isinstance(key, str) for key in untyped_values):
        raise _IncompleteManifestError
    values = cast(dict[str, object], untyped_values)
    required_keys = {"base_wiki_digest", "prospective_digest"}
    if manifest.schema_version == _SCHEMA_VERSION:
        required_keys.add("review_digest")
    if set(values) != required_keys:
        raise _IncompleteManifestError
    base = values.get("base_wiki_digest")
    prospective = values.get("prospective_digest")
    review = values.get("review_digest")
    if (
        not isinstance(base, str)
        or _SHA256.fullmatch(base) is None
        or not isinstance(prospective, str)
        or _SHA256.fullmatch(prospective) is None
        or (
            manifest.schema_version == _SCHEMA_VERSION
            and (not isinstance(review, str) or _SHA256.fullmatch(review) is None)
        )
    ):
        raise _IncompleteManifestError
    if base != manifest.base_wiki_digest or prospective != manifest.prospective_digest:
        raise TransactionError("manifest identities do not match transaction identity")
    validated_review = review if isinstance(review, str) else None
    return _Identity(
        base_wiki_digest=base,
        prospective_digest=prospective,
        review_digest=validated_review,
    )


def _parse_manifest_bytes(content: bytes) -> _Manifest:
    try:
        parsed: object = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _IncompleteManifestError from exc
    if not isinstance(parsed, dict):
        raise _IncompleteManifestError
    untyped_values = cast(dict[object, object], parsed)
    if not all(isinstance(key, str) for key in untyped_values):
        raise _IncompleteManifestError
    raw_values = cast(dict[str, object], untyped_values)

    try:
        schema_version = _required_int(raw_values, "schema_version")
        transaction_id = _required_string(raw_values, "transaction_id")
        phase_value = _required_string(raw_values, "phase")
        prospective_path = _required_string(raw_values, "prospective_path")
        backup_path = _required_string(raw_values, "backup_path")
        summary = _required_string(raw_values, "summary")
        raw_path = _optional_string(raw_values, "raw_path")
        raw_sha256 = _optional_string(raw_values, "raw_sha256")
        prospective_digest = _optional_string(raw_values, "prospective_digest")
        base_wiki_digest = _optional_string(raw_values, "base_wiki_digest")
        drafts_value = raw_values["drafts"]
    except (KeyError, TypeError, ValueError) as exc:
        raise _IncompleteManifestError from exc
    if schema_version not in {1, _SCHEMA_VERSION}:
        raise TransactionError(f"unsupported transaction schema version: {schema_version}")
    valid_phases = _SCHEMA_V1_PHASES if schema_version == 1 else _SCHEMA_V2_PHASES
    if phase_value not in valid_phases:
        raise TransactionError(f"invalid transaction phase: {phase_value}")
    if not isinstance(drafts_value, list):
        raise _IncompleteManifestError
    drafts: list[_DraftRecord] = []
    try:
        for untyped_value in cast(list[object], drafts_value):
            if not isinstance(untyped_value, dict):
                raise TypeError
            untyped_mapping = cast(dict[object, object], untyped_value)
            if not all(isinstance(key, str) for key in untyped_mapping):
                raise TypeError
            value = cast(dict[str, object], untyped_mapping)
            operation_value = _required_string(value, "operation")
            drafts.append(
                _DraftRecord(
                    path=_canonical_concept_id(_required_string(value, "path")),
                    operation=ChangeOperation(operation_value),
                    base_digest=_optional_string(value, "base_digest"),
                )
            )
    except (TypeError, ValueError) as exc:
        raise _IncompleteManifestError from exc

    if not transaction_id or PurePosixPath(transaction_id).name != transaction_id:
        raise TransactionError("transaction ID is not safe")
    if (raw_path is None) != (raw_sha256 is None):
        raise TransactionError("transaction raw identity is incomplete")
    if raw_sha256 is not None and _SHA256.fullmatch(raw_sha256) is None:
        raise TransactionError("transaction raw digest is invalid")
    if prospective_digest is not None and _SHA256.fullmatch(prospective_digest) is None:
        raise TransactionError("transaction prospective digest is invalid")
    if base_wiki_digest is not None and _SHA256.fullmatch(base_wiki_digest) is None:
        raise TransactionError("transaction base wiki digest is invalid")

    manifest = _Manifest(
        schema_version=schema_version,
        transaction_id=transaction_id,
        phase=cast(_Phase, phase_value),
        prospective_path=prospective_path,
        backup_path=backup_path,
        raw_path=raw_path,
        raw_sha256=raw_sha256,
        summary=summary,
        drafts=tuple(drafts),
        prospective_digest=prospective_digest,
        base_wiki_digest=base_wiki_digest,
    )
    return manifest


def _write_manifest(transaction_dir: Path, manifest: _Manifest) -> None:
    path = transaction_dir / _MANIFEST_NAME
    values: dict[str, object] = {
        "schema_version": manifest.schema_version,
        "transaction_id": manifest.transaction_id,
        "phase": manifest.phase,
        "prospective_path": manifest.prospective_path,
        "backup_path": manifest.backup_path,
        "raw_path": manifest.raw_path,
        "raw_sha256": manifest.raw_sha256,
        "summary": manifest.summary,
        "drafts": [
            {
                "path": draft.path,
                "operation": draft.operation.value,
                "base_digest": draft.base_digest,
            }
            for draft in manifest.drafts
        ],
        "prospective_digest": manifest.prospective_digest,
        "base_wiki_digest": manifest.base_wiki_digest,
    }
    content = (json.dumps(values, indent=2, sort_keys=True) + "\n").encode()
    temporary: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".manifest-",
            dir=transaction_dir,
        )
        temporary = Path(temporary_name)
        with os.fdopen(descriptor, "wb") as manifest_file:
            manifest_file.write(content)
            manifest_file.flush()
            os.fsync(manifest_file.fileno())
        os.replace(temporary, path)
        temporary = None
        _sync_directory(transaction_dir)
    except OSError as exc:
        raise TransactionError("could not persist transaction manifest") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_identity(transaction_dir: Path, identity: _Identity) -> None:
    path = transaction_dir / _IDENTITY_NAME
    values: dict[str, object] = {
        "base_wiki_digest": identity.base_wiki_digest,
        "prospective_digest": identity.prospective_digest,
    }
    if identity.review_digest is not None:
        values["review_digest"] = identity.review_digest
    content = (json.dumps(values, indent=2, sort_keys=True) + "\n").encode()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as identity_file:
            identity_file.write(content)
            identity_file.flush()
            os.fsync(identity_file.fileno())
        _sync_directory(transaction_dir)
    except OSError as exc:
        raise TransactionError("could not persist transaction identity") from exc


def _load_identity(transaction_dir: Path) -> _Identity:
    path = transaction_dir / _IDENTITY_NAME
    try:
        parsed: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _IncompleteManifestError from exc
    if not isinstance(parsed, dict):
        raise _IncompleteManifestError
    values = cast(dict[object, object], parsed)
    base = values.get("base_wiki_digest")
    prospective = values.get("prospective_digest")
    review_digest = values.get("review_digest")
    if (
        not isinstance(base, str)
        or _SHA256.fullmatch(base) is None
        or not isinstance(prospective, str)
        or _SHA256.fullmatch(prospective) is None
        or (
            "review_digest" in values
            and (not isinstance(review_digest, str) or _SHA256.fullmatch(review_digest) is None)
        )
    ):
        raise _IncompleteManifestError
    validated_review_digest = review_digest if isinstance(review_digest, str) else None
    return _Identity(
        base_wiki_digest=base,
        prospective_digest=prospective,
        review_digest=validated_review_digest,
    )


def _validate_manifest_review(
    transaction_dir: Path,
    manifest: _Manifest,
) -> _ReviewRecord | None:
    if manifest.schema_version == 1:
        return None
    identity = _load_identity(transaction_dir)
    if identity.review_digest is None:
        raise TransactionError("schema-v2 transaction identity is missing its review digest")
    review = _load_review(transaction_dir, identity.review_digest)
    if review.transaction_id != manifest.transaction_id:
        raise TransactionError("transaction review ID does not match its manifest")
    if review.summary != manifest.summary:
        raise TransactionError("transaction review summary does not match its manifest")
    if review.changed_paths != tuple(draft.path for draft in manifest.drafts):
        raise TransactionError("transaction review paths do not match its manifest")
    return review


def _review_values(record: _ReviewRecord) -> dict[str, object]:
    return {
        "changed_paths": list(record.changed_paths),
        "created_at": record.created_at.isoformat(),
        "diff": record.diff,
        "kind": record.kind.value,
        "schema_version": record.schema_version,
        "summary": record.summary,
        "transaction_id": record.transaction_id,
    }


def _review_digest(transaction_dir: Path) -> str:
    return _file_digest(transaction_dir / _REVIEW_NAME)


def _write_review(transaction_dir: Path, record: _ReviewRecord) -> None:
    path = transaction_dir / _REVIEW_NAME
    content = (json.dumps(_review_values(record), indent=2, sort_keys=True) + "\n").encode()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as review_file:
            review_file.write(content)
            review_file.flush()
            os.fsync(review_file.fileno())
        _sync_directory(transaction_dir)
    except OSError as exc:
        raise TransactionError("could not persist transaction review") from exc


def _load_review(transaction_dir: Path, expected_digest: str) -> _ReviewRecord:
    if _SHA256.fullmatch(expected_digest) is None:
        raise TransactionError("transaction review digest is invalid")
    path = transaction_dir / _REVIEW_NAME
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise TransactionError("transaction review is unavailable") from exc
    if hashlib.sha256(content).hexdigest() != expected_digest:
        raise TransactionError("transaction review identity digest does not match")
    try:
        parsed: object = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TransactionError("transaction review is unavailable") from exc
    if not isinstance(parsed, dict):
        raise TransactionError("transaction review is malformed")
    untyped_values = cast(dict[object, object], parsed)
    if not all(isinstance(key, str) for key in untyped_values):
        raise TransactionError("transaction review is malformed")
    values = cast(dict[str, object], untyped_values)
    expected_keys = {
        "changed_paths",
        "created_at",
        "diff",
        "kind",
        "schema_version",
        "summary",
        "transaction_id",
    }
    if set(values) != expected_keys:
        raise TransactionError("transaction review has unexpected fields")
    try:
        schema_version = _required_int(values, "schema_version")
        transaction_id = _required_string(values, "transaction_id")
        kind = ReviewKind(_required_string(values, "kind"))
        summary = _required_string(values, "summary")
        diff = _required_string(values, "diff")
        created_at = datetime.fromisoformat(_required_string(values, "created_at"))
        changed_paths_value = values["changed_paths"]
    except (TypeError, ValueError) as exc:
        raise TransactionError("transaction review is malformed") from exc
    if schema_version != _REVIEW_SCHEMA_VERSION:
        raise TransactionError(f"unsupported review schema version: {schema_version}")
    try:
        parsed_uuid = uuid.UUID(transaction_id)
    except ValueError as exc:
        raise TransactionError("transaction review ID is not UUID-safe") from exc
    if parsed_uuid.hex != transaction_id:
        raise TransactionError("transaction review ID is not UUID-safe")
    if not 1 <= len(summary) <= MAX_CHANGESET_SUMMARY_CHARACTERS:
        raise TransactionError("transaction review summary is outside supported bounds")
    if not isinstance(changed_paths_value, list):
        raise TransactionError("transaction review changed paths are malformed")
    changed_paths_values = cast(list[object], changed_paths_value)
    if not 1 <= len(changed_paths_values) <= MAX_CHANGESET_DRAFTS:
        raise TransactionError("transaction review changed paths are outside supported bounds")
    try:
        changed_paths = tuple(_canonical_review_concept_id(value) for value in changed_paths_values)
    except (TypeError, TransactionError) as exc:
        raise TransactionError("transaction review changed paths are malformed") from exc
    if len(changed_paths) != len(set(changed_paths)):
        raise TransactionError("transaction review changed paths are not unique")
    return _ReviewRecord(
        schema_version=schema_version,
        transaction_id=transaction_id,
        kind=kind,
        summary=summary,
        diff=diff,
        changed_paths=changed_paths,
        created_at=created_at,
    )


def _canonical_review_concept_id(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("review changed path")
    canonical = _canonical_concept_id(value)
    if canonical != value:
        raise TransactionError("review changed path is not canonical")
    return canonical


def _required_string(values: dict[str, object], key: str) -> str:
    value = values[key]
    if not isinstance(value, str):
        raise TypeError(key)
    return value


def _optional_string(values: dict[str, object], key: str) -> str | None:
    value = values.get(key)
    if value is not None and not isinstance(value, str):
        raise TypeError(key)
    return value


def _required_int(values: dict[str, object], key: str) -> int:
    value = values[key]
    if type(value) is not int:
        raise TypeError(key)
    return value


def _canonical_concept_id(value: str) -> str:
    without_suffix = value[:-3] if value.endswith(".md") else value
    relative = PurePosixPath(without_suffix)
    if (
        not without_suffix
        or relative.is_absolute()
        or any(part in {".", ".."} for part in without_suffix.split("/"))
    ):
        raise TransactionError(f"unsafe draft path in transaction manifest: {value}")
    return relative.as_posix()


def _validated_raw_relative(workspace: Workspace, value: Path) -> str:
    relative = _validated_raw_manifest_relative(workspace, value)
    _configured_raw_root(workspace)
    return relative


def _validated_raw_manifest_relative(workspace: Workspace, value: Path) -> str:
    relative = PurePosixPath(value.as_posix())
    configured_raw = PurePosixPath(workspace.config.raw_dir)
    if (
        configured_raw.is_absolute()
        or configured_raw == PurePosixPath(".")
        or ".." in configured_raw.parts
        or configured_raw.as_posix() != workspace.config.raw_dir
        or relative.is_absolute()
        or relative.as_posix() != value.as_posix()
        or ".." in relative.parts
        or not relative.is_relative_to(configured_raw)
        or relative == configured_raw
    ):
        raise TransactionError("raw path is not a safe workspace-relative path")
    return relative.as_posix()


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


def _configured_wiki_parts(workspace: Workspace) -> tuple[str, ...]:
    relative = PurePosixPath(workspace.config.wiki_dir)
    if (
        relative.is_absolute()
        or relative == PurePosixPath(".")
        or ".." in relative.parts
        or relative.as_posix() != workspace.config.wiki_dir
    ):
        raise TransactionError("configured wiki path is not workspace-relative")
    return relative.parts


def _validate_configured_wiki(
    workspace: Workspace,
    *,
    allow_missing: bool = False,
) -> bool:
    parts = _configured_wiki_parts(workspace)
    with open_workspace_directory(
        workspace,
        parts[:-1],
        label="configured wiki path",
    ) as parent_descriptor:
        try:
            metadata = os.stat(
                parts[-1],
                dir_fd=parent_descriptor,
                follow_symlinks=False,
            )
        except FileNotFoundError:
            if allow_missing:
                return False
            raise TransactionError("configured wiki path does not exist") from None
        if not stat.S_ISDIR(metadata.st_mode):
            raise TransactionError("configured wiki path is a symlink or non-directory")
    try:
        resolved_root = workspace.root.resolve(strict=True)
        resolved_wiki = workspace.wiki_dir.resolve(strict=True)
    except OSError as exc:
        raise TransactionError("could not resolve configured wiki path") from exc
    if not resolved_wiki.is_relative_to(resolved_root):
        raise TransactionError("configured wiki path escapes workspace")
    return True


def _workspace_entry_parts(workspace: Workspace, path: Path) -> tuple[str, ...]:
    try:
        relative = path.relative_to(workspace.root)
    except ValueError as exc:
        raise TransactionError(f"workspace entry is outside workspace: {path}") from exc
    if not relative.parts or ".." in relative.parts:
        raise TransactionError(f"workspace entry is not safe: {path}")
    return relative.parts


def _rename_workspace_entry(workspace: Workspace, source: Path, target: Path) -> None:
    _rename_workspace_entries(workspace, ((source, target),))


def _rename_workspace_entries(
    workspace: Workspace,
    renames: Sequence[tuple[Path, Path]],
) -> None:
    """Rename entries one right after the other, then make every rename durable.

    Between two renames the workspace is in neither the old state nor the new one. Every
    directory is therefore opened before the first rename, and nothing is flushed to disk
    until the last one is done.
    """
    names = [
        (_workspace_entry_parts(workspace, source), _workspace_entry_parts(workspace, target))
        for source, target in renames
    ]
    moving = renames[0][0]
    try:
        with ExitStack() as opened:
            parents = [
                (
                    opened.enter_context(
                        open_workspace_directory(
                            workspace,
                            source_parts[:-1],
                            label="rename source parent",
                        )
                    ),
                    opened.enter_context(
                        open_workspace_directory(
                            workspace,
                            target_parts[:-1],
                            label="rename target parent",
                        )
                    ),
                )
                for source_parts, target_parts in names
            ]
            for rename, (source_parts, target_parts), (source_parent, target_parent) in zip(
                renames, names, parents, strict=True
            ):
                moving = rename[0]
                os.rename(
                    source_parts[-1],
                    target_parts[-1],
                    src_dir_fd=source_parent,
                    dst_dir_fd=target_parent,
                )
            for source_parent, target_parent in parents:
                os.fsync(source_parent)
                os.fsync(target_parent)
    except OSError as exc:
        raise TransactionError(f"could not rename workspace entry: {moving}") from exc
    for source, target in renames:
        _sync_directory(source.parent)
        if target.parent != source.parent:
            _sync_directory(target.parent)


def _remove_live_wiki(workspace: Workspace) -> None:
    if not _validate_configured_wiki(workspace, allow_missing=True):
        return
    parts = _configured_wiki_parts(workspace)
    try:
        with open_workspace_directory(
            workspace,
            parts[:-1],
            label="configured wiki parent",
        ) as parent_descriptor:
            shutil.rmtree(parts[-1], dir_fd=parent_descriptor)
            os.fsync(parent_descriptor)
    except OSError as exc:
        raise TransactionError("could not remove live wiki safely") from exc
    _sync_directory(workspace.wiki_dir.parent)


def _workspace_relative(workspace: Workspace, path: Path) -> str:
    try:
        return path.relative_to(workspace.root).as_posix()
    except ValueError as exc:
        raise TransactionError("transaction path is outside workspace") from exc


def _resolve_workspace_relative(workspace: Workspace, value: str) -> Path:
    relative = PurePosixPath(value)
    if (
        not value
        or relative.is_absolute()
        or relative.as_posix() != value
        or ".." in relative.parts
    ):
        raise TransactionError(f"path is not a safe workspace-relative path: {value}")
    resolved_root = workspace.root.resolve(strict=False)
    candidate = workspace.root.joinpath(*relative.parts)
    if not candidate.resolve(strict=False).is_relative_to(resolved_root):
        raise TransactionError(f"path is not a safe workspace-relative path: {value}")
    return candidate


def _tree_digest(root: Path) -> str:
    """Return the identity of a wiki tree: every relative path in it and every file's bytes."""
    if root.is_symlink() or not root.is_dir():
        raise TransactionError(f"wiki tree is not a regular directory: {root}")
    digest = hashlib.sha256()
    try:
        for relative, entry in _tree_entries(root):
            name = relative.encode("utf-8", "surrogateescape")
            if entry.is_symlink():
                raise _TreeContainsSymlinkError(f"wiki tree contains a symlink: {entry.path}")
            if entry.is_dir(follow_symlinks=False):
                digest.update(b"D")
                digest.update(len(name).to_bytes(8, "big"))
                digest.update(name)
            elif entry.is_file(follow_symlinks=False):
                content = Path(entry.path).read_bytes()
                digest.update(b"F")
                digest.update(len(name).to_bytes(8, "big"))
                digest.update(name)
                digest.update(len(content).to_bytes(8, "big"))
                digest.update(content)
            else:
                raise TransactionError(f"wiki tree contains a special file: {entry.path}")
    except OSError as exc:
        raise TransactionError(f"could not hash wiki tree: {root}") from exc
    return digest.hexdigest()


def _tree_entries(root: Path) -> list[tuple[str, os.DirEntry[str]]]:
    """List what a wiki tree consists of, by relative POSIX path and ordered by that path.

    What another program keeps in the tree is no part of it and is left out, with all that
    is below it. Such files neither make a tree a different one nor are they BundleWalker's
    to flush to disk or to follow.

    A glob passes over a directory that it cannot read. This fails instead, so that what
    such a directory holds is never left out of a digest without anyone noticing.
    """
    found: list[tuple[str, os.DirEntry[str]]] = []
    pending = [("", os.fspath(root))]
    while pending:
        prefix, directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                if belongs_to_another_program(entry.name):
                    continue
                relative = f"{prefix}{entry.name}"
                found.append((relative, entry))
                if entry.is_dir(follow_symlinks=False):
                    pending.append((f"{relative}/", entry.path))
    found.sort(key=lambda item: item[0])
    return found


def _materialized_tree_digest(source: Path, transaction_dir: Path) -> str:
    """Return the identity of a tree as if every symbolic link in it were what it points to.

    A tree without links is its own materialized form and is hashed where it is. Only a tree
    that holds a link is copied first, with the links followed.
    """
    try:
        return _tree_digest(source)
    except _TreeContainsSymlinkError:
        pass
    scratch_parent = transaction_dir if transaction_dir.is_dir() else transaction_dir.parent
    try:
        scratch = Path(
            tempfile.mkdtemp(
                prefix=".tree-check-",
                dir=scratch_parent,
            )
        )
    except OSError as exc:
        raise TransactionError("could not create tree identity staging") from exc
    try:
        materialized = scratch / "tree"
        _copy_tree_materialized(source, materialized)
        return _tree_digest(materialized)
    finally:
        _remove_tree_if_safe(scratch)


def _tree_matches_identity(
    path: Path,
    expected: str,
    transaction_dir: Path,
) -> bool:
    if path.is_symlink() or not path.is_dir():
        return False
    try:
        return _materialized_tree_digest(path, transaction_dir) == expected
    except TransactionError:
        return False


def _sync_tree(root: Path) -> None:
    if root.is_symlink() or not root.is_dir():
        raise TransactionError(f"cannot sync non-directory tree: {root}")
    resolved_root = root.resolve(strict=False)
    directories = [root]
    try:
        for _, entry in _tree_entries(root):
            path = Path(entry.path)
            if entry.is_symlink():
                target = path.resolve(strict=True)
                if not target.is_relative_to(resolved_root):
                    raise TransactionError(f"tree symlink escapes during sync: {path}")
                continue
            if entry.is_dir(follow_symlinks=False):
                directories.append(path)
                continue
            if not entry.is_file(follow_symlinks=False):
                raise TransactionError(f"tree contains a special file during sync: {path}")
            _sync_file(path)
        for directory in sorted(
            directories,
            key=lambda path: len(path.relative_to(root).parts),
            reverse=True,
        ):
            _sync_directory(directory)
    except OSError as exc:
        raise TransactionError(f"could not recursively sync tree: {root}") from exc


def _sync_file(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _file_digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise TransactionError(f"could not verify file digest: {path}") from exc


def _directory_exists(path: Path, label: str) -> bool:
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise TransactionError(f"{label} is not a regular directory")
    return path.is_dir()


def _remove_tree(path: Path) -> None:
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise TransactionError(f"refusing to remove non-directory transaction path: {path}")
    if not path.exists():
        return
    try:
        shutil.rmtree(path)
    except OSError as exc:
        raise TransactionError(f"could not remove transaction path: {path}") from exc


def _remove_tree_if_safe(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)


def _sync_directory(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise TransactionError(f"could not sync directory: {path}") from exc


def _recover_after_commit_error(
    workspace: Workspace,
    transaction_dir: Path,
    identity: _Identity,
    cause: OSError | TransactionError,
) -> None:
    try:
        _recover_transaction(
            workspace,
            transaction_dir,
            expected_identity=identity,
        )
    except TransactionError as recovery_error:
        raise TransactionError(
            f"transaction commit failed ({cause}) and recovery was unsuccessful: {recovery_error}"
        ) from cause
    raise TransactionError(
        f"transaction commit failed and filesystem state was recovered: {cause}"
    ) from cause
