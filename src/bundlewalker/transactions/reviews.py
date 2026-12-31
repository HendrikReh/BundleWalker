# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""The pending review: what it shows, and whether it can still be applied."""

from __future__ import annotations

import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from bundlewalker.changes import require_unchanged_reads
from bundlewalker.domain import ChangeOperation, OkfDocument, ReviewKind, ReviewStatus
from bundlewalker.errors import OkfError, TransactionError, WorkspaceBusyError
from bundlewalker.evidence import CurrentChecks, EvidenceView, ResolvedCitation
from bundlewalker.files import path_is_dir, path_is_symlink
from bundlewalker.okf.discovery import occupied_paths, path_key
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.snapshot import consistent_tree
from bundlewalker.originals import consistent_originals
from bundlewalker.transactions import disk, journal, raw_files, storage
from bundlewalker.transactions.journal import (
    DraftRecord,
    Identity,
    IncompleteManifestError,
    Manifest,
    ReviewRecord,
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

    return TransactionReview(
        review_id=review.transaction_id,
        kind=review.kind,
        status=(
            ReviewStatus.PENDING
            if (
                staged_proposal_intact
                and raw_destination_compatible
                and _preconditions_match(
                    workspace,
                    manifest.drafts,
                    review,
                    clock,
                    prospective,
                    identity.base_wiki_digest,
                )
            )
            else ReviewStatus.STALE
        ),
        summary=review.summary,
        diff=review.diff,
        changed_paths=review.changed_paths,
        created_at=review.created_at,
    )


_LINK_NOTICE = "Materialize symlink "
_TARGET_NOTICE = "Symlink target SHA-256 "


def _link_paths(links: tuple[disk.Link, ...]) -> str:
    return "".join(f"{_LINK_NOTICE}{'wiki/' + link.path!a}\n" for link in sorted(links))


def link_notice(links: tuple[disk.Link, ...]) -> str:
    """Keep the original path records first and bind targets in the same order."""
    return _link_paths(links) + "".join(
        f"{_TARGET_NOTICE}{link.target_digest}\n" for link in sorted(links)
    )


def links_match(review: ReviewRecord, links: tuple[disk.Link, ...]) -> bool:
    # Version 1 predates notices. Early version 2 reviews recorded only paths.
    if review.schema_version == 1:
        return True
    paths = _link_paths(links)
    if not review.diff.startswith(paths):
        return False
    expected = link_notice(links) if review.diff.startswith(_TARGET_NOTICE, len(paths)) else paths
    return review.diff.startswith(expected) and not review.diff.startswith(
        (_LINK_NOTICE, _TARGET_NOTICE), len(expected)
    )


def _matching_documents(
    workspace: Workspace,
    review: ReviewRecord,
    prospective: Path,
    drafts: tuple[DraftRecord, ...],
    expected_base: str,
) -> dict[str, OkfDocument] | None:
    """Check the authenticated base and drafts inside the caller's consistent tree."""
    try:
        digest, links = disk.materialized_tree_state(workspace.wiki_dir, prospective.parent)
    except WorkspaceBusyError:
        raise
    except TransactionError:
        # A broken live link makes the proposal stale. Its records remain inspectable.
        return None
    if digest != expected_base or not links_match(review, links):
        return None
    documents = OkfRepository(workspace.wiki_dir).scan()
    return documents if _drafts_match(workspace, drafts, documents) else None


def eligible_roots(
    workspace: Workspace,
    review: ReviewRecord,
    clock: Callable[[], datetime] | None,
    prospective: Path,
    drafts: tuple[DraftRecord, ...],
    *,
    read_revisions: frozenset[tuple[str, str]] = frozenset(),
    resolutions: frozenset[ResolvedCitation] = frozenset(),
    expected_base: str,
) -> bool:
    """Only prepared reviews depend on live eligibility. Recovery honors acceptance."""
    roots = review.current_roots
    try:
        # Recheck the cited originals after the potentially long closing tree walk.
        with consistent_originals(), consistent_tree(workspace.wiki_dir) as revisions:
            if not roots:
                links = tuple(
                    disk.link_state(workspace.wiki_dir, name)
                    for name, info in revisions.items()
                    if info and stat.S_ISLNK(info[2])
                )
                return links_match(review, links)
            documents = _matching_documents(workspace, review, prospective, drafts, expected_base)
            if documents is None:
                return False
            require_unchanged_reads(read_revisions, documents.get)
            now = clock() if clock else datetime.now(UTC)
            live = EvidenceView(workspace.wiki_dir, documents, now, workspace)
            # Reuse the authenticated base for unchanged pages. An otherwise current
            # refresh can introduce a cycle or exceed the depth limit in its new graph.
            staged = OkfRepository(prospective)
            changes = {draft.path: staged.get(draft.path) for draft in drafts}
            rendered = EvidenceView(prospective, documents | changes, now, workspace)
            checks = CurrentChecks()
            if not checks.include(live, roots, resolutions):
                return False
            if not checks.include(rendered, (*roots, *changes), frozenset()):
                return False
        return checks.unexpired(clock or (lambda: datetime.now(UTC)))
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
    review: ReviewRecord,
    clock: Callable[[], datetime] | None,
    prospective: Path,
    expected_base: str,
) -> bool:
    if not disk.directory_exists(workspace.wiki_dir, "live wiki"):
        return False
    if review.current_roots:
        return eligible_roots(
            workspace, review, clock, prospective, drafts, expected_base=expected_base
        )
    try:
        with consistent_tree(workspace.wiki_dir):
            return (
                _matching_documents(workspace, review, prospective, drafts, expected_base)
                is not None
            )
    except OkfError:
        return False


def _drafts_match(
    workspace: Workspace, drafts: tuple[DraftRecord, ...], live_documents: dict[str, OkfDocument]
) -> bool:
    occupied = occupied_paths(workspace.wiki_dir)
    for draft in drafts:
        if draft.operation is ChangeOperation.REPLACE:
            existing = live_documents.get(draft.path)
            if existing is None or existing.digest != draft.base_digest:
                return False
        elif path_key(f"{draft.path}.md") in occupied:
            return False
    return True


def verify_prospective(path: Path, expected_digest: str) -> None:
    if path_is_symlink(path) or not path_is_dir(path):
        raise TransactionError(f"prospective wiki is missing: {path}")
    actual = disk.tree_digest(path)
    if actual != expected_digest:
        raise TransactionError("prospective wiki no longer matches the reviewed tree")
