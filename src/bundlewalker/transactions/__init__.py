# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import uuid
from collections.abc import Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import NoReturn, cast

from bundlewalker.changes import ChangeValidationContext, build_prospective_wiki
from bundlewalker.coordination import LOCK_NAME, workspace_lock
from bundlewalker.domain import ChangeOperation, ChangeSet, ReviewKind, ReviewStatus, Severity
from bundlewalker.errors import (
    OkfError,
    ReviewLintError,
    ReviewMismatchError,
    ReviewNotFoundError,
    ReviewPendingError,
    ReviewStaleError,
    TransactionError,
)
from bundlewalker.okf.derived import tree_diff
from bundlewalker.okf.lint import lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.paths import is_os_metadata_name
from bundlewalker.transactions import disk, journal, live_wiki, other_programs, raw_files, storage
from bundlewalker.transactions.journal import (
    DraftRecord,
    Identity,
    IncompleteManifestError,
    Manifest,
    ReviewRecord,
)
from bundlewalker.transactions.plan import (
    Phase,
    RawDestination,
    Refusal,
    Step,
    Tree,
    Trees,
    plan_legacy_recovery,
    plan_recovery,
    plan_swap,
)
from bundlewalker.transactions.raw_files import RawDestinationCompatibilityError
from bundlewalker.workspace import RawSource, Workspace

# Quarantine storage keeps what an explicit repair set aside. BundleWalker never deletes it.
_QUARANTINE_PATH = PurePosixPath(".bundlewalker/quarantine")
_VALIDATION_WORKSPACE_NAME = "validation-workspace"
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
    """Where a review that was just prepared is stored, and what it proposes.

    To apply or discard it takes its workspace and its ID, nothing that only this object has.
    """

    transaction_id: str
    workspace: Workspace
    transaction_dir: Path
    prospective_wiki: Path
    backup_wiki: Path
    summary: str
    diff: str


@dataclass(frozen=True, slots=True)
class QuiescentWorkspace:
    """Proof that recovery and review checks passed while the workspace lock is held."""

    workspace: Workspace


class TransactionDiagnosticStatus(StrEnum):
    CLEAN = "clean"
    PENDING = "pending"
    INTERRUPTED = "interrupted"
    MALFORMED = "malformed"
    BUSY = "busy"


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


class _ConcurrentLiveEditError(Exception):
    pass


class _ReviewReopenedError(TransactionError):
    """The raw source of an accepted review could not be stored, so the review is pending again."""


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
        transactions_root = storage.ensure_transactions_root(workspace)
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
    live_wiki.validate_configured_wiki(workspace)
    transaction_id = uuid.uuid4().hex
    transaction_dir = transactions_root / transaction_id
    prospective_wiki = transaction_dir / journal.PROSPECTIVE_NAME
    backup_wiki = transaction_dir / journal.BACKUP_NAME
    if transaction_dir.exists() or transaction_dir.is_symlink():
        raise TransactionError(f"transaction ID is already in use: {transaction_id}")

    # Staging takes many steps and is not atomic, so it happens in scratch storage. The
    # journal only ever gains a complete, authenticated entry, in one rename; an interrupted
    # preparation leaves nothing behind that recovery would have to interpret.
    scratch_root = storage.ensure_scratch_root(workspace)
    staging_dir = scratch_root / f"{storage.STAGING_PREFIX}{transaction_id}"
    staged_prospective = staging_dir / journal.PROSPECTIVE_NAME
    validation_root = staging_dir / _VALIDATION_WORKSPACE_NAME
    owns_staging_dir = False

    try:
        staging_dir.mkdir()
        owns_staging_dir = True
        disk.sync_directory(scratch_root)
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
        prospective_digest = disk.tree_digest(staged_prospective)
        base_wiki_digest = disk.tree_digest(validation_workspace.wiki_dir)
        review = ReviewRecord(
            schema_version=journal.REVIEW_SCHEMA_VERSION,
            transaction_id=transaction_id,
            kind=kind,
            summary=change_set.summary,
            diff=diff,
            changed_paths=tuple(
                journal.canonical_concept_id(draft.path) for draft in change_set.drafts
            ),
            created_at=occurred_at,
        )
        manifest = Manifest(
            schema_version=journal.SCHEMA_VERSION,
            transaction_id=transaction_id,
            phase="prepared",
            prospective_path=live_wiki.workspace_relative(workspace, prospective_wiki),
            backup_path=live_wiki.workspace_relative(workspace, backup_wiki),
            raw_path=(
                raw_files.validated_raw_relative(workspace, raw_source.stored_relative_path)
                if raw_source is not None
                else None
            ),
            raw_sha256=raw_source.sha256 if raw_source is not None else None,
            summary=change_set.summary,
            drafts=tuple(
                DraftRecord(
                    path=journal.canonical_concept_id(draft.path),
                    operation=draft.operation,
                    base_digest=draft.base_digest,
                )
                for draft in change_set.drafts
            ),
            prospective_digest=prospective_digest,
            base_wiki_digest=base_wiki_digest,
        )
        raw_files.write_raw_payload(staging_dir, raw_source)
        disk.remove_tree(validation_root)
        journal.write_review(staging_dir, review)
        identity = Identity(
            base_wiki_digest=base_wiki_digest,
            prospective_digest=prospective_digest,
            review_digest=journal.digest_of_review(staging_dir),
        )
        journal.write_identity(staging_dir, identity)
        journal.write_manifest(staging_dir, manifest)
        storage.publish_staged_transaction(staging_dir, transaction_dir)
        owns_staging_dir = False
    except OSError as exc:
        if owns_staging_dir:
            storage.remove_scratch_entry(staging_dir)
        raise TransactionError("could not prepare transaction staging") from exc
    except BaseException:
        if owns_staging_dir:
            storage.remove_scratch_entry(staging_dir)
        raise

    return PreparedTransaction(
        transaction_id=transaction_id,
        workspace=workspace,
        transaction_dir=transaction_dir,
        prospective_wiki=prospective_wiki,
        backup_wiki=backup_wiki,
        summary=change_set.summary,
        diff=diff,
    )


