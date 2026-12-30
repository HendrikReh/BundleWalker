# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import os
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath

from pydantic import ValidationError

from bundlewalker.agents.common import AgentDependencies, AgentModel
from bundlewalker.agents.query import (
    CaptureEvidence,
    run_query_agent,
    run_refresh_query_agent,
    validate_cited_answer,
)
from bundlewalker.changes import (
    ChangeValidationContext,
    render_draft,
    validate_change_set,
)
from bundlewalker.coordination import off_event_loop
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    CitedAnswer,
    ConceptType,
    DraftConcept,
    OkfDocument,
    ReviewKind,
)
from bundlewalker.errors import (
    AgentFailure,
    AgentRunError,
    ChangeSetError,
    OkfError,
    UsageError,
    WorkspaceError,
)
from bundlewalker.evidence import ResolvedCitation
from bundlewalker.okf.bundle import read_bundle_info, split_bundle_metadata
from bundlewalker.okf.citations import render_reference, with_references
from bundlewalker.okf.documents import document_digest
from bundlewalker.okf.equivalence import equivalent_content
from bundlewalker.okf.provenance import GENERATED_FIELD, recorded_generator
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.snapshot import consistent_tree
from bundlewalker.paths import SLUG_PATTERN, slugify
from bundlewalker.transactions import (
    PreparedTransaction,
    ensure_no_pending_review,
    prepare_transaction,
    recover_transactions,
)
from bundlewalker.workflows.context import (
    ModelRun,
    open_workspace_directory,
    prepare_model_run,
    safe_configured_parts,
    validate_repository_path,
)
from bundlewalker.workspace import Workspace

type QueryRunner = Callable[
    [AgentModel, AgentDependencies, str],
    Awaitable[tuple[CitedAnswer, frozenset[str]]],
]
type RefreshQueryRunner = Callable[
    [AgentModel, AgentDependencies, str, OkfDocument],
    Awaitable[tuple[CitedAnswer, frozenset[str]]],
]

_CANONICAL_SYNTHESIS_ID = re.compile(f"^syntheses/{SLUG_PATTERN}$")
_DEFAULT_SYNTHESIS_DESCRIPTION = "A saved answer to a knowledge query."


@dataclass(frozen=True, slots=True)
class AnsweredQuestion:
    answer: CitedAnswer
    read_ids: frozenset[str]
    current_only: bool = False
    resolutions: frozenset[ResolvedCitation] = field(
        default=frozenset(), compare=False, kw_only=True
    )
    partial_ids: frozenset[str] = field(default=frozenset(), kw_only=True)
    read_revisions: frozenset[tuple[str, str]] = field(
        default=frozenset(), compare=False, kw_only=True
    )
    markdown: str = field(default="", compare=False)
    """The answer as Markdown, from the pages that it was checked against."""


@dataclass(frozen=True, slots=True)
class AnsweredSynthesisRefresh:
    answer: CitedAnswer
    read_ids: frozenset[str]
    target: OkfDocument
    current_only: bool = False
    resolutions: frozenset[ResolvedCitation] = field(
        default=frozenset(), compare=False, kw_only=True
    )
    partial_ids: frozenset[str] = field(default=frozenset(), kw_only=True)
    read_revisions: frozenset[tuple[str, str]] = field(
        default=frozenset(), compare=False, kw_only=True
    )
    markdown: str = field(default="", compare=False)
    """The answer as Markdown, from the pages that it was checked against."""


@dataclass(frozen=True, slots=True)
class SynthesisAlreadyCurrent:
    concept_id: str


async def answer_question(
    workspace: Workspace,
    question: str,
    *,
    explicit_model: str | None,
    environment: Mapping[str, str] | None = None,
    current_only: bool = False,
    as_of: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
    runner: QueryRunner | None = None,
    capture_evidence: CaptureEvidence | None = None,
) -> AnsweredQuestion:
    """Recover interrupted persistence, then run and validate one cited query.

    Only the model call runs on the event loop. What reads the workspace before and after it
    runs on a worker thread.
    """

    def model_run() -> ModelRun:
        repository = _open_repository(workspace, question)
        with consistent_tree(repository.root):
            # An answer cites the wiki, so every document must be valid before a model is asked.
            repository.scan()
            prepared = prepare_model_run(workspace, repository, explicit_model, environment)
            return _with_view(prepared, current_only, as_of, clock)

    prepared = await off_event_loop(workspace, model_run)
    selected_runner = runner if runner is not None else run_query_agent
    answer, reported_reads = await selected_runner(prepared.model, prepared.dependencies, question)

    def answered() -> AnsweredQuestion:
        checked = _checked_answer(
            prepared,
            answer,
            reported_reads,
            current_only=current_only,
            now=clock() if clock and (current_only or capture_evidence is not None) else as_of,
            capture_evidence=capture_evidence,
        )
        return AnsweredQuestion(
            answer=answer,
            read_ids=checked.read_ids,
            partial_ids=checked.partial_ids,
            read_revisions=checked.read_revisions,
            resolutions=checked.resolutions,
            current_only=current_only,
            markdown=checked.markdown,
        )

    return await off_event_loop(workspace, answered)


