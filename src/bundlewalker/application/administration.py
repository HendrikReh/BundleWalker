# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Workspace selection and status. Owner recovery tools live in lifecycle."""

from collections import Counter
from contextlib import suppress
from pathlib import Path

from bundlewalker.application import managed, reviews
from bundlewalker.application.contracts import WorkspaceStatus
from bundlewalker.application.execution import WorkspaceContext
from bundlewalker.errors import WorkspaceError
from bundlewalker.okf.cache import DerivedCache, derived_limit
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.snapshot import Snapshot
from bundlewalker.workspace import Workspace, discover_workspace, initialize_workspace

__all__ = ["Workspace", "discover_workspace", "initialize_workspace", "status", "web_target"]


def web_target(target: Path | Workspace | None) -> Workspace | None:
    """Keep an exact bookmark binding. Only implicit discovery may open the manager."""
    if isinstance(target, Workspace):
        return target
    try:
        return discover_workspace(target)
    except WorkspaceError:
        if target is not None:
            raise
        return None


type _Counts = tuple[tuple[str, int], ...]
_COUNTS = DerivedCache[bytes, _Counts]()


def _inventory(ws: Workspace, snapshot: Snapshot) -> tuple[dict[str, int], int]:
    """Reuse only aggregate type counts. Links and ambiguous names require full discovery."""
    if snapshot.lookup is None:
        counts = Counter(doc.metadata.type for doc in snapshot.documents.values())
        return dict(sorted(counts.items())), len(snapshot.skipped)
    key = managed.revision_scope(ws, "counts", snapshot.revisions)
    with suppress(MemoryError):
        cached = _COUNTS.get(key)
        if cached is not None:
            return dict(cached), 0
    bundle = OkfRepository(snapshot.root).scan_readable()
    counts = Counter(doc.metadata.type for doc in bundle.documents.values())
    items = tuple(sorted(counts.items()))
    if not bundle.skipped:
        with suppress(MemoryError):
            _COUNTS.put(key, items, 512 + sum(256 + 4 * len(k) for k, _ in items))
    return dict(items), len(bundle.skipped)


async def status(ctx: WorkspaceContext) -> WorkspaceStatus:
    def read(snapshot: Snapshot) -> WorkspaceStatus:
        counts, skipped = _inventory(ctx.workspace, snapshot)
        pending = reviews.summary(ctx.workspace, ctx.dependencies.clock)
        return WorkspaceStatus(
            display_name=ctx.workspace.root.name,
            config_version=ctx.workspace.config.version,
            concept_counts=counts,
            pending_review=pending,
            invalid_documents=skipped,
        )

    return await ctx.browse(read, point=derived_limit() > 0)