def apply_pending_review(workspace: Workspace, review_id: str) -> None:
    """Apply the current durable review selected by its opaque identity."""
    with workspace_lock(workspace):
        transaction_dir, manifest = _require_pending_manifest_locked(workspace, review_id)
        review = _load_transaction_review(workspace, transaction_dir, manifest)
        if review.status is ReviewStatus.STALE:
            raise ReviewStaleError(f"pending review is stale: {review_id}")
        _accept_and_commit_locked(workspace, transaction_dir, manifest)


def _accept_and_commit_locked(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: Manifest,
) -> None:
    """Make the last checks on a pending review, accept it, and carry the commit out.

    The caller has just found the review pending: under the lock it still holds, the staged
    proposal, the live wiki and the live concepts all matched what was reviewed. They are not
    read a second time before the review is accepted. The commit reads the proposal again
    before the swap and the replaced wiki after it.
    """
    prospective, _ = journal.manifest_paths(workspace, transaction_dir, manifest)
    live_wiki.validate_configured_wiki(workspace)
    _require_lint(workspace, transaction_dir, manifest, prospective)
    try:
        raw_files.require_compatible_raw_destination(workspace, manifest)
    except RawDestinationCompatibilityError as exc:
        raise ReviewStaleError(f"pending review is stale because {exc}") from exc
    # The commit carries over what other programs keep in the wiki right before the swap.
    # Doing it here as well shows whether it can be done while the review can still wait.
    other_programs.carry_over(workspace, prospective)
    manifest = replace(manifest, phase="accepted")
    journal.write_manifest(transaction_dir, manifest)
    try:
        _resume_accepted_commit_locked(workspace, transaction_dir, manifest)
    except _ReviewReopenedError as exc:
        if raw_files.raw_destination(workspace, manifest) is RawDestination.TAKEN:
            raise ReviewStaleError(f"pending review is stale because {exc}") from exc
        raise TransactionError(
            f"the raw source could not be stored, and the review is still pending: {exc}"
        ) from exc


