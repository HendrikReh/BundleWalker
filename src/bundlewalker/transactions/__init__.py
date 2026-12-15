# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import secrets
import shutil
import stat
import uuid
from collections.abc import Generator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import NoReturn, cast

from bundlewalker.changes import ChangeValidationContext, build_prospective_wiki
from bundlewalker.coordination import LOCK_NAME, open_workspace_directory, workspace_lock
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
from bundlewalker.paths import belongs_to_another_program, is_os_metadata_name, relative_parts
from bundlewalker.transactions import disk, journal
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
from bundlewalker.workspace import RawSource, Workspace

_TRANSACTIONS_PATH = PurePosixPath(".bundlewalker/transactions")
# Scratch storage holds only disposable work: a review that is still being staged and
# finished transactions on their way to deletion. Nothing in it is ever authoritative.
_SCRATCH_PATH = PurePosixPath(".bundlewalker/scratch")
_STAGING_PREFIX = "staging-"
_RETIRED_PREFIX = "retired-"
# Quarantine storage keeps what an explicit repair set aside. BundleWalker never deletes it.
_QUARANTINE_PATH = PurePosixPath(".bundlewalker/quarantine")
_VALIDATION_WORKSPACE_NAME = "validation-workspace"
# The raw source on its way to its place, on a volume that has no hard links.
_RAW_COPY_NAME = "raw-source.copy"
_QUARANTINE_PREFIX = ".retired-backup-"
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


class _RawDestinationCompatibilityError(TransactionError):
    pass


