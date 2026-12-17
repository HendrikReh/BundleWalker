# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Settling a swap of the old wiki for the new one, whichever tree has moved already."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import NoReturn

from bundlewalker.errors import TransactionError
from bundlewalker.transactions import disk, journal, live_wiki, storage
from bundlewalker.transactions.journal import Identity
from bundlewalker.transactions.plan import Phase, Refusal, Step, Tree, Trees, plan_swap
from bundlewalker.workspace import Workspace


class ConcurrentLiveEditError(Exception):
    pass


def observe_trees(workspace: Workspace, transaction_dir: Path, identity: Identity) -> Trees:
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


def settle_swap(workspace: Workspace, transaction_dir: Path, plan: Step | Refusal) -> None:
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


def restore_concurrent_backup(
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


def quarantine_backup_and_cleanup(
    workspace: Workspace,
    transaction_dir: Path,
    backup: Path,
    expected_digest: str,
) -> None:
    quarantine = transaction_dir / f"{storage.RETIRED_BACKUP_PREFIX}{uuid.uuid4().hex}"
    live_wiki.rename_workspace_entry(workspace, backup, quarantine)
    disk.sync_tree(quarantine)
    if disk.materialized_tree_digest(quarantine, transaction_dir) != expected_digest:
        restore_concurrent_backup(workspace, transaction_dir, quarantine)
        raise ConcurrentLiveEditError("live wiki changed during swap")
    storage.cleanup_transaction(workspace, transaction_dir)


def settle_failed_swap(
    workspace: Workspace,
    transaction_dir: Path,
    phase: Phase,
    identity: Identity,
    cause: OSError | TransactionError,
) -> NoReturn:
    """Leave a whole wiki behind after a commit failed in the middle, and report the failure.

    Either wiki may be the one that is left, so the report says which.
    """
    try:
        trees = observe_trees(workspace, transaction_dir, identity)
        plan = plan_swap(phase, trees)
        settle_swap(workspace, transaction_dir, plan)
    except TransactionError as recovery_error:
        raise TransactionError(
            f"transaction commit failed ({cause}) and recovery was unsuccessful: {recovery_error}"
        ) from cause
    if plan is Step.MOVE_NEW_IN or (plan is Step.CLEAN_UP and trees.live is Tree.NEW):
        raise TransactionError(
            f"the change is applied, but a step of the apply failed: {cause}"
        ) from cause
    raise TransactionError(
        f"the apply failed and was undone; prepare the change again: {cause}"
    ) from cause