def _resume_accepted_commit_locked(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: Manifest,
) -> None:
    if manifest.phase not in {"accepted", "raw-persisted", "swapping"}:
        raise TransactionError(f"transaction decision cannot resume from phase: {manifest.phase}")
    identity = journal.load_authenticated_identity(transaction_dir, manifest)
    prospective, backup = journal.manifest_paths(workspace, transaction_dir, manifest)

    if manifest.phase == "accepted":
        try:
            raw_files.persist_raw_source(workspace, transaction_dir, manifest)
        except RawDestinationCompatibilityError as exc:
            _reopen_review(transaction_dir, manifest)
            raise _ReviewReopenedError(str(exc)) from exc
        manifest = replace(manifest, phase="raw-persisted")
        journal.write_manifest(transaction_dir, manifest)
    else:
        raw_files.persist_raw_source(
            workspace,
            transaction_dir,
            manifest,
            require_existing=True,
        )
    _verify_prospective(prospective, identity.prospective_digest)
    disk.sync_tree(prospective)
    # The last look at the live wiki comes before the swap and not in the middle of it:
    # whatever runs between the two renames runs while the workspace has no wiki directory.
    disk.sync_tree(workspace.wiki_dir)
    if (
        disk.materialized_tree_digest(workspace.wiki_dir, transaction_dir)
        != identity.base_wiki_digest
    ):
        storage.cleanup_transaction(workspace, transaction_dir)
        raise TransactionError("live wiki changed during swap")

    if manifest.phase != "swapping":
        manifest = replace(manifest, phase="swapping")
        journal.write_manifest(transaction_dir, manifest)
    try:
        # The swap replaces the whole directory. Last of all before it, the new wiki gets
        # what other programs keep in the live one, as it is at this moment.
        other_programs.carry_over(workspace, prospective)
        live_wiki.rename_workspace_entries(
            workspace,
            ((workspace.wiki_dir, backup), (prospective, workspace.wiki_dir)),
        )
        disk.sync_tree(workspace.wiki_dir)
        manifest = replace(manifest, phase="new-live")
        journal.write_manifest(transaction_dir, manifest)
        _verify_prospective(workspace.wiki_dir, identity.prospective_digest)
        disk.sync_tree(backup)
        final_base = disk.materialized_tree_digest(backup, transaction_dir)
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
        _settle_failed_swap(workspace, transaction_dir, manifest.phase, identity, exc)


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
    manifest: Manifest,
) -> None:
    if manifest.phase != "prepared":
        raise TransactionError(f"only a pending review can be discarded: {manifest.phase}")
    storage.cleanup_transaction(workspace, transaction_dir)


def recover_transactions(workspace: Workspace) -> None:
    """Recover every interrupted transaction in stable order; safe to call repeatedly."""
    transactions_root = workspace.root.joinpath(*storage.TRANSACTIONS_PATH.parts)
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
    transactions_root = workspace.root.joinpath(*storage.TRANSACTIONS_PATH.parts)
    if not transactions_root.exists() and not transactions_root.is_symlink():
        return TransactionRepair(quarantined=(), restored_wiki_from=None)
    with workspace_lock(workspace):
        storage.validate_transactions_root(workspace, transactions_root)
        storage.sweep_scratch(workspace)
        unrecoverable = _unrecoverable_entries(workspace, transactions_root)
        if not unrecoverable:
            return TransactionRepair(quarantined=(), restored_wiki_from=None)
        restored_wiki_from: str | None = None
        if not live_wiki.validate_configured_wiki(workspace, allow_missing=True):
            displaced = _displaced_wiki(unrecoverable)
            live_wiki.rename_workspace_entry(workspace, displaced, workspace.wiki_dir)
            disk.sync_tree(workspace.wiki_dir)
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
        if storage.is_os_metadata_file(entry):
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
            if name != journal.BACKUP_NAME and not name.startswith(storage.RETIRED_BACKUP_PREFIX):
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
            disk.sync_directory(private_root)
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
    disk.sync_directory(entry.parent)
    disk.sync_directory(quarantine_root)
    return QuarantinedTransactionEntry(
        name=entry.name,
        quarantine_path=destination,
        reason=reason,
    )