async def answer_synthesis_refresh(
    workspace: Workspace,
    question: str,
    concept_id: str,
    *,
    explicit_model: str | None,
    environment: Mapping[str, str] | None = None,
    current_only: bool = False,
    as_of: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
    runner: RefreshQueryRunner | None = None,
    capture_evidence: CaptureEvidence | None = None,
) -> AnsweredSynthesisRefresh:
    """Recover, validate one refresh target, then run one cited revision query.

    Only the model call runs on the event loop. What reads the workspace before and after it
    runs on a worker thread.
    """

    def model_run() -> tuple[ModelRun, OkfDocument]:
        repository = _open_repository(workspace, question)
        with consistent_tree(repository.root):
            target = _load_refresh_target(repository, concept_id)
            ensure_no_pending_review(workspace)
            prepared = prepare_model_run(workspace, repository, explicit_model, environment)
            return _with_view(prepared, current_only, as_of, clock), target

    prepared, target = await off_event_loop(workspace, model_run)
    selected_runner = runner if runner is not None else run_refresh_query_agent
    answer, reported_reads = await selected_runner(
        prepared.model,
        prepared.dependencies,
        question,
        target,
    )

    def answered() -> AnsweredSynthesisRefresh:
        checked = _checked_answer(
            prepared,
            answer,
            reported_reads,
            refreshed=target.concept_id,
            now=clock() if clock and (current_only or capture_evidence is not None) else as_of,
            capture_evidence=capture_evidence,
            current_only=current_only,
        )
        return AnsweredSynthesisRefresh(
            answer=answer,
            read_ids=checked.read_ids,
            partial_ids=checked.partial_ids,
            read_revisions=checked.read_revisions,
            resolutions=checked.resolutions,
            target=target,
            current_only=current_only,
            markdown=checked.markdown,
        )

    return await off_event_loop(workspace, answered)


def _open_repository(workspace: Workspace, question: str) -> OkfRepository:
    recover_transactions(workspace)
    if not question.strip():
        raise UsageError("question must not be empty")
    validate_repository_path(workspace)
    return OkfRepository(workspace.wiki_dir)


def _with_view(
    prepared: ModelRun,
    current_only: bool,
    as_of: datetime | None,
    clock: Callable[[], datetime] | None,
) -> ModelRun:
    """Set which pages the tools of a run show, and the time that freshness is judged at."""
    prepared.dependencies.current_only = current_only
    if current_only:
        prepared.dependencies.clock = clock
        if clock is None and as_of is None:
            prepared.dependencies.clock = lambda: datetime.now(UTC)
    if as_of is not None:
        prepared.dependencies.as_of = as_of
    return prepared


@dataclass(frozen=True, slots=True)
class _CheckedAnswer:
    read_ids: frozenset[str]
    partial_ids: frozenset[str]
    read_revisions: frozenset[tuple[str, str]]
    resolutions: frozenset[ResolvedCitation]
    markdown: str


def _checked_answer(
    prepared: ModelRun,
    answer: CitedAnswer,
    reported_reads: frozenset[str],
    *,
    refreshed: str | None = None,
    current_only: bool,
    now: datetime | None,
    capture_evidence: CaptureEvidence | None,
) -> _CheckedAnswer:
    """Validate what a runner returned, and render it from the same reading of the wiki."""
    actual_reads = frozenset(prepared.dependencies.read_ids)
    if reported_reads != actual_reads:
        raise AgentRunError("query runner read history does not match the actual read ledger")
    complete = prepared.dependencies.complete_ids
    partial = actual_reads - complete
    resolutions = frozenset(prepared.dependencies.resolutions)
    supporting = frozenset(prepared.dependencies.supporting_revisions)
    documents = validate_cited_answer(
        answer,
        prepared.dependencies.repository,
        complete,
        partial_ids=partial,
        resolutions=resolutions,
        clock=prepared.dependencies.clock,
        read_revisions=frozenset(prepared.dependencies.read_revisions) | supporting,
        refreshed=refreshed,
        current_only=current_only,
        workspace=prepared.dependencies.retriever.workspace,
        now=now,
        capture_evidence=capture_evidence,
    )
    revisions = frozenset((key, documents[key].digest) for key in actual_reads if key in documents)
    return _CheckedAnswer(
        complete,
        partial,
        revisions | supporting,
        resolutions,
        render_cited_answer(answer, documents),
    )


