# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Authenticated Ask and lint API coverage."""

from collections.abc import Awaitable, Callable

import pytest
from httpx2 import Response

from bundlewalker.agents.common import AgentDependencies
from bundlewalker.agents.query import AgentModel as QueryAgentModel
from bundlewalker.agents.semantic_lint import AgentModel as LintAgentModel
from bundlewalker.application import (
    MAX_QUESTION_CHARACTERS,
    ApplicationDependencies,
    WorkspaceApplication,
)
from bundlewalker.application.contracts import AnswerResult, LintResult
from bundlewalker.domain import (
    Citation,
    CitedAnswer,
    FindingOrigin,
    LintFinding,
    OkfMetadata,
    Severity,
)
from bundlewalker.errors import AgentFailure, AgentRunError
from bundlewalker.okf.documents import render_document
from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis
from tests.interfaces.web.conftest import AuthenticatedWebClient


def _prepare_pending_review(application: WorkspaceApplication) -> str:
    prepared = prepare_synthesis(
        application.workspace,
        AnsweredQuestion(
            answer=CitedAnswer(
                title="Existing proposal",
                body="Agents can use tools [1].",
                citations=[Citation(number=1, concept_id="topics/agents")],
            ),
            read_ids=frozenset({"topics/agents"}),
        ),
    )
    return prepared.transaction_id


