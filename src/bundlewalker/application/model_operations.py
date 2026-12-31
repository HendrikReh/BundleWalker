# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Typed model-backed operations. Only explicit preparations hand off a review."""

from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Literal

from bundlewalker.application import knowledge, reviews
from bundlewalker.application.contracts import (
    MAX_QUESTION_CHARACTERS,
    AnswerResult,
    IngestionResult,
    InlineSource,
    LintResult,
    RefreshResult,
    SynthesisResult,
)
from bundlewalker.application.errors import ApplicationError, ApplicationErrorCode
from bundlewalker.application.execution import WorkspaceContext
from bundlewalker.coordination import off_event_loop
from bundlewalker.evidence import EvidenceView
from bundlewalker.transactions import recover_transactions
from bundlewalker.workflows import ask as ask_workflow
from bundlewalker.workflows import ingest as ingest_workflow
from bundlewalker.workflows import lint as lint_workflow
from bundlewalker.workspace import RawSource, Workspace, load_inline_source


def _validate_question(question: str) -> None:
    if len(question) > MAX_QUESTION_CHARACTERS:
        raise ApplicationError(
            ApplicationErrorCode.INVALID_INPUT,
            "question exceeds the supported limit",
        )


def _capture(ctx: WorkspaceContext) -> Callable[[EvidenceView, tuple[str, ...]], None] | None:
    sink = ctx.dependencies.answer_evidence
    if sink is None:
        return None

    def capture(view: EvidenceView, ids: tuple[str, ...]) -> None:
        sink(knowledge.describe_evidence(view, ids))

    return capture


async def _answer(
    ctx: WorkspaceContext,
    question: str,
    explicit_model: str | None,
    current_only: bool,
    occurred_at: datetime,
) -> ask_workflow.AnsweredQuestion:
    return await ask_workflow.answer_question(
        ctx.workspace,
        question,
        explicit_model=explicit_model,
        current_only=current_only,
        as_of=occurred_at,
        clock=ctx.dependencies.clock,
        environment=ctx.dependencies.environment,
        runner=ctx.dependencies.query_runner,
        capture_evidence=_capture(ctx),
    )


async def ask(
    ctx: WorkspaceContext, question: str, *, explicit_model: str | None, current_only: bool = False
) -> AnswerResult:
    _validate_question(question)
    async with ctx.operation():
        occurred_at = ctx.dependencies.clock()
        answered = await _answer(ctx, question, explicit_model, current_only, occurred_at)
        return AnswerResult(answer=answered.answer, markdown=answered.markdown)


async def lint(
    ctx: WorkspaceContext,
    *,
    semantic: bool,
    explicit_model: str | None,
    profile: Literal["workspace", "okf"] = "workspace",
) -> LintResult:
    async with ctx.operation():
        result = await lint_workflow.run_lint(
            ctx.workspace,
            semantic=semantic,
            explicit_model=explicit_model,
            environment=ctx.dependencies.environment,
            runner=ctx.dependencies.semantic_lint_runner,
            profile=profile,
        )
        return LintResult(
            findings=result.findings,
            deterministic_has_errors=result.deterministic_has_errors,
        )


async def prepare_file_ingestion(
    ctx: WorkspaceContext,
    source_path: Path,
    *,
    explicit_model: str | None,
) -> IngestionResult:
    async with ctx.operation():
        outcome = await ingest_workflow.prepare_ingestion(
            ctx.workspace,
            source_path,
            explicit_model=explicit_model,
            environment=ctx.dependencies.environment,
            runner=ctx.dependencies.ingestion_runner,
            occurred_at=ctx.dependencies.clock(),
        )
        return await off_event_loop(
            ctx.workspace,
            partial(_ingestion_result, ctx.workspace, outcome, ctx.dependencies.clock),
        )


