# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Managed bundle reads with checked originals and isolated legacy snapshots."""

from typing import BinaryIO

from bundlewalker.application import exchange, explorer
from bundlewalker.application.errors import public_errors
from bundlewalker.application.execution import WorkspaceContext
from bundlewalker.coordination import off_event_loop
from bundlewalker.transactions import recover_transactions


async def export_archive(ctx: WorkspaceContext, output: BinaryIO) -> None:
    def write() -> None:
        recover_transactions(ctx.workspace)
        exchange.write_archive(ctx.workspace, output)

    async with ctx.operation():
        with public_errors("Cannot export wiki."):
            await off_event_loop(ctx.workspace, write, drain_on_cancel=True)


async def export_bundle(ctx: WorkspaceContext) -> str:
    return await ctx.locked_read(lambda ws: exchange.export(ws.wiki_dir))


async def explore_bundle(ctx: WorkspaceContext) -> explorer.BundleView:
    return await ctx.locked_read(
        lambda ws: explorer.explore(ws.wiki_dir, workspace=ws, as_of=ctx.dependencies.clock())
    )


async def read_passage(
    ctx: WorkspaceContext, concept_id: str, digest: str, start: int, end: int | None
) -> explorer.Passage:
    return await ctx.locked_read(lambda ws: explorer.passage(ws, concept_id, digest, start, end))