def get_pending_review(workspace: Workspace) -> TransactionReview | None:
    """Return the workspace's durable pending review, including live staleness."""
    transactions_root = workspace.root.joinpath(*storage.TRANSACTIONS_PATH.parts)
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
    transactions_root = workspace.root.joinpath(*storage.TRANSACTIONS_PATH.parts)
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
) -> tuple[Path, Manifest]:
    if not isinstance(review_id, str) or journal.REVIEW_ID.fullmatch(review_id) is None:
        raise ReviewMismatchError("review ID does not match the pending review")
    transactions_root = workspace.root.joinpath(*storage.TRANSACTIONS_PATH.parts)
    if not transactions_root.exists():
        raise ReviewNotFoundError("workspace has no pending review")
    _recover_transactions_locked(workspace, transactions_root)

    found: tuple[Path, Manifest] | None = None
    for transaction_dir in storage.transaction_directories(transactions_root):
        try:
            manifest = journal.load_manifest(workspace, transaction_dir)
        except IncompleteManifestError as exc:
            raise TransactionError("pending transaction manifest is unavailable") from exc
        if manifest.schema_version != journal.SCHEMA_VERSION or manifest.phase != "prepared":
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
    manifest: Manifest,
) -> TransactionReview:
    return _pending_review_from_manifest(workspace, transaction_dir, manifest)


def _recover_transactions_locked(
    workspace: Workspace,
    transactions_root: Path,
) -> None:
    storage.validate_transactions_root(workspace, transactions_root)
    storage.sweep_scratch(workspace)

    pending_review_ids: list[str] = []
    for transaction_dir in storage.transaction_directories(transactions_root):
        pending_review_id = _recover_transaction_entry(workspace, transaction_dir)
        if pending_review_id is None:
            continue
        pending_review_ids.append(pending_review_id)
        if len(pending_review_ids) > 1:
            raise TransactionError("workspace contains more than one pending review")


def _recover_transaction_entry(workspace: Workspace, transaction_dir: Path) -> str | None:
    """Recover one journal entry; return its review ID when it is a pending review.

    A pending review is inert: its ``prepared`` manifest records that no live content has
    been touched for it. Recovery therefore only confirms that nothing contradicts that and
    leaves the proposal alone. Whether the proposal can still be shown or applied is decided
    where it is used, so a damaged proposal never blocks reading, recovery, or its discard.
    """
    try:
        try:
            manifest = journal.load_manifest(workspace, transaction_dir)
        except IncompleteManifestError:
            manifest = None
        if (
            manifest is not None
            and manifest.schema_version == journal.SCHEMA_VERSION
            and manifest.phase == "prepared"
        ):
            _validate_pending_topology(transaction_dir)
            return manifest.transaction_id
        _recover_transaction(workspace, transaction_dir, manifest)
    except OSError as exc:
        raise TransactionError(f"could not recover transaction: {transaction_dir.name}") from exc
    return None


def _validate_pending_topology(transaction_dir: Path) -> None:
    """Reject a pending entry that shows any sign of a wiki swap.

    A missing or altered staged tree is not checked here: it makes the review stale and
    discardable, but it is not evidence that live content was touched.
    """
    if disk.directory_exists(storage.moved_out_wiki(transaction_dir), "transaction backup"):
        raise TransactionError("pending transaction unexpectedly contains a backup wiki")


def _get_pending_review_locked(
    workspace: Workspace,
    transactions_root: Path,
) -> TransactionReview | None:
    pending: TransactionReview | None = None
    for transaction_dir in storage.transaction_directories(transactions_root):
        try:
            manifest = journal.load_manifest(workspace, transaction_dir)
        except IncompleteManifestError as exc:
            raise TransactionError("pending transaction manifest is unavailable") from exc
        if manifest.schema_version != journal.SCHEMA_VERSION or manifest.phase != "prepared":
            continue
        loaded = _pending_review_from_manifest(workspace, transaction_dir, manifest)
        if pending is not None:
            raise TransactionError("workspace contains more than one pending review")
        pending = loaded
    return pending