async def prepare_ingestion(
    ctx: WorkspaceContext,
    source: InlineSource,
    *,
    explicit_model: str | None,
) -> IngestionResult:

    def load() -> RawSource:
        recover_transactions(ctx.workspace)
        return load_inline_source(source.source_name, source.content, ctx.workspace)

    async with ctx.operation():
        raw_source = await off_event_loop(ctx.workspace, load)
        outcome = await ingest_workflow.prepare_raw_ingestion(
            ctx.workspace,
            raw_source,
            explicit_model=explicit_model,
            environment=ctx.dependencies.environment,
            runner=ctx.dependencies.ingestion_runner,
            occurred_at=ctx.dependencies.clock(),
        )
        return await off_event_loop(
            ctx.workspace,
            partial(_ingestion_result, ctx.workspace, outcome, ctx.dependencies.clock),
        )


async def prepare_synthesis(
    ctx: WorkspaceContext,
    question: str,
    *,
    explicit_model: str | None,
    current_only: bool = False,
) -> SynthesisResult:
    _validate_question(question)
    async with ctx.operation():
        occurred_at = ctx.dependencies.clock()
        await off_event_loop(
            ctx.workspace,
            partial(reviews.ensure_available, ctx.workspace),
        )
        answered = await _answer(ctx, question, explicit_model, current_only, occurred_at)

        def prepare() -> SynthesisResult:
            prepared = ask_workflow.prepare_synthesis(
                ctx.workspace,
                answered,
                clock=ctx.dependencies.clock,
                occurred_at=ctx.dependencies.clock() if current_only else occurred_at,
            )
            review = reviews.handoff(
                ctx.workspace,
                prepared.transaction_id,
                ctx.dependencies.clock,
                current_only=current_only,
            )
            return SynthesisResult(
                answer=AnswerResult(answer=answered.answer, markdown=answered.markdown),
                review=review,
            )

        return await off_event_loop(ctx.workspace, prepare)


async def prepare_refresh(
    ctx: WorkspaceContext,
    instruction: str,
    concept_id: str,
    *,
    explicit_model: str | None,
    current_only: bool = False,
) -> RefreshResult:
    if not instruction.strip():
        raise ApplicationError(
            ApplicationErrorCode.INVALID_INPUT,
            "question must not be empty",
        )
    if len(instruction) > MAX_QUESTION_CHARACTERS:
        raise ApplicationError(
            ApplicationErrorCode.INVALID_INPUT,
            "refresh instruction exceeds the supported limit",
        )
    async with ctx.operation():
        occurred_at = ctx.dependencies.clock()
        refreshed = await ask_workflow.answer_synthesis_refresh(
            ctx.workspace,
            instruction,
            concept_id,
            explicit_model=explicit_model,
            current_only=current_only,
            as_of=occurred_at,
            clock=ctx.dependencies.clock,
            environment=ctx.dependencies.environment,
            runner=ctx.dependencies.refresh_runner,
            capture_evidence=_capture(ctx),
        )

        def prepare() -> RefreshResult:
            answer = AnswerResult(answer=refreshed.answer, markdown=refreshed.markdown)
            outcome = ask_workflow.prepare_synthesis_refresh(
                ctx.workspace,
                refreshed,
                clock=ctx.dependencies.clock,
                occurred_at=ctx.dependencies.clock() if current_only else occurred_at,
            )
            if isinstance(outcome, ask_workflow.SynthesisAlreadyCurrent):
                return RefreshResult(
                    status="current",
                    concept_id=outcome.concept_id,
                    answer=answer,
                    review=None,
                )
            return RefreshResult(
                status="pending",
                concept_id=refreshed.target.concept_id,
                answer=answer,
                review=reviews.handoff(
                    ctx.workspace,
                    outcome.transaction_id,
                    ctx.dependencies.clock,
                    current_only=current_only,
                ),
            )

        return await off_event_loop(ctx.workspace, prepare)


def _ingestion_result(
    workspace: Workspace,
    outcome: ingest_workflow.IngestionOutcome,
    clock: Callable[[], datetime],
) -> IngestionResult:
    if isinstance(outcome, ingest_workflow.DuplicateIngestion):
        return IngestionResult(status="duplicate", review=None)
    return IngestionResult(
        status="pending",
        review=reviews.handoff(workspace, outcome.transaction.transaction_id, clock),
    )