class _RawPersistenceAmbiguityError(TransactionError):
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
    prospective_wiki = transaction_dir / journal.PROSPECTIVE_NAME
    backup_wiki = transaction_dir / journal.BACKUP_NAME
    if transaction_dir.exists() or transaction_dir.is_symlink():
        raise TransactionError(f"transaction ID is already in use: {transaction_id}")

    # Staging takes many steps and is not atomic, so it happens in scratch storage. The
    # journal only ever gains a complete, authenticated entry, in one rename; an interrupted
    # preparation leaves nothing behind that recovery would have to interpret.
    scratch_root = _ensure_scratch_root(workspace)
    staging_dir = scratch_root / f"{_STAGING_PREFIX}{transaction_id}"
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
        _write_raw_payload(staging_dir, raw_source)
        disk.remove_tree(validation_root)
        journal.write_review(staging_dir, review)
        identity = Identity(
            base_wiki_digest=base_wiki_digest,
            prospective_digest=prospective_digest,
            review_digest=journal.digest_of_review(staging_dir),
        )
        journal.write_identity(staging_dir, identity)
        journal.write_manifest(staging_dir, manifest)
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
    _validate_configured_wiki(workspace)
    _require_lint(workspace, transaction_dir, manifest, prospective)
    try:
        _require_compatible_raw_destination(workspace, manifest)
    except _RawDestinationCompatibilityError as exc:
        raise ReviewStaleError(f"pending review is stale because {exc}") from exc
    # The commit carries over what other programs keep in the wiki right before the swap.
    # Doing it here as well shows whether it can be done while the review can still wait.
    _carry_over_other_programs_entries(workspace, prospective)
    manifest = replace(manifest, phase="accepted")
    journal.write_manifest(transaction_dir, manifest)
    try:
        _resume_accepted_commit_locked(workspace, transaction_dir, manifest)
    except _ReviewReopenedError as exc:
        if _raw_destination(workspace, manifest) is RawDestination.TAKEN:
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
            _persist_raw_source(workspace, transaction_dir, manifest)
        except _RawDestinationCompatibilityError as exc:
            _reopen_review(transaction_dir, manifest)
            raise _ReviewReopenedError(str(exc)) from exc
        manifest = replace(manifest, phase="raw-persisted")
        journal.write_manifest(transaction_dir, manifest)
    else:
        _persist_raw_source(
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
        _cleanup_transaction(workspace, transaction_dir)
        raise TransactionError("live wiki changed during swap")

    if manifest.phase != "swapping":
        manifest = replace(manifest, phase="swapping")
        journal.write_manifest(transaction_dir, manifest)
    try:
        # The swap replaces the whole directory. Last of all before it, the new wiki gets
        # what other programs keep in the live one, as it is at this moment.
        _carry_over_other_programs_entries(workspace, prospective)
        _rename_workspace_entries(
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
            if name != journal.BACKUP_NAME and not name.startswith(_QUARANTINE_PREFIX):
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
) -> tuple[Path, Manifest]:
    if not isinstance(review_id, str) or journal.REVIEW_ID.fullmatch(review_id) is None:
        raise ReviewMismatchError("review ID does not match the pending review")
    transactions_root = workspace.root.joinpath(*_TRANSACTIONS_PATH.parts)
    if not transactions_root.exists():
        raise ReviewNotFoundError("workspace has no pending review")
    _recover_transactions_locked(workspace, transactions_root)

    found: tuple[Path, Manifest] | None = None
    for transaction_dir in _transaction_directories(transactions_root):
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
    if disk.directory_exists(_moved_out_wiki(transaction_dir), "transaction backup"):
        raise TransactionError("pending transaction unexpectedly contains a backup wiki")


def _get_pending_review_locked(
    workspace: Workspace,
    transactions_root: Path,
) -> TransactionReview | None:
    pending: TransactionReview | None = None
    for transaction_dir in _transaction_directories(transactions_root):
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
    raw_destination_compatible = _raw_destination(workspace, manifest) is not RawDestination.TAKEN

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
        _verify_pending_raw_payload(transaction_dir, manifest)
        _verify_prospective(prospective, identity.prospective_digest)
    except TransactionError:
        return False
    return True


def _verify_pending_raw_payload(transaction_dir: Path, manifest: Manifest) -> None:
    payload = transaction_dir / journal.RAW_PAYLOAD_NAME
    if manifest.raw_sha256 is None:
        if payload.exists() or payload.is_symlink():
            raise TransactionError("transaction raw payload has no manifest identity")
        return
    if payload.is_symlink() or not payload.is_file():
        raise TransactionError("transaction raw payload is missing")
    if disk.file_digest(payload) != manifest.raw_sha256:
        raise TransactionError("transaction raw payload has a different digest")


def _raw_destination(workspace: Workspace, manifest: Manifest) -> RawDestination:
    """Say what stands at the path that the raw source of a review is stored at."""
    try:
        stored = _require_compatible_raw_destination(workspace, manifest)
    except _RawDestinationCompatibilityError:
        return RawDestination.TAKEN
    return RawDestination.STORED if stored else RawDestination.FREE


def _require_compatible_raw_destination(workspace: Workspace, manifest: Manifest) -> bool:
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
    except _RawDestinationCompatibilityError:
        raise
    except TransactionError as exc:
        raise _RawDestinationCompatibilityError(
            "raw destination parent is missing, linked, or not a directory"
        ) from exc
    return stored is not None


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
        return any(path.name.startswith(_QUARANTINE_PREFIX) for path in transaction_dir.iterdir())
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
        _verify_pending_raw_payload(transaction_dir, manifest)
    trees = _observe_trees(workspace, transaction_dir, identity)
    plan = plan_recovery(manifest.phase, trees, _raw_destination(workspace, manifest))
    match plan:
        case Step.RESUME:
            # A review that is pending again is nothing that recovery has failed at.
            with suppress(_ReviewReopenedError):
                _resume_accepted_commit_locked(workspace, transaction_dir, manifest)
        case Step.REOPEN:
            _reopen_review(transaction_dir, manifest)
        case Step.STORE_RAW_SOURCE:
            _persist_raw_source(workspace, transaction_dir, manifest)
            _cleanup_transaction(workspace, transaction_dir)
        case _:
            _settle_swap(workspace, transaction_dir, plan)


def _reopen_review(transaction_dir: Path, manifest: Manifest) -> None:
    """Make an accepted review pending again because its raw source cannot be stored.

    The raw source comes first, so nothing at all was written for the review, provided the
    one hard link to its payload is the payload itself. A pending review is inert, and
    whether it is stale is found out where it is used.
    """
    _require_authenticated_raw_payload_links(transaction_dir, manifest, expected_links=1)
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

    _validate_configured_wiki(workspace, allow_missing=True)
    return Trees(
        live=tree_at(workspace.wiki_dir, "live wiki"),
        backup=tree_at(_moved_out_wiki(transaction_dir), "transaction backup"),
        prospective=tree_at(transaction_dir / journal.PROSPECTIVE_NAME, "prospective wiki"),
    )


def _settle_swap(workspace: Workspace, transaction_dir: Path, plan: Step | Refusal) -> None:
    """Carry out a plan after which the wiki is in place and the entry is gone."""
    match plan:
        case Refusal(reason=reason):
            raise TransactionError(reason)
        case Step.PUT_BASE_BACK:
            _move_wiki_in(workspace, _moved_out_wiki(transaction_dir))
        case Step.MOVE_NEW_IN:
            _move_wiki_in(workspace, transaction_dir / journal.PROSPECTIVE_NAME)
        case Step.CLEAN_UP:
            pass
        case _:
            raise TransactionError("the interrupted commit has not moved the wiki")
    _cleanup_transaction(workspace, transaction_dir)


def _move_wiki_in(workspace: Workspace, tree: Path) -> None:
    disk.sync_tree(tree)
    _rename_workspace_entry(workspace, tree, workspace.wiki_dir)
    disk.sync_tree(workspace.wiki_dir)


def _moved_out_wiki(transaction_dir: Path) -> Path:
    """Return where the old wiki is while a swap goes on.

    Right before the entry is removed the backup gets another name, and is checked once more.
    """
    backup = transaction_dir / journal.BACKUP_NAME
    if not transaction_dir.exists():
        return backup
    try:
        renamed = sorted(
            path for path in transaction_dir.iterdir() if path.name.startswith(_QUARANTINE_PREFIX)
        )
    except OSError as exc:
        raise TransactionError("could not inspect quarantined transaction backup") from exc
    if len(renamed) > 1 or (renamed and (backup.exists() or backup.is_symlink())):
        raise TransactionError("transaction has ambiguous backup topology")
    return renamed[0] if renamed else backup


def _recover_without_identity(workspace: Workspace, transaction_dir: Path) -> None:
    backup = transaction_dir / journal.BACKUP_NAME
    live_exists = disk.directory_exists(workspace.wiki_dir, "live wiki")
    backup_exists = disk.directory_exists(backup, "transaction backup")
    if backup_exists:
        raise TransactionError("incomplete transaction backup identity is unavailable")
    if not live_exists:
        raise TransactionError("incomplete transaction has no live wiki or authenticated backup")
    _cleanup_transaction(workspace, transaction_dir)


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
    _rename_workspace_entries(
        workspace,
        (
            (workspace.wiki_dir, transaction_dir / journal.PROSPECTIVE_NAME),
            (backup, workspace.wiki_dir),
        ),
    )
    disk.sync_tree(workspace.wiki_dir)
    _cleanup_transaction(workspace, transaction_dir)


def _quarantine_backup_and_cleanup(
    workspace: Workspace,
    transaction_dir: Path,
    backup: Path,
    expected_digest: str,
) -> None:
    quarantine = transaction_dir / f"{_QUARANTINE_PREFIX}{uuid.uuid4().hex}"
    _rename_workspace_entry(workspace, backup, quarantine)
    disk.sync_tree(quarantine)
    if disk.materialized_tree_digest(quarantine, transaction_dir) != expected_digest:
        _restore_concurrent_backup(workspace, transaction_dir, quarantine)
        raise _ConcurrentLiveEditError("live wiki changed during swap")
    _cleanup_transaction(workspace, transaction_dir)


def _cleanup_transaction(workspace: Workspace, transaction_dir: Path) -> None:
    if workspace.wiki_dir.is_dir() and not workspace.wiki_dir.is_symlink():
        disk.sync_tree(workspace.wiki_dir)
    if transaction_dir.is_dir() and not transaction_dir.is_symlink():
        backup_candidates = [transaction_dir / journal.BACKUP_NAME]
        backup_candidates.extend(
            path for path in transaction_dir.iterdir() if path.name.startswith(_QUARANTINE_PREFIX)
        )
        for backup in backup_candidates:
            if backup.is_dir() and not backup.is_symlink():
                disk.sync_tree(backup)
    if transaction_dir.is_dir() and not transaction_dir.is_symlink():
        disk.sync_directory(transaction_dir)
        _retire_transaction_directory(workspace, transaction_dir)
    disk.sync_directory(transaction_dir.parent)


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
    disk.sync_directory(transaction_dir.parent)
    disk.sync_directory(scratch_root)
    _remove_scratch_entry(tombstone)


def _publish_staged_transaction(staging_dir: Path, transaction_dir: Path) -> None:
    """Move a completely staged review into the journal with one atomic rename."""
    if transaction_dir.exists() or transaction_dir.is_symlink():
        raise TransactionError(f"transaction ID is already in use: {transaction_dir.name}")
    disk.sync_directory(staging_dir)
    try:
        os.rename(staging_dir, transaction_dir)
    except OSError as exc:
        raise TransactionError("could not publish the staged transaction") from exc
    disk.sync_directory(transaction_dir.parent)
    disk.sync_directory(staging_dir.parent)


def _ensure_scratch_root(workspace: Workspace) -> Path:
    private_root = workspace.root / ".bundlewalker"
    scratch_root = workspace.root.joinpath(*_SCRATCH_PATH.parts)
    if scratch_root.is_symlink():
        raise TransactionError(f"transaction scratch path is a symlink: {scratch_root}")
    try:
        if not scratch_root.exists():
            scratch_root.mkdir(mode=0o700)
            disk.sync_directory(private_root)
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
    disk.copy_tree_materialized(workspace.wiki_dir, validation_workspace.wiki_dir)
    if workspace.raw_dir.is_dir() and not workspace.raw_dir.is_symlink():
        disk.copy_tree_materialized(workspace.raw_dir, validation_workspace.raw_dir)
    else:
        validation_workspace.raw_dir.mkdir(parents=True)

    if raw_source is None:
        return
    relative = _validated_raw_relative(workspace, raw_source.stored_relative_path)
    destination = validation_workspace.root.joinpath(*PurePosixPath(relative).parts)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if destination.is_symlink() or not destination.is_file():
            raise TransactionError(f"staged raw destination is occupied: {relative}")
        if disk.file_digest(destination) != raw_source.sha256:
            raise TransactionError(f"staged raw destination has a different digest: {relative}")
    else:
        destination.write_bytes(raw_source.content)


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
        disk.sync_directory(directory)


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
            disk.sync_directory(destination)
        elif stat.S_ISREG(status.st_mode):
            shutil.copy2(source, destination, follow_symlinks=False)
            disk.sync_file(destination)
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
    manifest: Manifest,
) -> os.stat_result:
    if manifest.raw_path is None or manifest.raw_sha256 is None:
        raise TransactionError("transaction does not have an authenticated raw payload")
    _verify_pending_raw_payload(transaction_dir, manifest)
    payload = transaction_dir / journal.RAW_PAYLOAD_NAME
    try:
        metadata = os.stat(payload, follow_symlinks=False)
    except OSError as exc:
        raise TransactionError("transaction raw payload could not be authenticated") from exc
    if not stat.S_ISREG(metadata.st_mode):
        raise TransactionError("transaction raw payload is not a regular file")
    return metadata


