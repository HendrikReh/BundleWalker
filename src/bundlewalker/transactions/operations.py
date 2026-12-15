# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""What the rest of BundleWalker does with transactions, each under the workspace lock."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from bundlewalker.changes import ChangeValidationContext
from bundlewalker.coordination import workspace_lock
from bundlewalker.domain import ChangeSet, ReviewKind, ReviewStatus
from bundlewalker.errors import (
    ReviewMismatchError,
    ReviewNotFoundError,
    ReviewPendingError,
    ReviewStaleError,
    TransactionError,
)
from bundlewalker.transactions import commit, journal, prepare, recovery, reviews, storage
from bundlewalker.transactions.journal import IncompleteManifestError, Manifest
from bundlewalker.transactions.prepare import PreparedTransaction
from bundlewalker.transactions.reviews import TransactionReview
from bundlewalker.workspace import RawSource, Workspace


@dataclass(frozen=True, slots=True)
class QuiescentWorkspace:
    """Proof that recovery and review checks passed while the workspace lock is held."""

    workspace: Workspace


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
        recovery.recover_transactions_locked(workspace, transactions_root)
        existing = reviews.get_pending_review_locked(workspace, transactions_root)
        if existing is not None:
            raise ReviewPendingError(existing.review_id)
        return prepare.prepare_transaction_locked(
            workspace,
            change_set,
            context,
            raw_source,
            occurred_at,
            kind=kind,
            transactions_root=transactions_root,
        )


def apply_pending_review(workspace: Workspace, review_id: str) -> None:
    """Apply the current durable review selected by its opaque identity."""
    with workspace_lock(workspace):
        transaction_dir, manifest = _require_pending_manifest_locked(workspace, review_id)
        review = _load_transaction_review(workspace, transaction_dir, manifest)
        if review.status is ReviewStatus.STALE:
            raise ReviewStaleError(f"pending review is stale: {review_id}")
        commit.accept_and_commit_locked(workspace, transaction_dir, manifest)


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
    transactions_root = workspace.root.joinpath(*journal.TRANSACTIONS_PATH.parts)
    if not transactions_root.exists():
        return
    with workspace_lock(workspace):
        recovery.recover_transactions_locked(workspace, transactions_root)


def get_pending_review(workspace: Workspace) -> TransactionReview | None:
    """Return the workspace's durable pending review, including live staleness."""
    transactions_root = workspace.root.joinpath(*journal.TRANSACTIONS_PATH.parts)
    if not transactions_root.exists():
        return None
    with workspace_lock(workspace):
        recovery.recover_transactions_locked(workspace, transactions_root)
        return reviews.get_pending_review_locked(workspace, transactions_root)


def ensure_no_pending_review(workspace: Workspace) -> None:
    """Raise when the workspace already contains a durable pending review."""
    pending = get_pending_review(workspace)
    if pending is not None:
        raise ReviewPendingError(pending.review_id)


@contextmanager
def quiescent_workspace(workspace: Workspace) -> Generator[QuiescentWorkspace]:
    """Recover and retain the workspace lock while no durable review remains."""
    transactions_root = workspace.root.joinpath(*journal.TRANSACTIONS_PATH.parts)
    with workspace_lock(workspace):
        if transactions_root.exists() or transactions_root.is_symlink():
            recovery.recover_transactions_locked(workspace, transactions_root)
            pending = reviews.get_pending_review_locked(workspace, transactions_root)
            if pending is not None:
                raise ReviewPendingError(pending.review_id)
        yield QuiescentWorkspace(workspace)


def _require_pending_manifest_locked(
    workspace: Workspace,
    review_id: object,
) -> tuple[Path, Manifest]:
    if not isinstance(review_id, str) or journal.REVIEW_ID.fullmatch(review_id) is None:
        raise ReviewMismatchError("review ID does not match the pending review")
    transactions_root = workspace.root.joinpath(*journal.TRANSACTIONS_PATH.parts)
    if not transactions_root.exists():
        raise ReviewNotFoundError("workspace has no pending review")
    recovery.recover_transactions_locked(workspace, transactions_root)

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
    return reviews.pending_review_from_manifest(workspace, transaction_dir, manifest)
