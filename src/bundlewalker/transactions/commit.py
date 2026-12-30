# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Carrying out a review that the user accepted: raw source first, then the wiki."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from bundlewalker.cancellation import checkpoint
from bundlewalker.domain import Severity
from bundlewalker.errors import ReviewLintError, ReviewStaleError, TransactionError
from bundlewalker.files import path_exists, path_is_dir, path_is_symlink
from bundlewalker.okf.lint import lint_bundle
from bundlewalker.transactions import (
    disk,
    journal,
    live_wiki,
    other_programs,
    raw_files,
    reviews,
    storage,
    swap,
)
from bundlewalker.transactions.journal import Manifest
from bundlewalker.transactions.plan import RawDestination
from bundlewalker.transactions.raw_files import RawDestinationCompatibilityError
from bundlewalker.transactions.swap import ConcurrentLiveEditError
from bundlewalker.workspace import Workspace


class ReviewReopenedError(TransactionError):
    """The raw source of an accepted review could not be stored, so the review is pending again."""


def accept_and_commit_locked(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: Manifest,
    *,
    clock: Callable[[], datetime] | None = None,
) -> None:
    """Make the last checks on a pending review, accept it, and carry the commit out.

    The caller has just found the review pending: under the lock it still holds, the staged
    proposal, the live wiki and the live concepts all matched what was reviewed. They are not
    hashed again before acceptance. For a restricted proposal, recheck the evidence after
    lint, since a deadline can pass while the lock is held. The commit reads the proposal
    again before the swap and the replaced wiki after it.
    """
    prospective, _backup = journal.wiki_paths(transaction_dir)
    live_wiki.validate_configured_wiki(workspace)
    _require_lint(workspace, transaction_dir, manifest, prospective)
    try:
        raw_files.require_compatible_raw_destination(workspace, manifest)
    except RawDestinationCompatibilityError as exc:
        raise ReviewStaleError(f"pending review is stale because {exc}") from exc
    # The commit carries over what other programs keep in the wiki right before the swap.
    # Doing it here as well shows whether it can be done while the review can still wait.
    other_programs.carry_over(workspace, prospective)
    _, review = journal.authenticated_review_records(transaction_dir, manifest)
    if not reviews.eligible_roots(
        workspace, review.current_roots, clock, prospective, manifest.drafts
    ):
        raise ReviewStaleError("pending evidence is no longer current")
    checkpoint()
    manifest = manifest.in_phase("accepted")
    journal.write_manifest(transaction_dir, manifest)
    try:
        resume_accepted_commit_locked(workspace, transaction_dir, manifest)
    except ReviewReopenedError as exc:
        if raw_files.raw_destination(workspace, manifest) is RawDestination.TAKEN:
            raise ReviewStaleError(f"pending review is stale because {exc}") from exc
        raise TransactionError(
            f"the raw source could not be stored, and the review is still pending: {exc}"
        ) from exc


def resume_accepted_commit_locked(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: Manifest,
) -> None:
    if manifest.phase not in {"accepted", "raw-persisted", "swapping"}:
        raise TransactionError(f"transaction decision cannot resume from phase: {manifest.phase}")
    identity, _review = journal.authenticated_review_records(transaction_dir, manifest)
    prospective, backup = journal.wiki_paths(transaction_dir)

    if manifest.phase == "accepted":
        try:
            raw_files.persist_raw_source(workspace, transaction_dir, manifest)
        except RawDestinationCompatibilityError as exc:
            reopen_review(transaction_dir, manifest)
            raise ReviewReopenedError(str(exc)) from exc
        manifest = manifest.in_phase("raw-persisted")
        journal.write_manifest(transaction_dir, manifest)
    else:
        raw_files.persist_raw_source(
            workspace,
            transaction_dir,
            manifest,
            require_existing=True,
        )
    reviews.verify_prospective(prospective, identity.prospective_digest)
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
        manifest = manifest.in_phase("swapping")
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
        manifest = manifest.in_phase("new-live")
        journal.write_manifest(transaction_dir, manifest)
        reviews.verify_prospective(workspace.wiki_dir, identity.prospective_digest)
        disk.sync_tree(backup)
        final_base = disk.materialized_tree_digest(backup, transaction_dir)
        if final_base != identity.base_wiki_digest:
            swap.restore_concurrent_backup(workspace, transaction_dir, backup)
            raise ConcurrentLiveEditError("live wiki changed during swap")
        swap.quarantine_backup_and_cleanup(
            workspace,
            transaction_dir,
            backup,
            identity.base_wiki_digest,
        )
    except ConcurrentLiveEditError as exc:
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
        swap.settle_failed_swap(workspace, transaction_dir, manifest.phase, identity, exc)


def _swap_has_not_begun(workspace: Workspace, prospective: Path, backup: Path) -> bool:
    """Whether the live wiki and the new one are both still where the commit found them."""
    return (
        path_is_dir(workspace.wiki_dir)
        and not path_is_symlink(workspace.wiki_dir)
        and path_is_dir(prospective)
        and not path_is_symlink(prospective)
        and not path_exists(backup)
        and not path_is_symlink(backup)
    )


def reopen_review(transaction_dir: Path, manifest: Manifest) -> None:
    """Make an accepted review pending again because its raw source cannot be stored.

    The raw source comes first, so nothing at all was written for the review, provided the
    one hard link to its payload is the payload itself. A pending review is inert, and
    whether it is stale is found out where it is used.
    """
    raw_files.require_authenticated_raw_payload_links(transaction_dir, manifest, expected_links=1)
    journal.write_manifest(transaction_dir, manifest.in_phase("prepared"))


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