def _pending_review_from_manifest(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: Manifest,
) -> TransactionReview:
    try:
        identity, review = journal.authenticated_review_records(transaction_dir, manifest)
    except TransactionError:
        return _unreadable_review(transaction_dir, manifest)
    prospective, _backup = journal.manifest_paths(workspace, transaction_dir, manifest)
    staged_proposal_intact = _staged_proposal_is_intact(
        workspace,
        transaction_dir,
        manifest,
        prospective,
        identity,
    )
    raw_destination_compatible = (
        raw_files.raw_destination(workspace, manifest) is not RawDestination.TAKEN
    )

    live_matches_base = disk.directory_exists(workspace.wiki_dir, "live wiki") and (
        disk.materialized_tree_digest(workspace.wiki_dir, transaction_dir)
        == identity.base_wiki_digest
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


def _unreadable_review(transaction_dir: Path, manifest: Manifest) -> TransactionReview:
    """Describe a pending review whose own records no longer vouch for each other.

    Its stored diff and metadata cannot be trusted, so none of them is shown. The review is
    reported from the manifest alone and as stale, which is what it is to the user: a
    proposal that cannot be applied any more and has to be discarded.
    """
    try:
        written_at = (transaction_dir / journal.MANIFEST_NAME).stat().st_mtime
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
    manifest: Manifest,
    prospective: Path,
    identity: Identity,
) -> bool:
    """Return whether the staged raw payload and wiki tree still match the reviewed bytes.

    Damage to staged content makes a review impossible to apply, exactly like a live edit
    does, so it is reported as a stale review that stays inspectable and discardable instead
    of an error that blocks every operation on the workspace.
    """
    try:
        raw_files.verify_pending_raw_payload(transaction_dir, manifest)
        _verify_prospective(prospective, identity.prospective_digest)
    except TransactionError:
        return False
    return True


def _draft_preconditions_match(
    workspace: Workspace,
    drafts: tuple[DraftRecord, ...],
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
    manifest: Manifest | None,
) -> None:
    """Settle an interrupted commit, provided its records say without doubt what it was.

    The manifest is ``None`` when it is missing or cannot be read.
    """
    try:
        identity = journal.load_identity(transaction_dir)
    except IncompleteManifestError:
        if manifest is None:
            if _has_durable_transaction_state(transaction_dir):
                raise TransactionError(
                    "schema-v2 transaction authentication state is unavailable"
                ) from None
        elif manifest.schema_version == journal.SCHEMA_VERSION or _has_review_artifact(
            transaction_dir
        ):
            raise TransactionError("schema-v2 transaction identity is unavailable") from None
        _recover_without_identity(workspace, transaction_dir)
        return

    reviewed = identity.review_digest is not None or _has_review_artifact(transaction_dir)
    if manifest is None:
        if reviewed:
            raise TransactionError("schema-v2 transaction manifest is unavailable")
        phase = None
    else:
        if manifest.schema_version == 1 and reviewed:
            raise TransactionError("legacy transaction contains schema-v2 authentication state")
        if (
            manifest.base_wiki_digest != identity.base_wiki_digest
            or manifest.prospective_digest != identity.prospective_digest
        ):
            raise TransactionError("manifest identities do not match transaction identity")
        if manifest.schema_version == journal.SCHEMA_VERSION:
            journal.validate_manifest_review(transaction_dir, manifest)
            _recover_accepted_transaction(workspace, transaction_dir, manifest, identity)
            return
        phase = manifest.phase
    trees = _observe_trees(workspace, transaction_dir, identity)
    _settle_swap(workspace, transaction_dir, plan_legacy_recovery(phase, trees))


def _has_review_artifact(transaction_dir: Path) -> bool:
    review_path = transaction_dir / journal.REVIEW_NAME
    return review_path.exists() or review_path.is_symlink()


def _has_durable_transaction_state(transaction_dir: Path) -> bool:
    fixed_artifacts = (
        transaction_dir / journal.MANIFEST_NAME,
        transaction_dir / journal.IDENTITY_NAME,
        transaction_dir / journal.REVIEW_NAME,
        transaction_dir / journal.PROSPECTIVE_NAME,
        transaction_dir / journal.BACKUP_NAME,
        transaction_dir / journal.RAW_PAYLOAD_NAME,
    )
    if any(path.exists() or path.is_symlink() for path in fixed_artifacts):
        return True
    try:
        return any(
            path.name.startswith(storage.RETIRED_BACKUP_PREFIX)
            for path in transaction_dir.iterdir()
        )
    except OSError as exc:
        raise TransactionError("could not inspect incomplete transaction state") from exc


