# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""The pending review: what it shows, and whether it can still be applied."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from bundlewalker.domain import ChangeOperation, OkfDocument, ReviewKind, ReviewStatus
from bundlewalker.errors import OkfError, TransactionError
from bundlewalker.evidence import EvidenceView
from bundlewalker.files import path_is_dir, path_is_symlink
from bundlewalker.okf.discovery import occupied_paths, path_key
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.originals import consistent_originals
from bundlewalker.transactions import disk, journal, raw_files, storage
from bundlewalker.transactions.journal import (
    DraftRecord,
    Identity,
    IncompleteManifestError,
    Manifest,
)
from bundlewalker.transactions.plan import RawDestination
from bundlewalker.workspace import Workspace

_UNREADABLE_REVIEW_DIFF = (
    "The stored records of this review are damaged, so its changes can be neither shown nor "
    "applied. Discard the review and prepare the change again.\n"
)


@dataclass(frozen=True, slots=True)
class TransactionReview:
    review_id: str
    kind: ReviewKind
    status: ReviewStatus
    summary: str
    diff: str
    changed_paths: tuple[str, ...]
    created_at: datetime


def pending_manifest_locked(
    workspace: Workspace,
    transactions_root: Path,
) -> tuple[Path, Manifest] | None:
    """Find the one prepared entry of a recovered journal, and fail if there are more."""
    pending: tuple[Path, Manifest] | None = None
    for transaction_dir in storage.transaction_directories(transactions_root):
        try:
            manifest = journal.load_manifest(workspace, transaction_dir)
        except IncompleteManifestError as exc:
            raise TransactionError("pending transaction manifest is unavailable") from exc
        if manifest.schema_version != journal.SCHEMA_VERSION or manifest.phase != "prepared":
            continue
        if pending is not None:
            raise TransactionError("workspace contains more than one pending review")
        pending = transaction_dir, manifest
    return pending


def get_pending_review_locked(
    workspace: Workspace,
    transactions_root: Path,
    clock: Callable[[], datetime] | None = None,
) -> TransactionReview | None:
    pending = pending_manifest_locked(workspace, transactions_root)
    return (
        None if pending is None else pending_review_from_manifest(workspace, *pending, clock=clock)
    )


def pending_review_from_manifest(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: Manifest,
    *,
    clock: Callable[[], datetime] | None = None,
) -> TransactionReview:
    try:
        identity, review = journal.authenticated_review_records(transaction_dir, manifest)
    except TransactionError:
        return _unreadable_review(transaction_dir, manifest)
    prospective, _backup = journal.wiki_paths(transaction_dir)
    staged_proposal_intact = _staged_proposal_is_intact(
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
    return TransactionReview(
        review_id=review.transaction_id,
        kind=review.kind,
        status=(
            ReviewStatus.PENDING
            if (
                staged_proposal_intact
                and live_matches_base
                and raw_destination_compatible
                and _preconditions_match(workspace, manifest.drafts, review.current_roots, clock)
            )
            else ReviewStatus.STALE
        ),
        summary=review.summary,
        diff=review.diff,
        changed_paths=review.changed_paths,
        created_at=review.created_at,
    )


@consistent_originals()
def eligible_roots(
    workspace: Workspace,
    roots: tuple[str, ...],
    clock: Callable[[], datetime] | None,
    *,
    documents: dict[str, OkfDocument] | None = None,
) -> bool:
    """Only prepared reviews depend on live eligibility. Recovery honors acceptance."""
    if not roots:
        return True
    try:
        if documents is None:
            documents = OkfRepository(workspace.wiki_dir).scan()
        view = EvidenceView(
            workspace.wiki_dir, documents, clock() if clock else datetime.now(UTC), workspace
        )
        earliest = None
        for key in roots:
            decision = view.check(key)
            if decision.reason is not None:
                return False
            if decision.expires and (earliest is None or decision.expires < earliest):
                earliest = decision.expires
        return earliest is None or (clock() if clock else datetime.now(UTC)) < earliest
    except (OkfError, OSError, ValueError):
        return False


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
        verify_prospective(prospective, identity.prospective_digest)
    except TransactionError:
        return False
    return True


def _preconditions_match(
    workspace: Workspace,
    drafts: tuple[DraftRecord, ...],
    roots: tuple[str, ...],
    clock: Callable[[], datetime] | None,
) -> bool:
    try:
        live_documents = OkfRepository(workspace.wiki_dir).scan()
    except OkfError:
        return False
    occupied = occupied_paths(workspace.wiki_dir)
    for draft in drafts:
        if draft.operation is ChangeOperation.REPLACE:
            existing = live_documents.get(draft.path)
            if existing is None or existing.digest != draft.base_digest:
                return False
        elif path_key(f"{draft.path}.md") in occupied:
            return False
    return eligible_roots(workspace, roots, clock, documents=live_documents)


def verify_prospective(path: Path, expected_digest: str) -> None:
    if path_is_symlink(path) or not path_is_dir(path):
        raise TransactionError(f"prospective wiki is missing: {path}")
    actual = disk.tree_digest(path)
    if actual != expected_digest:
        raise TransactionError("prospective wiki no longer matches the reviewed tree")
