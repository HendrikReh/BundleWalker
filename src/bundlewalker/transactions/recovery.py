# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Finishing or undoing what an interrupted process left in the journal.

Recovery acts only on an entry whose records vouch for each other and whose trees are where a
commit leaves them. It refuses everything else and changes nothing then.
"""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path

from bundlewalker.errors import TransactionError
from bundlewalker.files import path_exists, path_is_symlink
from bundlewalker.transactions import commit, disk, journal, raw_files, storage, swap
from bundlewalker.transactions.commit import ReviewReopenedError
from bundlewalker.transactions.journal import (
    Identity,
    IncompleteManifestError,
    Manifest,
    ReviewRecord,
)
from bundlewalker.transactions.plan import Step, plan_legacy_recovery, plan_recovery
from bundlewalker.workspace import Workspace


def recover_transactions_locked(
    workspace: Workspace,
    transactions_root: Path,
) -> None:
    storage.validate_transactions_root(workspace, transactions_root)
    storage.sweep_scratch(workspace)

    pending_review_ids: list[str] = []
    for transaction_dir in storage.transaction_directories(transactions_root):
        pending_review_id = recover_transaction_entry(workspace, transaction_dir)
        if pending_review_id is None:
            continue
        pending_review_ids.append(pending_review_id)
        if len(pending_review_ids) > 1:
            raise TransactionError("workspace contains more than one pending review")


def recover_transaction_entry(workspace: Workspace, transaction_dir: Path) -> str | None:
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
        recover_transaction(workspace, transaction_dir, manifest)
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


def recover_transaction(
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
            review = journal.load_matching_review(transaction_dir, manifest, identity)
            _recover_accepted_transaction(workspace, transaction_dir, manifest, identity, review)
            return
        phase = manifest.phase
    trees = swap.observe_trees(workspace, transaction_dir, identity, None)
    swap.settle_swap(workspace, transaction_dir, plan_legacy_recovery(phase, trees))


def _has_review_artifact(transaction_dir: Path) -> bool:
    review_path = transaction_dir / journal.REVIEW_NAME
    return path_exists(review_path) or path_is_symlink(review_path)


def _has_durable_transaction_state(transaction_dir: Path) -> bool:
    fixed_artifacts = (
        transaction_dir / journal.MANIFEST_NAME,
        transaction_dir / journal.IDENTITY_NAME,
        transaction_dir / journal.REVIEW_NAME,
        transaction_dir / journal.PROSPECTIVE_NAME,
        transaction_dir / journal.BACKUP_NAME,
        transaction_dir / journal.RAW_PAYLOAD_NAME,
    )
    if any(path_exists(path) or path_is_symlink(path) for path in fixed_artifacts):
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
    review: ReviewRecord,
) -> None:
    """Settle the interrupted commit of an accepted review."""
    if manifest.phase == "accepted":
        raw_files.verify_pending_raw_payload(transaction_dir, manifest)
    trees = swap.observe_trees(workspace, transaction_dir, identity, review)
    plan = plan_recovery(manifest.phase, trees, raw_files.raw_destination(workspace, manifest))
    match plan:
        case Step.RESUME:
            # A review that is pending again is nothing that recovery has failed at.
            with suppress(ReviewReopenedError):
                commit.resume_accepted_commit_locked(workspace, transaction_dir, manifest)
        case Step.REOPEN:
            commit.reopen_review(transaction_dir, manifest)
        case Step.STORE_RAW_SOURCE:
            raw_files.persist_raw_source(workspace, transaction_dir, manifest)
            storage.cleanup_transaction(workspace, transaction_dir)
        case _:
            swap.settle_swap(workspace, transaction_dir, plan)


def _recover_without_identity(workspace: Workspace, transaction_dir: Path) -> None:
    backup = transaction_dir / journal.BACKUP_NAME
    live_exists = disk.directory_exists(workspace.wiki_dir, "live wiki")
    backup_exists = disk.directory_exists(backup, "transaction backup")
    if backup_exists:
        raise TransactionError("incomplete transaction backup identity is unavailable")
    if not live_exists:
        raise TransactionError("incomplete transaction has no live wiki or authenticated backup")
    storage.cleanup_transaction(workspace, transaction_dir)