def _recover_accepted_transaction(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: Manifest,
    identity: Identity,
) -> None:
    """Settle the interrupted commit of an accepted review."""
    if manifest.phase == "accepted":
        raw_files.verify_pending_raw_payload(transaction_dir, manifest)
    trees = _observe_trees(workspace, transaction_dir, identity)
    plan = plan_recovery(manifest.phase, trees, raw_files.raw_destination(workspace, manifest))
    match plan:
        case Step.RESUME:
            # A review that is pending again is nothing that recovery has failed at.
            with suppress(_ReviewReopenedError):
                _resume_accepted_commit_locked(workspace, transaction_dir, manifest)
        case Step.REOPEN:
            _reopen_review(transaction_dir, manifest)
        case Step.STORE_RAW_SOURCE:
            raw_files.persist_raw_source(workspace, transaction_dir, manifest)
            storage.cleanup_transaction(workspace, transaction_dir)
        case _:
            _settle_swap(workspace, transaction_dir, plan)


def _reopen_review(transaction_dir: Path, manifest: Manifest) -> None:
    """Make an accepted review pending again because its raw source cannot be stored.

    The raw source comes first, so nothing at all was written for the review, provided the
    one hard link to its payload is the payload itself. A pending review is inert, and
    whether it is stale is found out where it is used.
    """
    raw_files.require_authenticated_raw_payload_links(transaction_dir, manifest, expected_links=1)
    journal.write_manifest(transaction_dir, replace(manifest, phase="prepared"))


def _observe_trees(workspace: Workspace, transaction_dir: Path, identity: Identity) -> Trees:
    """Find out which wiki tree stands at each place that a commit moves trees between."""

    def tree_at(path: Path, label: str) -> Tree:
        if not disk.directory_exists(path, label):
            return Tree.MISSING
        try:
            digest = disk.materialized_tree_digest(path, transaction_dir)
        except TransactionError:
            return Tree.OTHER
        if digest == identity.base_wiki_digest:
            return Tree.BASE
        return Tree.NEW if digest == identity.prospective_digest else Tree.OTHER

    live_wiki.validate_configured_wiki(workspace, allow_missing=True)
    return Trees(
        live=tree_at(workspace.wiki_dir, "live wiki"),
        backup=tree_at(storage.moved_out_wiki(transaction_dir), "transaction backup"),
        prospective=tree_at(transaction_dir / journal.PROSPECTIVE_NAME, "prospective wiki"),
    )


def _settle_swap(workspace: Workspace, transaction_dir: Path, plan: Step | Refusal) -> None:
    """Carry out a plan after which the wiki is in place and the entry is gone."""
    match plan:
        case Refusal(reason=reason):
            raise TransactionError(reason)
        case Step.PUT_BASE_BACK:
            _move_wiki_in(workspace, storage.moved_out_wiki(transaction_dir))
        case Step.MOVE_NEW_IN:
            _move_wiki_in(workspace, transaction_dir / journal.PROSPECTIVE_NAME)
        case Step.CLEAN_UP:
            pass
        case _:
            raise TransactionError("the interrupted commit has not moved the wiki")
    storage.cleanup_transaction(workspace, transaction_dir)


def _move_wiki_in(workspace: Workspace, tree: Path) -> None:
    disk.sync_tree(tree)
    live_wiki.rename_workspace_entry(workspace, tree, workspace.wiki_dir)
    disk.sync_tree(workspace.wiki_dir)


def _recover_without_identity(workspace: Workspace, transaction_dir: Path) -> None:
    backup = transaction_dir / journal.BACKUP_NAME
    live_exists = disk.directory_exists(workspace.wiki_dir, "live wiki")
    backup_exists = disk.directory_exists(backup, "transaction backup")
    if backup_exists:
        raise TransactionError("incomplete transaction backup identity is unavailable")
    if not live_exists:
        raise TransactionError("incomplete transaction has no live wiki or authenticated backup")
    storage.cleanup_transaction(workspace, transaction_dir)


def _restore_concurrent_backup(
    workspace: Workspace,
    transaction_dir: Path,
    backup: Path,
) -> None:
    """Undo the swap: the new wiki goes back to its staging place, the old one to its own.

    No wiki is deleted at the live path. A deletion that is interrupted would leave a part
    of the new wiki there.
    """
    disk.sync_tree(backup)
    live_wiki.rename_workspace_entries(
        workspace,
        (
            (workspace.wiki_dir, transaction_dir / journal.PROSPECTIVE_NAME),
            (backup, workspace.wiki_dir),
        ),
    )
    disk.sync_tree(workspace.wiki_dir)
    storage.cleanup_transaction(workspace, transaction_dir)