async def test_ask_returns_cited_markdown_once_without_changing_review(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    runner_calls: list[tuple[str, str]] = []
    facade_calls: list[tuple[str, str | None]] = []

    async def runner(
        model: QueryAgentModel,
        dependencies: AgentDependencies,
        question: str,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        runner_calls.append((str(model), question))
        dependencies.read_ids.add("topics/agents")
        return (
            CitedAnswer(
                title="Agent tools",
                body="# Answer\n\nAgents can use tools [1].\n",
                citations=[Citation(number=1, concept_id="topics/agents")],
            ),
            frozenset({"topics/agents"}),
        )

    application.dependencies = ApplicationDependencies(environment={}, query_runner=runner)
    original_ask = application.ask

    async def recording_ask(
        question: str,
        *,
        explicit_model: str | None,
        current_only: bool = False,
    ) -> AnswerResult:
        assert not current_only
        facade_calls.append((question, explicit_model))
        return await original_ask(question, explicit_model=explicit_model)

    application.ask = recording_ask  # type: ignore[method-assign]
    expected_review_id = _prepare_pending_review(application)
    before = await application.get_pending_review()
    assert before is not None
    assert before.review_id == expected_review_id

    response = authenticated_client.post_json(
        "/api/v1/ask",
        {"question": "What do agents use?", "model": "test:model"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "title": "Agent tools",
        "markdown": (
            "# Answer\n\nAgents can use tools [1].\n\n"
            "# Citations\n\n[1] [Agents](/topics/agents.md)\n"
        ),
        "citations": [{"number": 1, "concept_id": "topics/agents"}],
    }
    assert facade_calls == [("What do agents use?", "test:model")]
    assert runner_calls == [("test:model", "What do agents use?")]
    assert await application.get_pending_review() == before


async def test_ask_contract_rejects_invalid_questions_before_facade_dispatch(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    calls = 0
    original_ask = application.ask

    async def recording_ask(
        question: str,
        *,
        explicit_model: str | None,
    ) -> AnswerResult:
        nonlocal calls
        calls += 1
        return await original_ask(question, explicit_model=explicit_model)

    application.ask = recording_ask  # type: ignore[method-assign]

    responses = (
        authenticated_client.post_json("/api/v1/ask", {"question": ""}),
        authenticated_client.post_json(
            "/api/v1/ask",
            {"question": "q" * (MAX_QUESTION_CHARACTERS + 1)},
        ),
        authenticated_client.post_json(
            "/api/v1/ask",
            {"question": "Question?", "unexpected": True},
        ),
    )

    assert calls == 0
    assert all(response.status_code == 422 for response in responses)
    assert all(response.json()["error"]["code"] == "invalid_input" for response in responses)


@pytest.mark.parametrize(
    ("reason", "message", "retryable"),
    [
        (
            AgentFailure.RATE_LIMITED,
            "the model provider is limiting requests; try again later",
            True,
        ),
        (
            AgentFailure.CREDENTIALS_REJECTED,
            "the model provider rejected the credentials or denied access to the model",
            False,
        ),
    ],
)
async def test_a_failed_model_call_reports_its_kind_and_whether_to_retry(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
    reason: AgentFailure,
    message: str,
    retryable: bool,
) -> None:
    async def failing_runner(
        _model: QueryAgentModel,
        _dependencies: AgentDependencies,
        _question: str,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        from bundlewalker.agents.budget import report_usage

        report_usage(requests=1, tools=0)
        raise AgentRunError("provider said private-token", reason=reason)

    application.dependencies = ApplicationDependencies(
        environment={},
        query_runner=failing_runner,
    )

    response = authenticated_client.post_json(
        "/api/v1/ask",
        {"question": "What do agents use?", "model": "test:model"},
    )

    assert response.status_code == 502
    assert response.headers["X-BundleWalker-Usage"] == "requests=1, tools=0"
    assert "X-BundleWalker-Usage" not in authenticated_client.get("/api/v1/review").headers
    assert response.json()["error"] == {
        "code": "model_failed",
        "message": message,
        "retryable": retryable,
        "review_id": None,
        "diagnostic_id": None,
    }


async def test_deterministic_lint_runs_once_and_remains_read_only(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    facade_calls: list[tuple[bool, str | None]] = []
    original_lint = application.lint

    async def recording_lint(
        *,
        semantic: bool,
        explicit_model: str | None,
    ) -> LintResult:
        facade_calls.append((semantic, explicit_model))
        return await original_lint(semantic=semantic, explicit_model=explicit_model)

    application.lint = recording_lint  # type: ignore[method-assign]
    expected_review_id = _prepare_pending_review(application)
    before = await application.get_pending_review()
    assert before is not None
    assert before.review_id == expected_review_id

    response = authenticated_client.post_json("/api/v1/lint", {"semantic": False})

    assert response.status_code == 200
    body = response.json()
    assert facade_calls == [(False, None)]
    assert body["deterministic_has_errors"] is False
    assert body["findings"]
    assert {finding["origin"] for finding in body["findings"]} == {"deterministic"}
    assert await application.get_pending_review() == before


async def test_semantic_lint_maps_explicit_model_once_and_keeps_origins_distinct(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    runner_calls: list[tuple[str, tuple[str, ...]]] = []
    facade_calls: list[tuple[bool, str | None]] = []

    async def semantic_runner(
        model: LintAgentModel,
        dependencies: AgentDependencies,
        deterministic_findings: tuple[LintFinding, ...],
    ) -> tuple[list[LintFinding], frozenset[str]]:
        runner_calls.append((str(model), tuple(finding.code for finding in deterministic_findings)))
        dependencies.repository.get("topics/agents")
        dependencies.read_ids.add("topics/agents")
        return (
            [
                LintFinding(
                    origin=FindingOrigin.SEMANTIC,
                    severity=Severity.INFO,
                    code="SEM-GAP",
                    message="Explain how tools support agents.",
                    path="topics/agents.md",
                    evidence_paths=["topics/agents"],
                    remediation="Add one evidence-backed example.",
                )
            ],
            frozenset({"topics/agents"}),
        )

    application.dependencies = ApplicationDependencies(
        environment={},
        semantic_lint_runner=semantic_runner,
    )
    original_lint = application.lint

    async def recording_lint(
        *,
        semantic: bool,
        explicit_model: str | None,
    ) -> LintResult:
        facade_calls.append((semantic, explicit_model))
        return await original_lint(semantic=semantic, explicit_model=explicit_model)

    application.lint = recording_lint  # type: ignore[method-assign]
    before = await application.get_pending_review()

    response = authenticated_client.post_json(
        "/api/v1/lint",
        {"semantic": True, "model": "test:model"},
    )

    assert response.status_code == 200
    findings = response.json()["findings"]
    assert facade_calls == [(True, "test:model")]
    assert runner_calls == [("test:model", ("ORPHAN001", "ORPHAN001"))]
    assert {finding["origin"] for finding in findings} == {
        "deterministic",
        "semantic",
    }
    semantic = next(finding for finding in findings if finding["origin"] == "semantic")
    assert semantic["severity"] == "info"
    assert semantic["code"] == "SEM-GAP"
    assert await application.get_pending_review() == before


async def test_semantic_lint_configuration_failure_is_bounded_and_preserves_review(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    application.dependencies = ApplicationDependencies(environment={})
    before = await application.get_pending_review()

    response = authenticated_client.post_json("/api/v1/lint", {"semantic": True})

    assert response.status_code == 400
    assert response.json()["error"] == {
        "code": "configuration_error",
        "message": ("an agent model is required; pass --model MODEL or set BUNDLEWALKER_MODEL"),
        "retryable": False,
        "review_id": None,
        "diagnostic_id": None,
    }
    assert await application.get_pending_review() == before


async def test_model_name_limit_is_checked_before_lint_dispatch(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    calls = 0
    original_lint: Callable[..., Awaitable[LintResult]] = application.lint

    async def recording_lint(
        *,
        semantic: bool,
        explicit_model: str | None,
    ) -> LintResult:
        nonlocal calls
        calls += 1
        return await original_lint(semantic=semantic, explicit_model=explicit_model)

    application.lint = recording_lint  # type: ignore[method-assign]

    response = authenticated_client.post_json(
        "/api/v1/lint",
        {"semantic": True, "model": "m" * 256},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"
    assert calls == 0


@pytest.mark.parametrize(
    "file_name",
    [
        pytest.param("back\\slash.md", id="backslash"),
        pytest.param("tab\tname.md", id="tab"),
        pytest.param("line\nbreak.md", id="newline"),
        pytest.param("C:drive.md", id="drive-like"),
    ],
)
async def test_lint_reports_a_concept_whose_file_name_is_unusual(
    file_name: str,
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    (application.workspace.wiki_dir / "topics" / file_name).write_text(
        render_document(
            OkfMetadata(type="Topic", title="Odd", description="An oddly named concept."),
            "# Odd\n\nText.\n",
        ),
        encoding="utf-8",
    )

    response = authenticated_client.post_json("/api/v1/lint", {"semantic": False})

    assert response.status_code == 200, response.text
    assert f"topics/{file_name}" in {finding["path"] for finding in response.json()["findings"]}


@pytest.mark.parametrize("path", ["/etc/hosts", "topics/../../outside.md", "topics//agents.md", ""])
async def test_a_lint_result_that_leaves_the_wiki_is_a_server_fault_not_a_bad_request(
    path: str,
    application: WorkspaceApplication,
    browser_client: AuthenticatedWebClient,
) -> None:
    async def lint(*, semantic: bool, explicit_model: str | None) -> LintResult:
        return LintResult(
            findings=(
                LintFinding(
                    origin=FindingOrigin.DETERMINISTIC,
                    severity=Severity.WARNING,
                    code="ORPHAN001",
                    message="concept has no inbound concept links",
                    path=path,
                ),
            ),
            deterministic_has_errors=False,
        )

    application.lint = lint  # type: ignore[method-assign]

    response = browser_client.post_json("/api/v1/lint", {"semantic": False})

    _assert_server_fault(response)


async def test_an_answer_that_breaks_the_response_contract_is_not_reported_as_a_bad_request(
    application: WorkspaceApplication,
    browser_client: AuthenticatedWebClient,
) -> None:
    async def ask(question: str, *, explicit_model: str | None) -> AnswerResult:
        answer = CitedAnswer(
            title="Agent tools",
            body="Agents use tools [1].",
            citations=[Citation(number=1, concept_id="topics/agents")],
        )
        return AnswerResult(
            answer=answer.model_copy(update={"title": ""}),
            markdown="# Agent tools\n",
        )

    application.ask = ask  # type: ignore[method-assign]

    response = browser_client.post_json("/api/v1/ask", {"question": "What do agents use?"})

    _assert_server_fault(response)


def _assert_server_fault(response: Response) -> None:
    assert response.status_code == 500, response.text
    error = response.json()["error"]
    assert error["code"] == "internal_error"
    assert error["message"] == "An unexpected error occurred"
    assert len(error["diagnostic_id"]) == 32


async def test_evidence_api(authenticated_client: AuthenticatedWebClient) -> None:
    response = authenticated_client.post_json(
        "/api/v1/evidence", {"concept_ids": ["topics/agents"]}
    )
    assert response.status_code == 200
    assert response.json()["items"][0]["trust"] == "unverified"
    assert (
        authenticated_client.post_json("/api/v1/evidence", {"concept_ids": []}).status_code == 422
    )


async def test_relative_relationship(
    application: WorkspaceApplication, authenticated_client: AuthenticatedWebClient
) -> None:
    page = application.workspace.wiki_dir / "topics/agents.md"
    page.write_text(page.read_text() + "\n[Tools](../entities/tools.md#api)\n")
    response = authenticated_client.get("/api/v1/relationships/topics/agents")
    assert response.status_code == 200
    assert response.json()["items"][0]["target"] == "entities/tools"
    assert response.json()["items"][0]["fragment"] == "api"
