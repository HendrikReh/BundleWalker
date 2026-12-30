# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any

from bundlewalker.agents.common import (
    AgentDependencies,
    AgentModel,
    counted,
    frame_untrusted_data,
    import_model_library,
    metadata_for_agent,
    read_prompt,
    workspace_context,
)
from bundlewalker.changes import require_unchanged_reads
from bundlewalker.coordination import off_event_loop
from bundlewalker.domain import (
    MAX_ANSWER_BODY_CHARACTERS,
    MAX_CITATIONS,
    MAX_TITLE_CHARACTERS,
    CitedAnswer,
    OkfDocument,
)
from bundlewalker.errors import AgentFailure, AgentRunError, UsageError
from bundlewalker.evidence import EvidenceView
from bundlewalker.okf.citations import MarkerProblem, read_citations
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.snapshot import consistent_tree
from bundlewalker.originals import consistent_originals
from bundlewalker.workspace import Workspace

if TYPE_CHECKING:
    # At run time the model library is reached through bundlewalker.agents.runtime, which
    # the functions below import when they are called: see that module.
    from pydantic_ai import Agent

_NOT_CONTIGUOUS = "query citation numbers must be contiguous starting at 1"
_BROKEN_LIMIT = {
    MarkerProblem.TOO_MANY: "query answer contains too many citation markers",
    MarkerProblem.TOO_MANY_DIGITS: "query citation number exceeds the supported digit limit",
    MarkerProblem.TOO_LARGE: "query citation number exceeds the supported value limit",
    MarkerProblem.ZERO: _NOT_CONTIGUOUS,
}


def create_query_agent(
    model: AgentModel,
    *,
    refresh: bool = False,
) -> Agent[AgentDependencies, CitedAnswer]:
    """Create the provider-neutral query agent with read-only knowledge tools."""
    from bundlewalker.agents.runtime import create_agent

    instructions = read_prompt("query.md")
    if refresh:
        instructions += "\n\n" + read_prompt("query-refresh.md")
    return create_agent(model, CitedAnswer, instructions)


async def run_query_agent(
    model: AgentModel,
    dependencies: AgentDependencies,
    question: str,
) -> tuple[CitedAnswer, frozenset[str]]:
    """Answer one question and verify citations against this run's read ledger."""
    return await _run_query_agent(model, dependencies, question, refresh_target=None)


async def run_refresh_query_agent(
    model: AgentModel,
    dependencies: AgentDependencies,
    question: str,
    refresh_target: OkfDocument,
) -> tuple[CitedAnswer, frozenset[str]]:
    """Revise one synthesis using explicit untrusted prior context and fresh citations."""
    return await _run_query_agent(
        model,
        dependencies,
        question,
        refresh_target=refresh_target,
    )


async def _run_query_agent(
    model: AgentModel,
    dependencies: AgentDependencies,
    question: str,
    *,
    refresh_target: OkfDocument | None,
) -> tuple[CitedAnswer, frozenset[str]]:
    if not question.strip():
        raise UsageError("question must not be empty")

    await import_model_library()
    from bundlewalker.agents.runtime import run_agent

    previous_reads = frozenset(dependencies.read_ids)
    agent = create_query_agent(model, refresh=refresh_target is not None)
    answer = await run_agent(
        agent,
        _framed_prompt(dependencies, question, refresh_target),
        dependencies,
        model=model,
        failure="query agent could not produce an answer",
    )
    run_reads = frozenset(dependencies.read_ids).difference(previous_reads)
    validate = partial(
        validate_cited_answer,
        answer,
        dependencies.repository,
        run_reads & dependencies.complete_ids,
        partial_ids=run_reads - dependencies.complete_ids,
        read_revisions=frozenset(dependencies.read_revisions | dependencies.supporting_revisions),
        current_only=dependencies.current_only,
        workspace=dependencies.retriever.workspace,
        now=dependencies.instant(),
        clock=dependencies.clock,
        refreshed=refresh_target.concept_id if refresh_target is not None else None,
    )
    if dependencies.retriever.workspace is None:
        await asyncio.to_thread(validate)
    else:
        await off_event_loop(dependencies.retriever.workspace, validate)
    return answer, frozenset(run_reads)


def _framed_prompt(
    dependencies: AgentDependencies,
    question: str,
    refresh_target: OkfDocument | None,
) -> str:
    """Frame the context of a run."""
    payload: dict[str, Any] = {
        **workspace_context(dependencies),
        "question": counted(question),
    }
    if refresh_target is None:
        return frame_untrusted_data(payload)
    try:
        payload["refresh_target"] = {
            "concept_id": refresh_target.concept_id,
            "metadata": metadata_for_agent(refresh_target.metadata),
            "body": counted(refresh_target.body),
        }
        return frame_untrusted_data(payload)
    except (TypeError, ValueError, RecursionError):
        error = AgentRunError(f"concept could not be serialized: {refresh_target.concept_id}")
    raise error


type CaptureEvidence = Callable[[EvidenceView, tuple[str, ...]], None]