def _quarantine_backup_and_cleanup(
    workspace: Workspace,
    transaction_dir: Path,
    backup: Path,
    expected_digest: str,
) -> None:
    quarantine = transaction_dir / f"{storage.RETIRED_BACKUP_PREFIX}{uuid.uuid4().hex}"
    live_wiki.rename_workspace_entry(workspace, backup, quarantine)
    disk.sync_tree(quarantine)
    if disk.materialized_tree_digest(quarantine, transaction_dir) != expected_digest:
        _restore_concurrent_backup(workspace, transaction_dir, quarantine)
        raise _ConcurrentLiveEditError("live wiki changed during swap")
    storage.cleanup_transaction(workspace, transaction_dir)


def _stage_validation_workspace(
    workspace: Workspace,
    validation_workspace: Workspace,
    raw_source: RawSource | None,
) -> None:
    validation_workspace.root.mkdir(parents=True)
    disk.copy_tree_materialized(workspace.wiki_dir, validation_workspace.wiki_dir)
    if workspace.raw_dir.is_dir() and not workspace.raw_dir.is_symlink():
        disk.copy_tree_materialized(workspace.raw_dir, validation_workspace.raw_dir)
    else:
        validation_workspace.raw_dir.mkdir(parents=True)

    if raw_source is None:
        return
    relative = raw_files.validated_raw_relative(workspace, raw_source.stored_relative_path)
    destination = validation_workspace.root.joinpath(*PurePosixPath(relative).parts)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if destination.is_symlink() or not destination.is_file():
            raise TransactionError(f"staged raw destination is occupied: {relative}")
        if disk.file_digest(destination) != raw_source.sha256:
            raise TransactionError(f"staged raw destination has a different digest: {relative}")
    else:
        destination.write_bytes(raw_source.content)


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


def _verify_prospective(path: Path, expected_digest: str) -> None:
    if path.is_symlink() or not path.is_dir():
        raise TransactionError(f"prospective wiki is missing: {path}")
    actual = disk.tree_digest(path)
    if actual != expected_digest:
        raise TransactionError("prospective wiki no longer matches the reviewed tree")


def _require_lint(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: Manifest,
    prospective: Path,
) -> None:
    """Refuse a review that would leave the wiki with lint errors.

    The proposal itself is known to be the reviewed one, which passed lint. What can have
    changed since are the raw sources that its Source documents name. That is for the moment
    before a review is accepted. Once it is, the journal and the trees decide alone: a raw
    source can be lost at any time, also right after a commit, and lint reports it then.
    """
    staged_raw = (
        {}
        if manifest.raw_path is None
        else {manifest.raw_path: transaction_dir / journal.RAW_PAYLOAD_NAME}
    )
    errors = [
        finding
        for finding in lint_bundle(prospective, workspace, staged_raw=staged_raw)
        if finding.severity is Severity.ERROR
    ]
    if errors:
        # Every citation of a lost raw source fails as well; the source itself says why.
        errors.sort(key=lambda finding: finding.code != "SOURCE001")
        more = f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""
        raise ReviewLintError(
            f"pending review would leave lint errors: {errors[0].code} "
            f"{errors[0].path or 'wiki'}: {errors[0].message}{more}"
        )


def _load_diagnostic_manifest(
    workspace: Workspace,
    transaction_name: str,
    transaction_descriptor: int,
) -> Manifest:
    descriptor: int | None = None
    try:
        descriptor = os.open(
            journal.MANIFEST_NAME,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
            dir_fd=transaction_descriptor,
        )
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise IncompleteManifestError
        if metadata.st_size > _MAX_DIAGNOSTIC_MANIFEST_BYTES:
            raise IncompleteManifestError

        content = bytearray()
        remaining = _MAX_DIAGNOSTIC_MANIFEST_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, min(65_536, remaining))
            if not chunk:
                break
            content.extend(chunk)
            remaining -= len(chunk)
        if len(content) > _MAX_DIAGNOSTIC_MANIFEST_BYTES:
            raise IncompleteManifestError
    except OSError as exc:
        raise IncompleteManifestError from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)
    try:
        manifest = journal.parse_manifest_bytes(bytes(content))
    except (RecursionError, ValueError) as exc:
        raise IncompleteManifestError from exc
    if manifest.base_wiki_digest is None or manifest.prospective_digest is None:
        raise IncompleteManifestError
    _validate_diagnostic_manifest_relationships(workspace, transaction_name, manifest)
    return manifest


