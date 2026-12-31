# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Present one durable proposal and route exact owner decisions to transactions."""

from collections.abc import Callable
from datetime import datetime
from functools import partial

from bundlewalker.application.contracts import MutationResult, PendingReviewSummary, ReviewResult
from bundlewalker.application.execution import WorkspaceContext
from bundlewalker.domain import ReviewStatus
from bundlewalker.errors import ReviewStaleError, TransactionError
from bundlewalker.transactions import (
    apply_pending_review,
    discard_pending_review,
    ensure_no_pending_review,
    get_pending_review,
)
from bundlewalker.workspace import Workspace


def summary(workspace: Workspace, clock: Callable[[], datetime]) -> PendingReviewSummary | None:
    review = get_pending_review(workspace, clock=clock)
    if review is None:
        return None
    return PendingReviewSummary(
        review_id=review.review_id,
        kind=review.kind,
        status=review.status,
        summary=review.summary,
    )


def _pending(workspace: Workspace, clock: Callable[[], datetime]) -> ReviewResult | None:
    review = get_pending_review(workspace, clock=clock)
    if review is None:
        return None
    return ReviewResult(
        review_id=review.review_id,
        kind=review.kind,
        status=review.status,
        summary=review.summary,
        diff=review.diff,
        changed_paths=review.changed_paths,
        created_at=review.created_at,
        resource_uri="bundlewalker://review/pending",
    )


async def pending(ctx: WorkspaceContext) -> ReviewResult | None:
    return await ctx.run(partial(_pending, ctx.workspace, ctx.dependencies.clock))


def handoff(
    workspace: Workspace,
    expected_id: str,
    clock: Callable[[], datetime],
    *,
    current_only: bool = False,
) -> ReviewResult:
    """Another owner session may have resolved or replaced the proposal after staging."""
    review = _pending(workspace, clock)
    if review is None or review.review_id != expected_id:
        raise TransactionError("pending review changed after preparation")
    if current_only and review.status is not ReviewStatus.PENDING:
        raise ReviewStaleError("review is stale")
    return review


def ensure_available(workspace: Workspace) -> None:
    ensure_no_pending_review(workspace)


async def apply(ctx: WorkspaceContext, review_id: str) -> MutationResult:
    await ctx.run(
        partial(apply_pending_review, ctx.workspace, review_id, clock=ctx.dependencies.clock)
    )
    return MutationResult(review_id=review_id, status="applied")


async def discard(ctx: WorkspaceContext, review_id: str) -> MutationResult:
    await ctx.run(partial(discard_pending_review, ctx.workspace, review_id))
    return MutationResult(review_id=review_id, status="discarded")
