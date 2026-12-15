# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from importlib import resources
from typing import TYPE_CHECKING, Any

from bundlewalker.agents.common import (
    AgentDependencies,
    AgentModel,
    frame_untrusted_data,
    import_model_library,
    metadata_for_agent,
)
from bundlewalker.domain import (
    MAX_ANSWER_BODY_CHARACTERS,
    MAX_CITATIONS,
    MAX_TITLE_CHARACTERS,
    CitedAnswer,
    OkfDocument,
)
from bundlewalker.errors import AgentFailure, AgentRunError, UsageError
from bundlewalker.okf.citations import MarkerProblem, read_citations
from bundlewalker.okf.repository import OkfRepository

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

    instructions = _read_prompt("query.md")
    if refresh:
        instructions += "\n\n" + _read_prompt("query-refresh.md")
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
    failure = "query agent could not produce an answer"
    agent = create_query_agent(model, refresh=refresh_target is not None)
    prompt = _framed_prompt(dependencies, question, refresh_target)
    if prompt is None:
        raise AgentRunError(failure)
    answer = await run_agent(agent, prompt, dependencies, model=model, failure=failure)
    run_reads = frozenset(dependencies.read_ids).difference(previous_reads)
    if refresh_target is not None:
        _validate_no_refresh_self_citation(answer, refresh_target.concept_id)
    validate_cited_answer(answer, dependencies.repository, run_reads)
    return answer, frozenset(run_reads)


def _framed_prompt(
    dependencies: AgentDependencies,
    question: str,
    refresh_target: OkfDocument | None,
) -> str | None:
    """Frame the run's context, or return ``None`` when it cannot be serialized."""
    try:
        payload: dict[str, Any] = {
            "workspace_conventions": {
                "character_count": len(dependencies.conventions),
                "content": dependencies.conventions,
            },
            "root_index": {
                "character_count": len(dependencies.root_index),
                "content": dependencies.root_index,
            },
            "question": {
                "character_count": len(question),
                "content": question,
            },
        }
        if refresh_target is not None:
            payload["refresh_target"] = {
                "concept_id": refresh_target.concept_id,
                "metadata": metadata_for_agent(refresh_target.metadata),
                "body": {
                    "character_count": len(refresh_target.body),
                    "content": refresh_target.body,
                },
            }
        return frame_untrusted_data(payload)
    except Exception:
        return None


def _read_prompt(name: str) -> str:
    return resources.files("bundlewalker.agents.prompts").joinpath(name).read_text(encoding="utf-8")


def _validate_no_refresh_self_citation(answer: CitedAnswer, concept_id: str) -> None:
    if any(citation.concept_id == concept_id for citation in answer.citations):
        raise AgentRunError(
            f"refreshed synthesis cannot cite itself: {concept_id}",
            reason=AgentFailure.OUTPUT_REJECTED,
        )


def validate_cited_answer(
    answer: CitedAnswer,
    repository: OkfRepository,
    read_ids: frozenset[str],
) -> None:
    """Reject malformed, nonexistent, or unread concept citations."""
    error: AgentRunError | None = None
    try:
        _validate_cited_answer(answer, repository, read_ids)
    except AgentRunError as exc:
        error = AgentRunError(str(exc), reason=AgentFailure.OUTPUT_REJECTED)
    except Exception:
        error = AgentRunError("query citations could not be checked")
    if error is not None:
        raise error


def _validate_cited_answer(
    answer: CitedAnswer,
    repository: OkfRepository,
    read_ids: frozenset[str],
) -> None:
    if len(answer.title) > MAX_TITLE_CHARACTERS or len(answer.body) > MAX_ANSWER_BODY_CHARACTERS:
        raise AgentRunError("query answer exceeds the supported output size")
    if len(answer.citations) > MAX_CITATIONS:
        raise AgentRunError("query answer contains too many structured citations")
    if not answer.title.strip():
        raise AgentRunError("query answer title must not be empty")
    if not answer.body.strip():
        raise AgentRunError("query answer body must not be empty")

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

    documents = repository.scan()
    for citation in answer.citations:
        if citation.concept_id not in documents:
            raise AgentRunError(f"query citation target does not exist: {citation.concept_id}")
        if citation.concept_id not in read_ids:
            raise AgentRunError(f"query citation target was not read: {citation.concept_id}")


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