def _require_authenticated_raw_payload_links(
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


def _payload_has_one_link(transaction_dir: Path, manifest: Manifest) -> bool:
    try:
        _require_authenticated_raw_payload_links(transaction_dir, manifest, expected_links=1)
    except TransactionError:
        return False
    return True


# How the systems say that a volume has no hard links: exFAT and network shares among them.
_NO_HARD_LINKS = frozenset({errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.ENOSYS})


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


def _persist_raw_source(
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
                link_created = _link_raw_source(transaction_dir, relative.name, parent_descriptor)
                destination_stat = _compatible_raw_destination_stat_at(
                    parent_descriptor,
                    relative.name,
                    manifest.raw_sha256,
                )
                if destination_stat is None:
                    raise _RawDestinationCompatibilityError(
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
        if (
            link_created
            or destination_uses_payload
            or not _payload_has_one_link(transaction_dir, manifest)
        ):
            raise _RawPersistenceAmbiguityError(
                "raw persistence may have created an unaccounted hard link"
            ) from exc
        if isinstance(exc, _RawDestinationCompatibilityError):
            raise
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        raise _RawDestinationCompatibilityError(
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


def _write_raw_payload(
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
            disk.sync_directory(workspace.root)
        elif not bundlewalker_root.is_dir():
            raise TransactionError("transaction parent is not a regular directory")
        if not transactions_root.exists():
            transactions_root.mkdir()
            disk.sync_directory(bundlewalker_root)
        elif not transactions_root.is_dir():
            raise TransactionError("transaction storage is not a regular directory")
    except OSError as exc:
        raise TransactionError("could not create transaction storage") from exc
    if not transactions_root.resolve(strict=False).is_relative_to(root):
        raise TransactionError("transaction storage escapes workspace")
    return transactions_root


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


def _validated_raw_relative(workspace: Workspace, value: Path) -> str:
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


def _configured_wiki_parts(workspace: Workspace) -> tuple[str, ...]:
    parts = relative_parts(workspace.config.wiki_dir)
    if parts is None:
        raise TransactionError("configured wiki path is not workspace-relative")
    return parts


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
        disk.sync_directory(source.parent)
        if target.parent != source.parent:
            disk.sync_directory(target.parent)


def _workspace_relative(workspace: Workspace, path: Path) -> str:
    try:
        return path.relative_to(workspace.root).as_posix()
    except ValueError as exc:
        raise TransactionError("transaction path is outside workspace") from exc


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