def validate_cited_answer(
    answer: CitedAnswer,
    repository: OkfRepository,
    read_ids: frozenset[str],
    *,
    partial_ids: frozenset[str] = frozenset(),
    clock: Callable[[], datetime] | None = None,
    refreshed: str | None = None,
    read_revisions: frozenset[tuple[str, str]] = frozenset(),
    current_only: bool = False,
    workspace: Workspace | None = None,
    now: datetime | None = None,
    capture_evidence: CaptureEvidence | None = None,
) -> dict[str, OkfDocument]:
    """Reject an answer whose citations are malformed, lead nowhere or were not read.

    Partially read pages must remain current but cannot authorize a whole-page citation.
    ``refreshed`` is the synthesis that the answer revises. It cannot be a source of itself.

    Returns the documents that the answer was checked against, for a caller that goes on from
    the same reading of the wiki.
    """
    earliest = None
    with consistent_originals(), consistent_tree(repository.root):
        documents = _answer_documents(answer, repository, read_ids, refreshed)
        view = None
        if current_only:
            view = EvidenceView(repository.root, documents, now or datetime.now(UTC), workspace)
            for key in read_ids | partial_ids:
                decision = view.check(key)
                if decision.reason:
                    raise AgentRunError(
                        "query citation is not current", reason=AgentFailure.EVIDENCE_CHANGED
                    )
                if decision.expires and (earliest is None or decision.expires < earliest):
                    earliest = decision.expires
        require_unchanged_reads(read_revisions, documents.get)
        if capture_evidence is not None:
            if view is None:
                view = EvidenceView(repository.root, documents, now or datetime.now(UTC), workspace)
            capture_evidence(view, tuple(c.concept_id for c in answer.citations))
    if earliest is not None and clock is not None and clock() >= earliest:
        raise AgentRunError("query citation is not current", reason=AgentFailure.EVIDENCE_CHANGED)
    return documents


def _answer_documents(
    answer: CitedAnswer, repository: OkfRepository, read_ids: frozenset[str], refreshed: str | None
) -> dict[str, OkfDocument]:
    try:
        _require_supported_size(answer)
        _require_matching_markers(answer)
        return _require_read_targets(answer, repository, read_ids, refreshed)
    except AgentRunError as exc:
        error = AgentRunError(str(exc), reason=AgentFailure.OUTPUT_REJECTED)
    except (AttributeError, TypeError):
        # The model library checks the form of an answer. A runner of another kind may not.
        error = AgentRunError("query citations could not be checked")
    raise error


def _require_supported_size(answer: CitedAnswer) -> None:
    if len(answer.title) > MAX_TITLE_CHARACTERS or len(answer.body) > MAX_ANSWER_BODY_CHARACTERS:
        raise AgentRunError("query answer exceeds the supported output size")
    if len(answer.citations) > MAX_CITATIONS:
        raise AgentRunError("query answer contains too many structured citations")
    if not answer.title.strip():
        raise AgentRunError("query answer title must not be empty")
    if not answer.body.strip():
        raise AgentRunError("query answer body must not be empty")


def _require_matching_markers(answer: CitedAnswer) -> None:
    marker_numbers = _marker_numbers(answer)
    if not marker_numbers and not answer.citations:
        raise AgentRunError("query answer must include at least one citation")

    citation_numbers: set[int] = set()
    for citation in answer.citations:
        if citation.start_line is not None or citation.end_line is not None:
            raise AgentRunError("query answer citations cannot include raw line spans")
        if citation.number > MAX_CITATIONS:
            raise AgentRunError("query citation number exceeds the supported limit")
        if citation.number in citation_numbers:
            raise AgentRunError("query citation markers do not match structured citations")
        citation_numbers.add(citation.number)
    if marker_numbers != citation_numbers:
        raise AgentRunError("query citation markers do not match structured citations")


def _require_read_targets(
    answer: CitedAnswer,
    repository: OkfRepository,
    read_ids: frozenset[str],
    refreshed: str | None,
) -> dict[str, OkfDocument]:
    documents = repository.scan()
    for citation in answer.citations:
        if citation.concept_id == refreshed:
            raise AgentRunError(f"refreshed synthesis cannot cite itself: {refreshed}")
        if citation.concept_id not in documents:
            raise AgentRunError(f"query citation target does not exist: {citation.concept_id}")
        if citation.concept_id not in read_ids:
            raise AgentRunError(f"query citation target was not read: {citation.concept_id}")
    return documents


def _marker_numbers(answer: CitedAnswer) -> set[int]:
    """Return the numbers that the markers of an answer use: 1, 2, 3 in the order of first use.

    The first marker that breaks a rule decides the error, whichever rule it is.
    """
    cited = {citation.number for citation in answer.citations}
    scan = read_citations(answer.body).markers(cited)
    marker_numbers: set[int] = set()
    for number in scan.numbers:
        if number in marker_numbers:
            continue
        if number != len(marker_numbers) + 1:
            raise AgentRunError(_NOT_CONTIGUOUS)
        marker_numbers.add(number)
    if scan.problem is not None:
        raise AgentRunError(_BROKEN_LIMIT[scan.problem])
    return marker_numbers
