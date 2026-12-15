# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""The wiki directory of a workspace: checking where it is, and moving trees in and out."""

from __future__ import annotations

import os
import stat
from collections.abc import Sequence
from contextlib import ExitStack
from pathlib import Path

from bundlewalker.coordination import open_workspace_directory
from bundlewalker.errors import TransactionError
from bundlewalker.paths import relative_parts
from bundlewalker.transactions import disk
from bundlewalker.workspace import Workspace


def _configured_wiki_parts(workspace: Workspace) -> tuple[str, ...]:
    parts = relative_parts(workspace.config.wiki_dir)
    if parts is None:
        raise TransactionError("configured wiki path is not workspace-relative")
    return parts


def validate_configured_wiki(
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


def rename_workspace_entry(workspace: Workspace, source: Path, target: Path) -> None:
    rename_workspace_entries(workspace, ((source, target),))


def rename_workspace_entries(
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


def workspace_relative(workspace: Workspace, path: Path) -> str:
    try:
        return path.relative_to(workspace.root).as_posix()
    except ValueError as exc:
        raise TransactionError("transaction path is outside workspace") from exc