def _current_roots(result: AnsweredQuestion | AnsweredSynthesisRefresh) -> tuple[str, ...]:
    return tuple(sorted(result.read_ids | result.partial_ids)) if result.current_only else ()


def _revalidate_answer(
    workspace: Workspace,
    repository: OkfRepository,
    result: AnsweredQuestion | AnsweredSynthesisRefresh,
    clock: Callable[[], datetime] | None,
    occurred_at: datetime | None,
) -> dict[str, OkfDocument]:
    """Use one eligibility and citation check for save, refresh and equivalent answers."""
    return validate_cited_answer(
        result.answer,
        repository,
        result.read_ids,
        partial_ids=result.partial_ids,
        read_revisions=result.read_revisions,
        resolutions=result.resolutions,
        refreshed=result.target.concept_id
        if isinstance(result, AnsweredSynthesisRefresh)
        else None,
        current_only=result.current_only,
        workspace=workspace,
        now=clock() if result.current_only and clock else occurred_at,
        clock=clock,
    )


def prepare_synthesis(
    workspace: Workspace,
    answered: AnsweredQuestion,
    *,
    clock: Callable[[], datetime] | None = None,
    occurred_at: datetime | None = None,
) -> PreparedTransaction:
    """Convert a validated answer into one reviewed Synthesis transaction."""
    recover_transactions(workspace)
    validate_repository_path(workspace)
    repository = OkfRepository(workspace.wiki_dir)
    documents = _revalidate_answer(workspace, repository, answered, clock, occurred_at)
    slug = _available_synthesis_slug(workspace, answered.answer.title)
    draft = DraftConcept(
        operation=ChangeOperation.CREATE,
        path=f"syntheses/{slug}",
        type=ConceptType.SYNTHESIS,
        title=answered.answer.title,
        description=_DEFAULT_SYNTHESIS_DESCRIPTION,
        tags=["synthesis"],
        body=answered.answer.body,
        citations=answered.answer.citations,
    )
    change_set = ChangeSet(
        summary=f"Saved synthesis: {answered.answer.title}",
        drafts=[draft],
    )
    context = ChangeValidationContext(
        mode="synthesis",
        repository=repository,
        readable_concepts=answered.read_ids,
        clock=clock,
        current_roots=_current_roots(answered),
        read_revisions=answered.read_revisions,
        resolutions=answered.resolutions,
    )
    validate_change_set(change_set, context, live_documents=documents)
    ensure_no_pending_review(workspace)
    return prepare_transaction(
        workspace,
        change_set,
        context,
        None,
        occurred_at or datetime.now(UTC),
        kind=ReviewKind.SYNTHESIS,
    )


def prepare_synthesis_refresh(
    workspace: Workspace,
    refresh: AnsweredSynthesisRefresh,
    *,
    clock: Callable[[], datetime] | None = None,
    occurred_at: datetime | None = None,
) -> PreparedTransaction | SynthesisAlreadyCurrent:
    """Build one reviewed in-place Synthesis replacement, or report a canonical no-op."""
    recover_transactions(workspace)
    validate_repository_path(workspace)
    repository = OkfRepository(workspace.wiki_dir)
    documents = _revalidate_answer(workspace, repository, refresh, clock, occurred_at)
    description = refresh.target.metadata.description
    draft = DraftConcept(
        operation=ChangeOperation.REPLACE,
        path=refresh.target.concept_id,
        type=ConceptType.SYNTHESIS,
        title=refresh.answer.title,
        description=(description if description is not None else _DEFAULT_SYNTHESIS_DESCRIPTION),
        tags=list(refresh.target.metadata.tags),
        body=refresh.answer.body,
        citations=refresh.answer.citations,
        base_digest=refresh.target.digest,
    )
    change_set = ChangeSet(
        summary=f"Refreshed synthesis: {refresh.answer.title}",
        drafts=[draft],
    )
    context = ChangeValidationContext(
        mode="synthesis",
        repository=repository,
        readable_concepts=refresh.read_ids,
        clock=clock,
        current_roots=_current_roots(refresh),
        read_revisions=refresh.read_revisions,
        resolutions=refresh.resolutions,
    )
    live_documents = validate_change_set(change_set, context, live_documents=documents)

    actual_occurred_at = occurred_at or datetime.now(UTC)
    comparison_time = refresh.target.metadata.timestamp or actual_occurred_at
    # The no-op question is whether the answer changes the page, not which release wrote it. A page
    # from before OKF provenance is compared in that earlier shape, and a page with a generation
    # record is compared under its recorded generator.
    canonical = render_draft(
        draft,
        context,
        occurred_at=comparison_time,
        live_documents=live_documents,
        generated_by=recorded_generator(refresh.target.metadata),
        legacy_shape=GENERATED_FIELD not in (refresh.target.metadata.model_extra or {}),
    )
    candidate = refresh.target.model_copy(
        update={
            "body": split_bundle_metadata(canonical)[1],
            "metadata": refresh.target.metadata.model_copy(
                update={"title": draft.title, "description": draft.description, "tags": draft.tags}
            ),
        }
    )
    if document_digest(canonical.encode("utf-8")) == refresh.target.digest or equivalent_content(
        refresh.target,
        candidate,
        bundle=read_bundle_info(repository.root),
        inventory=Inventory.for_concepts(repository.root, live_documents),
    ):
        _require_current_refresh_target(workspace, repository, refresh, clock, occurred_at)
        return SynthesisAlreadyCurrent(refresh.target.concept_id)
    ensure_no_pending_review(workspace)
    return prepare_transaction(
        workspace,
        change_set,
        context,
        None,
        actual_occurred_at,
        kind=ReviewKind.REFRESH,
    )


