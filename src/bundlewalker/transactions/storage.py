# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Where journal entries live, how they get there, and how they leave.

An entry is staged in scratch storage and enters the journal complete, in one rename. When it
is finished it leaves the journal in one rename as well, and is deleted from scratch storage.
So no interruption leaves half of an entry in the journal.
"""

from __future__ import annotations

import os
import secrets
import stat
from contextlib import suppress
from pathlib import Path

from bundlewalker.errors import TransactionError
from bundlewalker.files import path_exists, path_is_dir, path_is_symlink, remove_tree
from bundlewalker.paths import is_os_metadata_name
from bundlewalker.transactions import disk, journal
from bundlewalker.workspace import PRIVATE_DIRECTORY, Workspace

# Scratch storage holds only disposable work: a review that is still being staged and
# finished transactions on their way to deletion. Nothing in it is ever authoritative.
_SCRATCH_NAME = "scratch"
STAGING_PREFIX = "staging-"
_RETIRED_PREFIX = "retired-"
RETIRED_BACKUP_PREFIX = ".retired-backup-"


def validate_transactions_root(workspace: Workspace, transactions_root: Path) -> None:
    if path_is_symlink(transactions_root) or not path_is_dir(transactions_root):
        raise TransactionError("transaction storage is not a regular directory")
    if not transactions_root.resolve(strict=False).is_relative_to(
        workspace.root.resolve(strict=False)
    ):
        raise TransactionError("transaction storage escapes workspace")


def transaction_directories(transactions_root: Path) -> list[Path]:
    """Return journal entries in stable order, skipping operating-system metadata files."""
    try:
        entries = sorted(transactions_root.iterdir(), key=lambda path: path.name)
    except OSError as exc:
        raise TransactionError("could not inspect transaction storage") from exc
    directories: list[Path] = []
    for entry in entries:
        if is_os_metadata_file(entry):
            continue
        if path_is_symlink(entry) or not path_is_dir(entry):
            raise TransactionError(f"invalid transaction entry: {entry.name}")
        directories.append(entry)
    return directories


def is_os_metadata_file(path: Path) -> bool:
    if not is_os_metadata_name(path.name):
        return False
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def moved_out_wiki(transaction_dir: Path) -> Path:
    """Return where the old wiki is while a swap goes on.

    Right before the entry is removed the backup gets another name, and is checked once more.
    """
    backup = transaction_dir / journal.BACKUP_NAME
    if not path_exists(transaction_dir):
        return backup
    try:
        renamed = sorted(
            path
            for path in transaction_dir.iterdir()
            if path.name.startswith(RETIRED_BACKUP_PREFIX)
        )
    except OSError as exc:
        raise TransactionError("could not inspect quarantined transaction backup") from exc
    if len(renamed) > 1 or (renamed and (path_exists(backup) or path_is_symlink(backup))):
        raise TransactionError("transaction has ambiguous backup topology")
    return renamed[0] if renamed else backup


def cleanup_transaction(workspace: Workspace, transaction_dir: Path) -> None:
    if path_is_dir(workspace.wiki_dir) and not path_is_symlink(workspace.wiki_dir):
        disk.sync_tree(workspace.wiki_dir)
    if path_is_dir(transaction_dir) and not path_is_symlink(transaction_dir):
        backup_candidates = [transaction_dir / journal.BACKUP_NAME]
        backup_candidates.extend(
            path
            for path in transaction_dir.iterdir()
            if path.name.startswith(RETIRED_BACKUP_PREFIX)
        )
        for backup in backup_candidates:
            if path_is_dir(backup) and not path_is_symlink(backup):
                disk.sync_tree(backup)
    retire_entry(workspace, transaction_dir)


def retire_entry(workspace: Workspace, transaction_dir: Path) -> None:
    """Retire a prepared proposal or a finished transaction whose trees are synced."""
    if path_is_dir(transaction_dir) and not path_is_symlink(transaction_dir):
        disk.sync_directory(transaction_dir)
        _retire_transaction_directory(workspace, transaction_dir)
    disk.sync_directory(transaction_dir.parent)


def _retire_transaction_directory(workspace: Workspace, transaction_dir: Path) -> None:
    """Take a finished transaction out of the journal in one rename, then delete it.

    Deleting a directory tree is not atomic. Removing an entry in place lets an interruption
    leave a half-deleted journal entry that recovery can no longer authenticate, so the entry
    first moves to scratch storage, where leftovers carry no meaning and are simply swept.
    """
    scratch_root = ensure_scratch_root(workspace)
    tombstone = scratch_root / f"{_RETIRED_PREFIX}{transaction_dir.name}-{secrets.token_hex(8)}"
    try:
        os.rename(transaction_dir, tombstone)
    except OSError as exc:
        raise TransactionError(f"could not retire transaction: {transaction_dir.name}") from exc
    # The rename must be durable before any content disappears; otherwise a power loss could
    # resurrect the journal entry with part of its files already gone.
    disk.sync_directory(transaction_dir.parent)
    disk.sync_drive(scratch_root)
    remove_scratch_entry(tombstone)


def publish_staged_transaction(staging_dir: Path, transaction_dir: Path) -> None:
    """Move a completely staged review into the journal with one atomic rename."""
    if path_exists(transaction_dir) or path_is_symlink(transaction_dir):
        raise TransactionError(f"transaction ID is already in use: {transaction_dir.name}")
    disk.sync_directory(staging_dir)
    try:
        os.rename(staging_dir, transaction_dir)
    except OSError as exc:
        raise TransactionError("could not publish the staged transaction") from exc
    disk.sync_directory(transaction_dir.parent)
    disk.sync_directory(staging_dir.parent)


def ensure_scratch_root(workspace: Workspace) -> Path:
    return ensure_private_directory(workspace, _SCRATCH_NAME)


def ensure_private_directory(workspace: Workspace, name: str) -> Path:
    """Return a directory next to the journal, created for its owner alone if it is missing."""
    private_root = workspace.root / PRIVATE_DIRECTORY
    directory = private_root / name
    if path_is_symlink(directory):
        raise TransactionError(f"transaction {name} path is a symlink: {directory}")
    try:
        if not path_exists(directory):
            directory.mkdir(mode=0o700)
            disk.sync_directory(private_root)
        elif not path_is_dir(directory):
            raise TransactionError(f"transaction {name} storage is not a regular directory")
    except OSError as exc:
        raise TransactionError(f"could not create transaction {name} storage") from exc
    return directory


def sweep_scratch(workspace: Workspace) -> None:
    """Delete what an interrupted staging or retirement left behind; never raises.

    Every writer creates and removes its scratch entries while it holds the workspace lock,
    so whatever the current lock holder finds here belongs to a process that no longer runs.
    """
    scratch_root = workspace.root / PRIVATE_DIRECTORY / _SCRATCH_NAME
    if path_is_symlink(scratch_root) or not path_is_dir(scratch_root):
        return
    with suppress(OSError):
        for entry in list(scratch_root.iterdir()):
            remove_scratch_entry(entry)


def remove_scratch_entry(path: Path) -> None:
    """Delete one disposable entry on a best-effort basis; the next sweep retries."""
    with suppress(OSError):
        if path_is_symlink(path) or not path_is_dir(path):
            path.unlink(missing_ok=True)
        else:
            remove_tree(path)


def ensure_transactions_root(workspace: Workspace) -> Path:
    root = workspace.root.resolve(strict=False)
    bundlewalker_root = workspace.root / PRIVATE_DIRECTORY
    transactions_root = workspace.root.joinpath(*journal.TRANSACTIONS_PATH.parts)
    for existing in (bundlewalker_root, transactions_root):
        if path_is_symlink(existing):
            raise TransactionError(f"transaction path is a symlink: {existing}")
    try:
        if not path_exists(bundlewalker_root):
            bundlewalker_root.mkdir()
            disk.sync_directory(workspace.root)
        elif not path_is_dir(bundlewalker_root):
            raise TransactionError("transaction parent is not a regular directory")
        if not path_exists(transactions_root):
            transactions_root.mkdir()
            disk.sync_directory(bundlewalker_root)
        elif not path_is_dir(transactions_root):
            raise TransactionError("transaction storage is not a regular directory")
    except OSError as exc:
        raise TransactionError("could not create transaction storage") from exc
    if not transactions_root.resolve(strict=False).is_relative_to(root):
        raise TransactionError("transaction storage escapes workspace")
    return transactions_root
