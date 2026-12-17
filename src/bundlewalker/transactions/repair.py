# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Setting aside what recovery refuses, when the user asks for it."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from bundlewalker.coordination import workspace_lock
from bundlewalker.errors import TransactionError
from bundlewalker.files import path_exists, path_is_dir, path_is_symlink
from bundlewalker.transactions import disk, journal, live_wiki, recovery, storage
from bundlewalker.workspace import PRIVATE_DIRECTORY, Workspace

# Quarantine storage keeps what an explicit repair set aside. BundleWalker never deletes it.
_QUARANTINE_PATH = PurePosixPath(PRIVATE_DIRECTORY, "quarantine")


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
    transactions_root = workspace.root.joinpath(*journal.TRANSACTIONS_PATH.parts)
    if not path_exists(transactions_root) and not path_is_symlink(transactions_root):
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
        if path_is_symlink(entry) or not path_is_dir(entry):
            unrecoverable.append((entry, "entry is not a transaction directory"))
            continue
        try:
            pending_review_id = recovery.recover_transaction_entry(workspace, entry)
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
        if path_is_symlink(entry) or not path_is_dir(entry):
            continue
        try:
            names = sorted(path.name for path in entry.iterdir())
        except OSError as exc:
            raise TransactionError(f"could not inspect transaction entry: {entry.name}") from exc
        for name in names:
            if name != journal.BACKUP_NAME and not name.startswith(storage.RETIRED_BACKUP_PREFIX):
                continue
            candidate = entry / name
            if path_is_dir(candidate) and not path_is_symlink(candidate):
                candidates.append(candidate)
    if len(candidates) != 1:
        raise TransactionError(
            "repair refused: the live wiki directory is missing and "
            f"{len(candidates)} displaced wiki trees were found where exactly one is required; "
            "restore the wiki directory before repairing"
        )
    return candidates[0]


def _ensure_quarantine_root(workspace: Workspace) -> Path:
    private_root = workspace.root / PRIVATE_DIRECTORY
    quarantine_root = workspace.root.joinpath(*_QUARANTINE_PATH.parts)
    if path_is_symlink(quarantine_root):
        raise TransactionError(f"transaction quarantine path is a symlink: {quarantine_root}")
    try:
        if not path_exists(quarantine_root):
            quarantine_root.mkdir(mode=0o700)
            disk.sync_directory(private_root)
        elif not path_is_dir(quarantine_root):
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
    while path_exists(destination) or path_is_symlink(destination):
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