def render_cited_answer(answer: CitedAnswer, documents: Mapping[str, OkfDocument]) -> str:
    """Render an answer and its structured citations for terminal Markdown output."""
    references: list[str] = []
    for citation in sorted(answer.citations, key=lambda item: item.number):
        document = documents.get(citation.concept_id)
        if document is None:
            raise AgentRunError(
                f"query citation target does not exist: {citation.concept_id}",
                reason=AgentFailure.OUTPUT_REJECTED,
            )
        title = document.metadata.title or PurePosixPath(citation.concept_id).name
        references.append(render_reference(citation, title))
    return with_references(answer.body, references) + "\n"


def _available_synthesis_slug(workspace: Workspace, title: str) -> str:
    base = slugify(title, fallback="synthesis")
    wiki_parts = safe_configured_parts(workspace.config.wiki_dir, "configured wiki path")
    with open_workspace_directory(
        workspace,
        (*wiki_parts, "syntheses"),
        "synthesis category",
    ) as directory:
        try:
            occupied = {name.casefold() for name in os.listdir(directory)}
        except OSError as exc:
            raise WorkspaceError("could not inspect synthesis destinations") from exc

    suffix = 1
    while True:
        slug = base if suffix == 1 else f"{base}-{suffix}"
        if f"{slug}.md".casefold() not in occupied:
            return slug
        suffix += 1


def _load_refresh_target(repository: OkfRepository, concept_id: str) -> OkfDocument:
    if _CANONICAL_SYNTHESIS_ID.fullmatch(concept_id) is None:
        raise UsageError(
            "refresh target must be a canonical Synthesis concept ID "
            f"syntheses/<lowercase-ascii-slug>: {concept_id}"
        )
    target = repository.scan().get(concept_id)
    if target is None:
        raise UsageError(f"refresh target does not exist: {concept_id}")
    if target.metadata.type != ConceptType.SYNTHESIS.value:
        raise UsageError(f"refresh target is not a Synthesis: {concept_id}")
    _validate_refresh_target_metadata(target)
    return target


def _validate_refresh_target_metadata(target: OkfDocument) -> None:
    try:
        DraftConcept(
            operation=ChangeOperation.REPLACE,
            path=target.concept_id,
            type=ConceptType.SYNTHESIS,
            title="Refresh target",
            description=(
                target.metadata.description
                if target.metadata.description is not None
                else _DEFAULT_SYNTHESIS_DESCRIPTION
            ),
            tags=list(target.metadata.tags),
            body="Refresh target.",
            base_digest=target.digest,
        )
    except ValidationError:
        raise UsageError("refresh target metadata exceeds supported producer limits") from None


def _require_current_refresh_target(
    workspace: Workspace,
    repository: OkfRepository,
    refresh: AnsweredSynthesisRefresh,
    clock: Callable[[], datetime] | None,
    occurred_at: datetime | None,
) -> None:
    target = refresh.target
    try:
        documents = _revalidate_answer(workspace, repository, refresh, clock, occurred_at)
    except OkfError:
        documents = {}
    current = documents.get(target.concept_id)
    if current is None or current.digest != target.digest:
        raise ChangeSetError(f"replace target has a stale base digest: {target.concept_id}")