def _validate_diagnostic_manifest_relationships(
    workspace: Workspace,
    transaction_name: str,
    manifest: Manifest,
) -> None:
    if manifest.transaction_id != transaction_name:
        raise TransactionError("transaction directory does not match manifest ID")
    expected_dir = PurePosixPath(".bundlewalker", "transactions", transaction_name)
    if PurePosixPath(manifest.prospective_path) != expected_dir / journal.PROSPECTIVE_NAME:
        raise TransactionError("prospective path is not a safe workspace-relative path")
    if PurePosixPath(manifest.backup_path) != expected_dir / journal.BACKUP_NAME:
        raise TransactionError("backup path is not a safe workspace-relative path")
    if manifest.raw_path is not None:
        journal.validated_raw_manifest_relative(workspace, Path(manifest.raw_path))


def _load_diagnostic_identity(
    transaction_descriptor: int,
    manifest: Manifest,
) -> Identity:
    descriptor: int | None = None
    try:
        descriptor = os.open(
            journal.IDENTITY_NAME,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
            dir_fd=transaction_descriptor,
        )
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > _MAX_DIAGNOSTIC_IDENTITY_BYTES:
            raise IncompleteManifestError
        content = bytearray()
        remaining = _MAX_DIAGNOSTIC_IDENTITY_BYTES + 1
        while remaining:
            chunk = os.read(descriptor, min(4_096, remaining))
            if not chunk:
                break
            content.extend(chunk)
            remaining -= len(chunk)
        if len(content) > _MAX_DIAGNOSTIC_IDENTITY_BYTES:
            raise IncompleteManifestError
    except OSError as exc:
        raise IncompleteManifestError from exc
    finally:
        if descriptor is not None:
            os.close(descriptor)

    try:
        parsed: object = json.loads(bytes(content).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise IncompleteManifestError from exc
    if not isinstance(parsed, dict):
        raise IncompleteManifestError
    untyped_values = cast(dict[object, object], parsed)
    if not all(isinstance(key, str) for key in untyped_values):
        raise IncompleteManifestError
    values = cast(dict[str, object], untyped_values)
    required_keys = {"base_wiki_digest", "prospective_digest"}
    if manifest.schema_version == journal.SCHEMA_VERSION:
        required_keys.add("review_digest")
    if set(values) != required_keys:
        raise IncompleteManifestError
    base = values.get("base_wiki_digest")
    prospective = values.get("prospective_digest")
    review = values.get("review_digest")
    if (
        not isinstance(base, str)
        or journal.SHA256.fullmatch(base) is None
        or not isinstance(prospective, str)
        or journal.SHA256.fullmatch(prospective) is None
        or (
            manifest.schema_version == journal.SCHEMA_VERSION
            and (not isinstance(review, str) or journal.SHA256.fullmatch(review) is None)
        )
    ):
        raise IncompleteManifestError
    if base != manifest.base_wiki_digest or prospective != manifest.prospective_digest:
        raise TransactionError("manifest identities do not match transaction identity")
    validated_review = review if isinstance(review, str) else None
    return Identity(
        base_wiki_digest=base,
        prospective_digest=prospective,
        review_digest=validated_review,
    )


def _settle_failed_swap(
    workspace: Workspace,
    transaction_dir: Path,
    phase: Phase,
    identity: Identity,
    cause: OSError | TransactionError,
) -> NoReturn:
    """Leave a whole wiki behind after a commit failed in the middle, and report the failure."""
    try:
        trees = _observe_trees(workspace, transaction_dir, identity)
        _settle_swap(workspace, transaction_dir, plan_swap(phase, trees))
    except TransactionError as recovery_error:
        raise TransactionError(
            f"transaction commit failed ({cause}) and recovery was unsuccessful: {recovery_error}"
        ) from cause
    raise TransactionError(
        f"transaction commit failed and filesystem state was recovered: {cause}"
    ) from cause
