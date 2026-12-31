# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from mcp import types
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import AnyUrl, BaseModel, ValidationError
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from bundlewalker.agents.common import AgentDependencies
from bundlewalker.agents.query import AgentModel as QueryAgentModel
from bundlewalker.agents.semantic_lint import AgentModel as LintAgentModel
from bundlewalker.agents.tools import read_concept
from bundlewalker.application import (
    MAX_QUESTION_CHARACTERS,
    AnswerResult,
    ApplicationDependencies,
    ApplicationError,
    ApplicationErrorCode,
    ConceptSearchResult,
    EvidenceResult,
    IngestionResult,
    LintResult,
    MutationResult,
    PendingReviewResult,
    RefreshResult,
    SynthesisResult,
    WorkspaceApplication,
    WorkspaceStatus,
    translate_error,
)
from bundlewalker.domain import (
    MAX_CONCEPT_ID_CHARACTERS,
    ChangeSet,
    CitedAnswer,
    FindingOrigin,
    LintFinding,
    OkfDocument,
    OkfMetadata,
    Severity,
)
from bundlewalker.errors import AgentRunError, TransactionError, WorkspaceError
from bundlewalker.interfaces.mcp import create_mcp_server
from bundlewalker.interfaces.mcp_schemas import (
    MAX_MODEL_NAME_CHARACTERS,
    TOOL_SPECS,
    AskInput,
    EmptyInput,
    EvidenceInput,
    LintInput,
    PrepareIngestionInput,
    PrepareRefreshInput,
    PrepareSynthesisInput,
    ReviewIdInput,
    SearchInput,
)
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis
from bundlewalker.workspace import RawSource, Workspace, initialize_workspace, load_inline_source
from tests.locks import workspace_held_elsewhere
from tests.runners import (
    agents_answer,
    current_refresh_runner,
    ingestion_runner,
    write_refresh_target,
)
from tests.trees import tree_bytes

NOW = datetime(2026, 7, 17, 12, tzinfo=UTC)


def _workspace(tmp_path: Path) -> Workspace:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    path = workspace.wiki_dir / "topics" / "agents.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_document(
            OkfMetadata(
                type="Topic",
                title="Agents",
                description="Knowledge about agents.",
                tags=["agents"],
                timestamp=NOW,
            ),
            "# Agents\n\nAgents can use tools.\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)
    return workspace


async def _query_runner(
    model: QueryAgentModel,
    dependencies: AgentDependencies,
    question: str,
) -> tuple[CitedAnswer, frozenset[str]]:
    assert model == "test:model"
    assert question == "What do agents use?"
    result = read_concept(
        RunContext(deps=dependencies, model=TestModel(), usage=RunUsage()),
        "topics/agents",
    )
    assert "error" not in result
    return agents_answer(), frozenset({"topics/agents"})


async def _cancel_request(session: Any, request_id: int | str) -> None:
    await session.send_notification(
        types.ClientNotification(
            types.CancelledNotification(
                params=types.CancelledNotificationParams(
                    requestId=request_id,
                    reason="test cancellation",
                )
            )
        )
    )


async def _semantic_lint_runner(
    model: LintAgentModel,
    dependencies: AgentDependencies,
    _deterministic_findings: tuple[LintFinding, ...],
) -> tuple[list[LintFinding], frozenset[str]]:
    assert model == "test:model"
    result = read_concept(
        RunContext(deps=dependencies, model=TestModel(), usage=RunUsage()),
        "topics/agents",
    )
    assert "error" not in result
    return (
        [
            LintFinding(
                origin=FindingOrigin.SEMANTIC,
                severity=Severity.INFO,
                code="SEM-GAP",
                message="The topic could include more context.",
                path="topics/agents.md",
                evidence_paths=["topics/agents"],
            )
        ],
        frozenset({"topics/agents"}),
    )


@pytest.fixture
def application(tmp_path: Path) -> WorkspaceApplication:
    return WorkspaceApplication(
        _workspace(tmp_path),
        ApplicationDependencies(
            environment={},
            ingestion_runner=ingestion_runner,
            query_runner=_query_runner,
            semantic_lint_runner=_semantic_lint_runner,
        ),
    )


@pytest.fixture
def application_with_pending_review(tmp_path: Path) -> WorkspaceApplication:
    workspace = _workspace(tmp_path)
    prepare_synthesis(
        workspace,
        AnsweredQuestion(answer=agents_answer(), read_ids=frozenset({"topics/agents"})),
        occurred_at=NOW,
    )
    return WorkspaceApplication(workspace)


def test_mcp_tool_specs_have_unique_names_and_closed_schemas() -> None:
    assert [spec.name for spec in TOOL_SPECS] == [
        "workspace_status",
        "search_concepts",
        "concept_evidence",
        "ask",
        "lint",
        "prepare_ingestion",
        "prepare_synthesis",
        "prepare_refresh",
        "get_pending_review",
        "apply_review",
        "discard_review",
    ]
    assert all(
        spec.input_model.model_json_schema()["additionalProperties"] is False for spec in TOOL_SPECS
    )


def test_model_backed_tool_annotations_are_open_world() -> None:
    by_name = {spec.name: spec for spec in TOOL_SPECS}
    assert by_name["ask"].annotations.openWorldHint is True
    assert by_name["lint"].annotations.openWorldHint is True
    assert by_name["prepare_ingestion"].annotations.openWorldHint is True
    assert by_name["workspace_status"].annotations.openWorldHint is False


def test_tool_specs_map_to_the_public_application_contracts() -> None:
    assert [(spec.input_model, spec.output_model) for spec in TOOL_SPECS] == [
        (EmptyInput, WorkspaceStatus),
        (SearchInput, ConceptSearchResult),
        (EvidenceInput, EvidenceResult),
        (AskInput, AnswerResult),
        (LintInput, LintResult),
        (PrepareIngestionInput, IngestionResult),
        (PrepareSynthesisInput, SynthesisResult),
        (PrepareRefreshInput, RefreshResult),
        (EmptyInput, PendingReviewResult),
        (ReviewIdInput, MutationResult),
        (ReviewIdInput, MutationResult),
    ]
    assert all(spec.output_model.model_json_schema()["type"] == "object" for spec in TOOL_SPECS)


def test_tool_annotations_describe_reviewed_mutation_boundaries() -> None:
    by_name = {spec.name: spec for spec in TOOL_SPECS}
    for name in ("workspace_status", "search_concepts", "get_pending_review"):
        annotations = by_name[name].annotations
        assert annotations.readOnlyHint is True
        assert annotations.destructiveHint is False
        assert annotations.openWorldHint is False
        assert annotations.idempotentHint is True
    for name in ("ask", "lint"):
        annotations = by_name[name].annotations
        assert annotations.readOnlyHint is True
        assert annotations.destructiveHint is False
        assert annotations.openWorldHint is True
        assert annotations.idempotentHint is False
    for name in ("prepare_ingestion", "prepare_synthesis", "prepare_refresh"):
        annotations = by_name[name].annotations
        assert annotations.readOnlyHint is False
        assert annotations.destructiveHint is False
        assert annotations.openWorldHint is True
        assert annotations.idempotentHint is False
    for name in ("apply_review", "discard_review"):
        annotations = by_name[name].annotations
        assert annotations.readOnlyHint is False
        assert annotations.destructiveHint is True
        assert annotations.openWorldHint is False
        assert annotations.idempotentHint is False


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (EmptyInput, {"unexpected": True}),
        (SearchInput, {"query": "find", "limit": 11}),
        (AskInput, {"question": "q", "model": "m" * (MAX_MODEL_NAME_CHARACTERS + 1)}),
        (LintInput, {"model": ""}),
        (PrepareIngestionInput, {"source_name": "source.md", "content": "text", "path": "/tmp/x"}),
        (PrepareSynthesisInput, {"question": ""}),
        (
            PrepareRefreshInput,
            {"instruction": "refresh", "concept_id": "c" * (MAX_CONCEPT_ID_CHARACTERS + 1)},
        ),
        (ReviewIdInput, {"review_id": "A" * 32}),
    ],
)
def test_mcp_inputs_reject_out_of_bound_or_unapproved_fields(
    model: type[BaseModel], payload: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(payload)


async def test_mcp_lists_exact_static_tool_definitions(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        listed = await session.list_tools()

    assert listed.tools == [
        types.Tool(
            name=spec.name,
            title=spec.title,
            description=spec.description,
            inputSchema=spec.input_model.model_json_schema(),
            outputSchema=spec.output_model.model_json_schema(),
            annotations=spec.annotations,
        )
        for spec in TOOL_SPECS
    ]


async def test_workspace_status_tool_returns_structured_and_text_content(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("workspace_status", {})

    assert result.isError is False
    assert result.structuredContent is not None
    validated = WorkspaceStatus.model_validate(result.structuredContent)
    assert validated.display_name == application.workspace.root.name
    assert isinstance(result.content[0], types.TextContent)
    assert validated.display_name in result.content[0].text
    assert str(application.workspace.root) not in result.content[0].text


@pytest.mark.usefixtures("impatient_for_the_workspace")
async def test_a_workspace_another_process_keeps_busy_is_a_retryable_tool_error(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    application = application_with_pending_review
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        with workspace_held_elsewhere(application.workspace.root):
            busy = await session.call_tool("workspace_status", {})
        afterwards = await session.call_tool("workspace_status", {})

    assert busy.isError is True
    assert busy.structuredContent == {
        "error": {
            "code": "workspace_busy",
            "message": "workspace is busy; try again",
            "retryable": True,
            "review_id": None,
        }
    }
    assert afterwards.isError is False


async def test_workspace_status_tool_does_not_mention_invalid_documents_when_there_are_none(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("workspace_status", {})

    assert result.structuredContent is not None
    assert result.structuredContent["invalid_documents"] == 0
    assert isinstance(result.content[0], types.TextContent)
    assert "Invalid documents" not in result.content[0].text


async def test_one_invalid_wiki_file_is_reported_and_does_not_stop_reading_tools(
    application: WorkspaceApplication,
) -> None:
    broken = application.workspace.wiki_dir / "topics" / "broken.md"
    broken.write_text("---\ntype: [\n---\n", encoding="utf-8")
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        status = await session.call_tool("workspace_status", {})
        search = await session.call_tool("search_concepts", {"query": "agents"})

    assert status.isError is False
    assert status.structuredContent is not None
    assert status.structuredContent["invalid_documents"] == 1
    assert status.structuredContent["concept_counts"] == {"Topic": 1}
    assert isinstance(status.content[0], types.TextContent)
    assert status.content[0].text.splitlines()[-1] == (
        "Invalid documents: 1 (left out of results; the lint tool names them)"
    )
    assert search.isError is False
    assert search.structuredContent is not None
    validated = ConceptSearchResult.model_validate(search.structuredContent)
    assert [item.concept_id for item in validated.items] == ["topics/agents"]


async def test_search_tool_returns_validated_results(application: WorkspaceApplication) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "search_concepts",
            {"query": "agents", "concept_type": "Topic", "limit": 1},
        )

    assert result.isError is False
    assert result.structuredContent is not None
    validated = ConceptSearchResult.model_validate(result.structuredContent)
    assert [item.concept_id for item in validated.items] == ["topics/agents"]
    assert isinstance(result.content[0], types.TextContent)
    assert "topics/agents" in result.content[0].text


def _text(result: types.CallToolResult) -> str:
    assert result.isError is False
    (content,) = result.content
    assert isinstance(content, types.TextContent)
    return content.text


async def test_tools_that_find_nothing_say_so(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    server = create_mcp_server(WorkspaceApplication(workspace))

    async with create_connected_server_and_client_session(server) as session:
        search = await session.call_tool("search_concepts", {"query": "agents"})
        lint = await session.call_tool("lint", {})
        pending = await session.call_tool("get_pending_review", {})

    assert _text(search) == "No matching concepts."
    assert _text(lint) == "No lint findings."
    assert _text(pending) == "No pending review."


async def test_each_line_of_a_result_is_bounded(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    path = workspace.wiki_dir / "topics" / "agents.md"
    path.write_text(
        path.read_text(encoding="utf-8").replace("title: Agents", f"title: Agents {'x' * 2_000}"),
        encoding="utf-8",
    )
    server = create_mcp_server(WorkspaceApplication(workspace))

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("search_concepts", {"query": "agents"})

    assert _text(result) == f"topics/agents - Agents {'x' * 1_000}…"
    assert len(_text(result)) == 1_024


async def test_ask_tool_uses_fake_runner_and_returns_rendered_citations(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "ask",
            {"question": "What do agents use?", "model": "test:model"},
        )

    assert result.isError is False
    assert result.structuredContent is not None
    validated = AnswerResult.model_validate(result.structuredContent)
    assert validated.answer == agents_answer()
    assert "[Agents](/topics/agents.md)" in validated.markdown
    assert isinstance(result.content[0], types.TextContent)
    assert result.content[0].text == validated.markdown


@pytest.mark.parametrize("semantic", [False, True], ids=["deterministic", "semantic"])
async def test_lint_tool_returns_one_bounded_line_per_finding(
    application: WorkspaceApplication,
    semantic: bool,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "lint",
            {"semantic": semantic, "model": "test:model" if semantic else None},
        )

    assert result.isError is False
    assert result.structuredContent is not None
    validated = LintResult.model_validate(result.structuredContent)
    if semantic:
        assert any(finding.code == "SEM-GAP" for finding in validated.findings)
    assert isinstance(result.content[0], types.TextContent)
    lines = result.content[0].text.splitlines()
    assert len(lines) == max(1, len(validated.findings))
    assert all(len(line) <= 1_024 for line in lines)


async def test_pending_review_tool_wraps_optional_value_and_preserves_exact_diff(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    expected = await application_with_pending_review.get_pending_review()
    assert expected is not None
    server = create_mcp_server(application_with_pending_review)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("get_pending_review", {})

    assert result.isError is False
    assert result.structuredContent is not None
    validated = PendingReviewResult.model_validate(result.structuredContent)
    assert validated.review == expected
    assert isinstance(result.content[0], types.TextContent)
    assert expected.diff in result.content[0].text


async def test_pending_review_tool_returns_object_root_when_none_is_pending(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("get_pending_review", {})

    assert result.isError is False
    assert result.structuredContent == {"review": None}
    assert isinstance(result.content[0], types.TextContent)
    assert result.content[0].text == "No pending review."


async def test_prepare_then_apply_uses_two_explicit_tool_calls(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        prepared = await session.call_tool(
            "prepare_ingestion",
            {
                "source_name": "notes.txt",
                "content": "evidence\n",
                "model": "test:model",
            },
        )
        assert prepared.structuredContent is not None
        validated = IngestionResult.model_validate(prepared.structuredContent)
        assert validated.review is not None
        review_id = validated.review.review_id
        assert tree_bytes(application.workspace.raw_dir) == {}
        applied = await session.call_tool("apply_review", {"review_id": review_id})

    assert prepared.isError is False
    assert validated.review.diff
    assert isinstance(prepared.content[0], types.TextContent)
    assert review_id in prepared.content[0].text
    assert validated.review.summary in prepared.content[0].text
    assert validated.review.diff in prepared.content[0].text
    assert "bundlewalker://review/pending" in prepared.content[0].text
    assert applied.isError is False
    assert applied.structuredContent is not None
    assert MutationResult.model_validate(applied.structuredContent) == MutationResult(
        review_id=review_id,
        status="applied",
    )
    assert tree_bytes(application.workspace.raw_dir)


async def test_a_source_that_is_present_already_makes_no_review(
    application: WorkspaceApplication,
) -> None:
    arguments = {"source_name": "notes.txt", "content": "evidence\n", "model": "test:model"}
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        await session.call_tool("prepare_ingestion", arguments)
        review = await application.get_pending_review()
        assert review is not None
        await session.call_tool("apply_review", {"review_id": review.review_id})
        repeated = await session.call_tool("prepare_ingestion", arguments)

    assert _text(repeated) == "Source is already present; no review was created."
    assert repeated.structuredContent == {"status": "duplicate", "review": None}
    assert await application.get_pending_review() is None


async def test_mcp_ingestion_has_no_path_argument(application: WorkspaceApplication) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "prepare_ingestion",
            {
                "source_name": "notes.txt",
                "content": "text\n",
                "path": "/tmp/secret",
            },
        )

    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"]["code"] == "invalid_input"
    assert "/tmp/secret" not in result.model_dump_json()
    assert await application.get_pending_review() is None


async def test_prepared_review_survives_a_new_in_memory_server_session(
    application: WorkspaceApplication,
) -> None:
    first_server = create_mcp_server(application)
    async with create_connected_server_and_client_session(first_server) as session:
        prepared = await session.call_tool(
            "prepare_ingestion",
            {
                "source_name": "notes.txt",
                "content": "evidence\n",
                "model": "test:model",
            },
        )

    assert prepared.structuredContent is not None
    first = IngestionResult.model_validate(prepared.structuredContent)
    assert first.review is not None
    restarted = WorkspaceApplication(application.workspace)
    second_server = create_mcp_server(restarted)
    async with create_connected_server_and_client_session(second_server) as session:
        loaded = await session.call_tool("get_pending_review", {})

    assert loaded.structuredContent is not None
    pending = PendingReviewResult.model_validate(loaded.structuredContent)
    assert pending.review is not None
    assert pending.review.review_id == first.review.review_id
    assert pending.review.diff == first.review.diff


async def test_raw_conflict_remains_resolvable_through_restarted_mcp_server(
    application: WorkspaceApplication,
) -> None:
    source = load_inline_source("notes.txt", "evidence\n", application.workspace)
    first_server = create_mcp_server(application)
    async with create_connected_server_and_client_session(first_server) as session:
        prepared = await session.call_tool(
            "prepare_ingestion",
            {
                "source_name": "notes.txt",
                "content": "evidence\n",
                "model": "test:model",
            },
        )
    assert prepared.structuredContent is not None
    first = IngestionResult.model_validate(prepared.structuredContent)
    assert first.review is not None
    destination = application.workspace.root / source.stored_relative_path
    destination.write_bytes(b"external conflicting bytes\n")

    restarted = WorkspaceApplication(application.workspace)
    second_server = create_mcp_server(restarted)
    async with create_connected_server_and_client_session(second_server) as session:
        status_result = await session.call_tool("workspace_status", {})
        pending_result = await session.call_tool("get_pending_review", {})
        resource_result = await session.read_resource(AnyUrl("bundlewalker://review/pending"))
        apply_result = await session.call_tool(
            "apply_review",
            {"review_id": first.review.review_id},
        )
        discard_result = await session.call_tool(
            "discard_review",
            {"review_id": first.review.review_id},
        )

    assert status_result.structuredContent is not None
    status = WorkspaceStatus.model_validate(status_result.structuredContent)
    assert status.pending_review is not None
    assert status.pending_review.review_id == first.review.review_id
    assert status.pending_review.status.value == "stale"
    assert pending_result.structuredContent is not None
    pending = PendingReviewResult.model_validate(pending_result.structuredContent)
    assert pending.review is not None
    assert pending.review.review_id == first.review.review_id
    assert pending.review.diff == first.review.diff
    assert pending.review.status.value == "stale"
    resource = resource_result.contents[0]
    assert isinstance(resource, types.TextResourceContents)
    assert first.review.review_id in resource.text
    assert first.review.diff in resource.text
    assert "Status: stale" in resource.text
    assert apply_result.isError is True
    assert apply_result.structuredContent is not None
    assert apply_result.structuredContent["error"]["code"] == "review_stale"
    assert discard_result.isError is False
    assert destination.read_bytes() == b"external conflicting bytes\n"
    assert await restarted.get_pending_review() is None


async def test_discard_review_requires_a_second_explicit_call(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    expected = await application_with_pending_review.get_pending_review()
    assert expected is not None
    server = create_mcp_server(application_with_pending_review)

    async with create_connected_server_and_client_session(server) as session:
        discarded = await session.call_tool(
            "discard_review",
            {"review_id": expected.review_id},
        )
        loaded = await session.call_tool("get_pending_review", {})

    assert discarded.isError is False
    assert discarded.structuredContent is not None
    assert MutationResult.model_validate(discarded.structuredContent).status == "discarded"
    assert loaded.structuredContent == {"review": None}


async def test_wrong_review_id_does_not_resolve_current_review(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    expected = await application_with_pending_review.get_pending_review()
    assert expected is not None
    server = create_mcp_server(application_with_pending_review)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("apply_review", {"review_id": "0" * 32})

    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"]["code"] == "review_id_mismatch"
    assert await application_with_pending_review.get_pending_review() == expected


async def test_stale_review_cannot_be_applied(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    expected = await application_with_pending_review.get_pending_review()
    assert expected is not None
    (application_with_pending_review.workspace.wiki_dir / "external.md").write_text(
        "external edit\n",
        encoding="utf-8",
    )
    server = create_mcp_server(application_with_pending_review)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("apply_review", {"review_id": expected.review_id})

    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"]["code"] == "review_stale"
    pending = await application_with_pending_review.get_pending_review()
    assert pending is not None
    assert pending.review_id == expected.review_id


async def test_prepare_synthesis_uses_exactly_one_model_call(tmp_path: Path) -> None:
    calls = 0

    async def runner(
        model: QueryAgentModel,
        dependencies: AgentDependencies,
        question: str,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        nonlocal calls
        calls += 1
        return await _query_runner(model, dependencies, question)

    application = WorkspaceApplication(
        _workspace(tmp_path),
        ApplicationDependencies(environment={}, query_runner=runner, clock=lambda: NOW),
    )
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "prepare_synthesis",
            {"question": "What do agents use?", "model": "test:model"},
        )

    assert result.isError is False
    assert result.structuredContent is not None
    validated = SynthesisResult.model_validate(result.structuredContent)
    assert calls == 1
    assert validated.answer.answer == agents_answer()
    assert isinstance(result.content[0], types.TextContent)
    assert validated.review.review_id in result.content[0].text
    assert validated.review.summary in result.content[0].text
    assert validated.review.diff in result.content[0].text
    assert validated.review.resource_uri in result.content[0].text


async def test_prepare_refresh_reports_unchanged_without_a_review(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    write_refresh_target(workspace)
    application = WorkspaceApplication(
        workspace,
        ApplicationDependencies(
            environment={},
            refresh_runner=current_refresh_runner,
            clock=lambda: NOW,
        ),
    )
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "prepare_refresh",
            {
                "instruction": "Refresh this answer",
                "concept_id": "syntheses/current-agent-framework",
                "model": "test:model",
            },
        )

    assert result.isError is False
    assert result.structuredContent is not None
    validated = RefreshResult.model_validate(result.structuredContent)
    assert validated.status == "current"
    assert validated.review is None
    assert await application.get_pending_review() is None


async def test_prepare_refresh_shows_the_review_of_a_changed_answer(tmp_path: Path) -> None:
    async def runner(
        _model: QueryAgentModel,
        dependencies: AgentDependencies,
        _instruction: str,
        _target: OkfDocument,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        dependencies.read_ids.add("topics/agents")
        return agents_answer(), frozenset({"topics/agents"})

    workspace = _workspace(tmp_path)
    write_refresh_target(workspace)
    application = WorkspaceApplication(
        workspace,
        ApplicationDependencies(environment={}, refresh_runner=runner, clock=lambda: NOW),
    )
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "prepare_refresh",
            {
                "instruction": "Refresh this answer",
                "concept_id": "syntheses/current-agent-framework",
                "model": "test:model",
            },
        )

    review = await application.get_pending_review()
    assert review is not None
    assert _text(result).startswith(
        f"# Refresh Review\n\n- Review ID: `{review.review_id}`\n- Summary: {review.summary}\n"
    )
    assert _text(result).endswith(f"## Diff\n\n{review.diff}")


async def test_pending_review_gate_runs_before_provider_invocation(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    calls = 0

    async def must_not_run(
        _model: QueryAgentModel,
        _dependencies: AgentDependencies,
        _question: str,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        nonlocal calls
        calls += 1
        raise AssertionError("pending synthesis invoked provider")

    blocked = WorkspaceApplication(
        application_with_pending_review.workspace,
        ApplicationDependencies(environment={}, query_runner=must_not_run),
    )
    server = create_mcp_server(blocked)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "prepare_synthesis",
            {"question": "Question", "model": "test:model"},
        )

    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"]["code"] == "review_pending"
    assert calls == 0


@pytest.mark.parametrize(
    ("arguments", "target_type", "expected_message"),
    [
        (
            {
                "instruction": "",
                "concept_id": "syntheses/current-agent-framework",
                "model": "test:model",
            },
            None,
            "invalid tool input",
        ),
        (
            {
                "instruction": "x" * (MAX_QUESTION_CHARACTERS + 1),
                "concept_id": "syntheses/current-agent-framework",
                "model": "test:model",
            },
            None,
            "invalid tool input",
        ),
        (
            {
                "instruction": "Refresh this answer",
                "concept_id": "syntheses/missing",
                "model": "test:model",
            },
            None,
            "refresh target does not exist",
        ),
        (
            {
                "instruction": "Refresh this answer",
                "concept_id": "syntheses/not-a-synthesis",
                "model": "test:model",
            },
            "Topic",
            "refresh target is not a Synthesis",
        ),
    ],
    ids=["empty", "oversized", "missing-target", "wrong-target-type"],
)
async def test_refresh_validation_precedes_pending_review_through_mcp(
    application_with_pending_review: WorkspaceApplication,
    arguments: dict[str, object],
    target_type: str | None,
    expected_message: str,
) -> None:
    if target_type is not None:
        concept_id = cast(str, arguments["concept_id"])
        path = application_with_pending_review.workspace.wiki_dir / f"{concept_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            render_document(
                OkfMetadata(
                    type=target_type,
                    title="Not a synthesis",
                    description="A target with the wrong concept type.",
                    tags=["test"],
                    timestamp=NOW,
                ),
                "# Not a synthesis\n",
            ),
            encoding="utf-8",
        )
        regenerate_indexes(application_with_pending_review.workspace.wiki_dir)
    calls = 0

    async def must_not_run(
        _model: QueryAgentModel,
        _dependencies: AgentDependencies,
        _instruction: str,
        _target: OkfDocument,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        nonlocal calls
        calls += 1
        raise AssertionError("invalid refresh invoked provider")

    blocked = WorkspaceApplication(
        application_with_pending_review.workspace,
        ApplicationDependencies(environment={}, refresh_runner=must_not_run),
    )
    server = create_mcp_server(blocked)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("prepare_refresh", arguments)

    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"]["code"] == "invalid_input"
    assert result.structuredContent["error"]["message"] == expected_message
    assert calls == 0


@pytest.mark.parametrize(
    "internal_error",
    [
        TransactionError("could not create raw source: raw/private-source.txt"),
        WorkspaceError("workspace failure at wiki/topics/private.md"),
        AgentRunError("token private-token"),
        AgentRunError("provider response: private plaintext body"),
    ],
)
async def test_bundlewalker_error_details_do_not_cross_the_mcp_adapter(
    application: WorkspaceApplication,
    monkeypatch: pytest.MonkeyPatch,
    internal_error: TransactionError | WorkspaceError | AgentRunError,
) -> None:
    async def fail_status() -> WorkspaceStatus:
        raise translate_error(internal_error)

    monkeypatch.setattr(application, "status", fail_status)
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("workspace_status", {})

    serialized = result.model_dump_json()
    assert result.isError is True
    assert all(
        private not in serialized
        for private in ("raw/", "wiki/", "private", "token", "provider", "plaintext")
    )


async def test_prepare_reports_protocol_progress_with_request_token(
    application: WorkspaceApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notifications: list[tuple[str | int, float, float | None, str | None]] = []
    callbacks: list[tuple[float, float | None, str | None]] = []

    from mcp.server.session import ServerSession

    original = ServerSession.send_progress_notification

    async def capture_progress(
        self: ServerSession,
        progress_token: str | int,
        progress: float,
        total: float | None = None,
        message: str | None = None,
        related_request_id: str | None = None,
    ) -> None:
        notifications.append((progress_token, progress, total, message))
        await original(
            self,
            progress_token,
            progress,
            total,
            message,
            related_request_id,
        )

    async def progress_callback(
        progress: float,
        total: float | None,
        message: str | None,
    ) -> None:
        callbacks.append((progress, total, message))

    monkeypatch.setattr(ServerSession, "send_progress_notification", capture_progress)
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        request_id = cast(Any, session)._request_id
        result = await session.call_tool(
            "prepare_ingestion",
            {
                "source_name": "notes.txt",
                "content": "evidence\n",
                "model": "test:model",
            },
            progress_callback=progress_callback,
        )

    assert result.isError is False
    assert notifications == [
        (request_id, 0.0, 1.0, "Preparing ingestion review"),
        (request_id, 1.0, 1.0, "Prepared ingestion review"),
    ]
    assert callbacks == [
        (0.0, 1.0, "Preparing ingestion review"),
        (1.0, 1.0, "Prepared ingestion review"),
    ]


async def test_final_progress_failure_does_not_hide_successful_durable_review(
    application: WorkspaceApplication,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from mcp.server.session import ServerSession

    original = ServerSession.send_progress_notification

    async def fail_final_progress(
        self: ServerSession,
        progress_token: str | int,
        progress: float,
        total: float | None = None,
        message: str | None = None,
        related_request_id: str | None = None,
    ) -> None:
        if progress == 1.0:
            raise RuntimeError("final progress transport failed")
        await original(
            self,
            progress_token,
            progress,
            total,
            message,
            related_request_id,
        )

    async def ignore_progress(
        progress: float,
        total: float | None,
        message: str | None,
    ) -> None:
        del progress, total, message
        return None

    monkeypatch.setattr(ServerSession, "send_progress_notification", fail_final_progress)
    server = create_mcp_server(application)

    with caplog.at_level(logging.ERROR, logger="bundlewalker.interfaces.mcp_tools"):
        async with create_connected_server_and_client_session(server) as session:
            prepared = await session.call_tool(
                "prepare_ingestion",
                {
                    "source_name": "notes.txt",
                    "content": "evidence\n",
                    "model": "test:model",
                },
                progress_callback=ignore_progress,
            )
            loaded = await session.call_tool("get_pending_review", {})

    assert prepared.isError is False
    assert prepared.structuredContent is not None
    result = IngestionResult.model_validate(prepared.structuredContent)
    assert result.review is not None
    assert loaded.structuredContent is not None
    durable = PendingReviewResult.model_validate(loaded.structuredContent).review
    assert durable is not None
    assert result.review.review_id == durable.review_id
    assert result.review.diff == durable.diff
    assert "RuntimeError: final progress transport failed" in caplog.text
    assert "final progress" in caplog.text


async def test_cancellation_before_persistence_leaves_no_review(tmp_path: Path) -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def blocking_runner(
        _model: QueryAgentModel,
        _dependencies: AgentDependencies,
        _source: RawSource,
    ) -> tuple[ChangeSet, frozenset[str]]:
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()
        raise AssertionError("unreachable")

    application = WorkspaceApplication(
        _workspace(tmp_path),
        ApplicationDependencies(environment={}, ingestion_runner=blocking_runner),
    )
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        request_id = cast(Any, session)._request_id
        call = asyncio.create_task(
            session.call_tool(
                "prepare_ingestion",
                {
                    "source_name": "notes.txt",
                    "content": "evidence\n",
                    "model": "test:model",
                },
            )
        )
        await asyncio.wait_for(started.wait(), timeout=1)
        await _cancel_request(session, request_id)
        with pytest.raises(McpError, match="Request cancelled"):
            await call
        await asyncio.wait_for(cancelled.wait(), timeout=1)

    assert await application.get_pending_review() is None
    assert tree_bytes(application.workspace.raw_dir) == {}


async def test_cancellation_immediately_after_persistence_leaves_review_discoverable(
    application: WorkspaceApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    final_progress_started = asyncio.Event()
    cancelled = asyncio.Event()

    from mcp.server.session import ServerSession

    original = ServerSession.send_progress_notification

    async def block_final_progress(
        self: ServerSession,
        progress_token: str | int,
        progress: float,
        total: float | None = None,
        message: str | None = None,
        related_request_id: str | None = None,
    ) -> None:
        if progress == 0.0:
            await original(
                self,
                progress_token,
                progress,
                total,
                message,
                related_request_id,
            )
            return
        final_progress_started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    async def ignore_progress(
        progress: float,
        total: float | None,
        message: str | None,
    ) -> None:
        del progress, total, message
        return None

    monkeypatch.setattr(ServerSession, "send_progress_notification", block_final_progress)
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        request_id = cast(Any, session)._request_id
        call = asyncio.create_task(
            session.call_tool(
                "prepare_ingestion",
                {
                    "source_name": "notes.txt",
                    "content": "evidence\n",
                    "model": "test:model",
                },
                progress_callback=ignore_progress,
            )
        )
        await asyncio.wait_for(final_progress_started.wait(), timeout=1)
        expected = await application.get_pending_review()
        assert expected is not None
        await _cancel_request(session, request_id)
        with pytest.raises(McpError, match="Request cancelled"):
            await call
        await asyncio.wait_for(cancelled.wait(), timeout=1)
        loaded = await session.call_tool("get_pending_review", {})
        resource = await session.read_resource(AnyUrl(expected.resource_uri))

    assert loaded.structuredContent is not None
    review = PendingReviewResult.model_validate(loaded.structuredContent).review
    assert review is not None
    assert review.review_id == expected.review_id
    assert review.diff == expected.diff
    content = resource.contents[0]
    assert isinstance(content, types.TextResourceContents)
    assert expected.review_id in content.text
    assert expected.diff in content.text


async def test_invalid_search_is_a_tool_execution_error(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("search_concepts", {"query": "", "limit": 10})

    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == {
        "code": "invalid_input",
        "message": "invalid tool input",
        "retryable": False,
        "review_id": None,
    }


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("lint", {"semantic": "false"}),
        ("search_concepts", {"query": "agents", "limit": "1"}),
    ],
    ids=["boolean-string", "integer-string"],
)
async def test_schema_invalid_json_scalar_is_a_tool_execution_error(
    application: WorkspaceApplication,
    name: str,
    arguments: dict[str, object],
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(name, arguments)

    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == {
        "code": "invalid_input",
        "message": "invalid tool input",
        "retryable": False,
        "review_id": None,
    }


async def test_unknown_tool_returns_a_bounded_execution_error(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("not_a_bundlewalker_tool", {"secret": "/tmp/private"})

    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"]["code"] == "invalid_input"
    assert isinstance(result.content[0], types.TextContent)
    assert len(result.content[0].text) < 256
    assert "/tmp/private" not in result.content[0].text


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        pytest.param("ask", {"question": "What do agents use?"}, id="ask"),
        pytest.param("lint", {"semantic": True}, id="lint"),
        pytest.param(
            "prepare_ingestion",
            {"source_name": "notes.txt", "content": "Agents can use tools.\n"},
            id="prepare-ingestion",
        ),
        pytest.param(
            "prepare_synthesis",
            {"question": "What do agents use?"},
            id="prepare-synthesis",
        ),
        pytest.param(
            "prepare_refresh",
            {
                "instruction": "Refresh this answer",
                "concept_id": "syntheses/current-agent-framework",
            },
            id="prepare-refresh",
        ),
    ],
)
@pytest.mark.parametrize(
    ("model", "message"),
    [
        pytest.param(
            "openai:gpt-4o",
            "the agent model needs the OPENAI_API_KEY environment variable",
            id="missing-key",
        ),
        pytest.param(
            "nonsense:model",
            "the agent model name is not known; check --model or BUNDLEWALKER_MODEL",
            id="unknown-provider",
        ),
    ],
)
async def test_a_model_that_cannot_be_set_up_is_a_bounded_configuration_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    arguments: dict[str, object],
    model: str,
    message: str,
) -> None:
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    workspace = _workspace(tmp_path)
    write_refresh_target(workspace)
    application = WorkspaceApplication(workspace, ApplicationDependencies(environment={}))
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(tool, {**arguments, "model": model})

    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == {
        "code": "configuration_error",
        "message": message,
        "retryable": False,
        "review_id": None,
    }
    assert result.content == [types.TextContent(type="text", text=message)]
    assert await application.get_pending_review() is None


async def test_application_error_is_returned_as_a_tool_execution_error(
    application: WorkspaceApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_status() -> WorkspaceStatus:
        raise ApplicationError(
            ApplicationErrorCode.CONFIGURATION_ERROR,
            "workspace configuration is invalid",
        )

    monkeypatch.setattr(application, "status", fail_status)
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("workspace_status", {})

    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"]["code"] == "configuration_error"
    assert result.content == [
        types.TextContent(type="text", text="workspace configuration is invalid")
    ]


async def test_the_local_detail_of_an_application_error_never_reaches_the_host(
    application: WorkspaceApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_status() -> WorkspaceStatus:
        raise ApplicationError(
            ApplicationErrorCode.OKF_ERROR,
            "knowledge bundle operation failed",
            detail="missing frontmatter: /Users/private/knowledge/wiki/topics/broken.md",
        )

    monkeypatch.setattr(application, "status", fail_status)
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("workspace_status", {})

    assert result.isError is True
    assert result.structuredContent == {
        "error": {
            "code": "okf_error",
            "message": "knowledge bundle operation failed",
            "retryable": False,
            "review_id": None,
        }
    }
    assert "private" not in result.model_dump_json()


async def test_facade_validation_error_is_logged_as_unexpected_and_redacted(
    application: WorkspaceApplication,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fail_status() -> WorkspaceStatus:
        return WorkspaceStatus.model_validate(
            {"display_name": str(application.workspace.root / "private.txt")}
        )

    monkeypatch.setattr(application, "status", fail_status)
    server = create_mcp_server(application)

    with caplog.at_level(logging.ERROR, logger="bundlewalker.interfaces.mcp_tools"):
        async with create_connected_server_and_client_session(server) as session:
            result = await session.call_tool("workspace_status", {})

    assert "ValidationError" in caplog.text
    assert "private.txt" in caplog.text
    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == {
        "code": "workspace_error",
        "message": "BundleWalker operation failed",
        "retryable": False,
        "review_id": None,
    }
    assert application.workspace.root.as_posix() not in result.model_dump_json()


async def test_unexpected_exception_is_logged_and_returns_no_private_detail(
    application: WorkspaceApplication,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    private_detail = f"unexpected failure at {application.workspace.root / 'private.txt'}"

    async def fail_status() -> WorkspaceStatus:
        raise RuntimeError(private_detail)

    monkeypatch.setattr(application, "status", fail_status)
    server = create_mcp_server(application)

    with caplog.at_level(logging.ERROR, logger="bundlewalker.interfaces.mcp_tools"):
        async with create_connected_server_and_client_session(server) as session:
            result = await session.call_tool("workspace_status", {})

    assert private_detail in caplog.text
    assert result.isError is True
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == {
        "code": "workspace_error",
        "message": "BundleWalker operation failed",
        "retryable": False,
        "review_id": None,
    }
    assert application.workspace.root.as_posix() not in result.model_dump_json()


async def test_concept_evidence(application: WorkspaceApplication) -> None:
    async with create_connected_server_and_client_session(
        create_mcp_server(application)
    ) as session:
        result = await session.call_tool("concept_evidence", {"concept_ids": ["topics/agents"]})
    assert result.isError is False
    assert (
        EvidenceResult.model_validate_json(json.dumps(result.structuredContent)).items[0].trust
        == "unverified"
    )


async def test_calls_and_listings_do_not_build_schemas_again(
    application: WorkspaceApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_schema(*_args: object, **_kwargs: object) -> dict[str, Any]:
        raise AssertionError("schemas are built once, when the module is imported")

    server = create_mcp_server(application)
    monkeypatch.setattr(SearchInput, "model_json_schema", unexpected_schema)
    async with create_connected_server_and_client_session(server) as session:
        assert len((await session.list_tools()).tools) == len(TOOL_SPECS)
        found = await session.call_tool("search_concepts", {"query": "agents"})
        refused = await session.call_tool("search_concepts", {"query": "agents", "limit": "1"})

    assert not found.isError
    assert refused.isError


async def test_the_pending_review_reads_the_same_as_tool_and_as_resource(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application_with_pending_review)
    async with create_connected_server_and_client_session(server) as session:
        called = await session.call_tool("get_pending_review", {})
        read = await session.read_resource(AnyUrl("bundlewalker://review/pending"))

    assert isinstance(called.content[0], types.TextContent)
    assert isinstance(read.contents[0], types.TextResourceContents)
    assert called.content[0].text == read.contents[0].text


@pytest.mark.parametrize("configured", [True, False])
async def test_model_grants_precede_context_and_never_grant_source_or_semantics(
    application: WorkspaceApplication, monkeypatch: pytest.MonkeyPatch, configured: bool
) -> None:
    from bundlewalker.application.access import ProviderGrants
    from bundlewalker.workflows import context

    grants = (
        ProviderGrants(configured="test:model")
        if configured
        else ProviderGrants(models=frozenset({"test:model"}))
    )
    server = create_mcp_server(application, prepare=True, grants=grants)
    async with create_connected_server_and_client_session(server) as session:
        question = {"question": "What do agents use?"}
        reads: list[bool] = []

        def block(*args: object) -> str:
            reads.append(True)
            raise AssertionError

        with monkeypatch.context() as patch:
            patch.setattr(context, "read_context", block)
            for name, args in [
                ("ask", {**question, "model": "other:model"}),
                ("ask", {**question, "model": "test:model"} if configured else question),
                ("lint", {"semantic": True, "model": "test:model"}),
                (
                    "prepare_ingestion",
                    {"source_name": "x.txt", "content": "private", "model": "test:model"},
                ),
            ]:
                result = await session.call_tool(name, args)
                assert result.isError and "private" not in str(result)
            assert not reads
        allowed = await session.call_tool(
            "ask", question if configured else {**question, "model": "test:model"}
        )
        assert not allowed.isError
        assert not (await session.call_tool("lint", {})).isError


async def test_handoff_does_not_authorize_resolution(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    app = application_with_pending_review
    pending = await app.get_pending_review()
    assert pending
    args = {"review_id": pending.review_id, "action": "apply"}
    name = "request_review_decision"
    async with create_connected_server_and_client_session(
        create_mcp_server(app, full_access=True)
    ) as session:
        assert (await session.call_tool(name, {**args, "review_id": "0" * 32})).isError
        assert (await session.call_tool(name, {**args, "approved": True})).isError
        assert not (await session.call_tool(name, args)).isError
    restarted = WorkspaceApplication(app.workspace)
    assert (await restarted.get_pending_review()) == pending
    (app.workspace.wiki_dir / "topics/agents.md").write_text("---\ntype: Topic\n---\nChanged\n")
    async with create_connected_server_and_client_session(
        create_mcp_server(restarted, full_access=True)
    ) as session:
        assert (await session.call_tool(name, args)).isError
        assert not (await session.call_tool(name, {**args, "action": "discard"})).isError
        assert await restarted.get_pending_review()
        await restarted.discard_review(pending.review_id)
        assert (await session.call_tool(name, args)).isError


async def test_exact_handoff_id_and_private_events(
    application: WorkspaceApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.application import audit
    from bundlewalker.application.access import ProviderGrants

    monkeypatch.setenv("BUNDLEWALKER_AUDIT", "1")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "local"))
    server = create_mcp_server(
        application, full_access=True, grants=ProviderGrants(configured="test:model")
    )
    async with create_connected_server_and_client_session(server) as session:
        question = {"question": "What do agents use?"}
        first = await session.call_tool("prepare_synthesis", question)
        assert not first.isError
        review = await application.get_pending_review()
        assert review
        args = {"review_id": review.review_id, "action": "discard"}
        assert not (await session.call_tool("request_review_decision", args)).isError
        await application.discard_review(review.review_id)
        assert not (await session.call_tool("prepare_synthesis", question)).isError
        second = await application.get_pending_review()
        assert second and second.review_id != review.review_id
        assert (await session.call_tool("request_review_decision", args)).isError
        assert (await session.call_tool("apply_review", {"review_id": second.review_id})).isError
        assert await application.get_pending_review() == second
    events = audit.history()
    assert events[0].model_id and events[0].interface == "mcp"
    assert events[1].decision is None and events[1].review_id == review.review_id
    assert events[2].decision == "discard" and events[2].interface == "cli"
    assert events[-1].outcome == "denied"
    for private in [
        "What do agents use?",
        "test:model",
        "topics/agents",
        "Agents can",
        str(tmp_path),
    ]:
        assert private not in str(events)


async def test_discovery_only_offers_granted_disclosures(application: WorkspaceApplication) -> None:
    from bundlewalker.application.access import ProviderGrants

    explicit = create_mcp_server(
        application, prepare=True, grants=ProviderGrants(models=frozenset({"test:model"}))
    )
    async with create_connected_server_and_client_session(explicit) as session:
        tools = {t.name: t for t in (await session.list_tools()).tools}
        assert set(tools["lint"].inputSchema["properties"]) == set()
        assert tools["lint"].annotations and tools["lint"].annotations.openWorldHint is False
        assert "model" in tools["ask"].inputSchema["required"]
        assert tools["ask"].inputSchema["properties"]["model"]["enum"] == ["test:model"]
    async with create_connected_server_and_client_session(
        create_mcp_server(application)
    ) as session:
        tools = {t.name: t for t in (await session.list_tools()).tools}
        assert "model" not in tools["ask"].inputSchema["required"]
        assert "semantic" in tools["lint"].inputSchema["properties"]


async def test_handoff_cannot_commit_during_owner_decision(
    application_with_pending_review: WorkspaceApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from bundlewalker.application import ReviewResult

    app = application_with_pending_review
    pending = await app.get_pending_review()
    assert pending
    started = asyncio.Event()
    release = asyncio.Event()
    original = app.get_pending_review

    async def delayed() -> ReviewResult | None:
        started.set()
        await release.wait()
        return await original()

    monkeypatch.setattr(app, "get_pending_review", delayed)
    async with create_connected_server_and_client_session(
        create_mcp_server(app, full_access=True)
    ) as session:
        task = asyncio.create_task(
            session.call_tool(
                "request_review_decision", {"review_id": pending.review_id, "action": "apply"}
            )
        )
        await asyncio.wait_for(started.wait(), timeout=10)
        await app.discard_review(pending.review_id)
        release.set()
        assert (await task).isError
        assert await original() is None
        assert not (app.workspace.wiki_dir / "syntheses/agent-tools.md").exists()


async def test_granted_run_exposes_counts_and_no_raw_provider_content(tmp_path: Path) -> None:
    from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    from bundlewalker.agents.query import run_query_agent
    from bundlewalker.application.access import ProviderGrants

    calls = 0

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ModelResponse(
                parts=[ToolCallPart(tool_name="read_concept", args={"concept_id": "topics/agents"})]
            )
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=info.output_tools[0].name,
                    args=agents_answer().model_dump(mode="json"),
                )
            ]
        )

    async def query(
        model: QueryAgentModel, dependencies: AgentDependencies, question: str
    ) -> tuple[CitedAnswer, frozenset[str]]:
        assert model == "test:allowed"
        return await run_query_agent(FunctionModel(respond), dependencies, question)

    application = WorkspaceApplication(
        _workspace(tmp_path), ApplicationDependencies(query_runner=query)
    )
    server = create_mcp_server(
        application, prepare=True, grants=ProviderGrants(configured="test:allowed")
    )
    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool("ask", {"question": "synthetic private question"})
        assert not result.isError and result.meta
        counts = result.meta["bundlewalker/usage"]
        assert counts["requests"] == calls == 2
        assert counts["input_tokens"] > 0 and counts["output_tokens"] > 0
        assert all(isinstance(n, int) for n in counts.values())
        assert "synthetic private" not in str(result.meta)


async def test_ingestion_and_semantic_grants_are_independent(
    application: WorkspaceApplication,
) -> None:
    from bundlewalker.application.access import ProviderGrants

    args = {"source_name": "notes.txt", "content": "evidence\n"}
    for source in (False, True):
        grants = ProviderGrants(configured="test:model", source=source, semantic=not source)
        server = create_mcp_server(application, prepare=True, grants=grants)
        async with create_connected_server_and_client_session(server) as session:
            lint = await session.call_tool("lint", {"semantic": True})
            assert lint.isError == source
            ingested = await session.call_tool("prepare_ingestion", args)
            assert ingested.isError != source
            assert bool(await application.get_pending_review()) == source
            assert not tree_bytes(application.workspace.raw_dir)


async def test_run_exhaustion_never_stages_or_restarts(tmp_path: Path) -> None:
    from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
    from pydantic_ai.models.function import AgentInfo, FunctionModel

    from bundlewalker.agents.budget import RunLimits
    from bundlewalker.agents.query import run_query_agent
    from bundlewalker.application.access import ProviderGrants

    calls = 0

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        return ModelResponse(
            parts=[ToolCallPart(tool_name="read_concept", args={"concept_id": "topics/agents"})]
        )

    async def query(
        model: QueryAgentModel, dependencies: AgentDependencies, question: str
    ) -> tuple[CitedAnswer, frozenset[str]]:
        dependencies.limits = RunLimits(requests=1)
        return await run_query_agent(FunctionModel(respond), dependencies, question)

    application = WorkspaceApplication(
        _workspace(tmp_path), ApplicationDependencies(query_runner=query)
    )
    server = create_mcp_server(
        application, prepare=True, grants=ProviderGrants(configured="test:allowed")
    )
    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "prepare_synthesis", {"question": "synthetic private question"}
        )
        assert result.isError and result.structuredContent
        error = result.structuredContent["error"]
        assert not error["retryable"] and "limit" in error["message"]
        assert result.meta and result.meta["bundlewalker/usage"]["requests"] == 1
        assert calls == 1 and await application.get_pending_review() is None


async def test_deterministic_search_reports_start_and_completion(
    application: WorkspaceApplication,
) -> None:
    events: list[float] = []

    async def progress(progress: float, total: float | None, message: str | None) -> None:
        events.append(progress)

    async with create_connected_server_and_client_session(
        create_mcp_server(application)
    ) as session:
        result = await session.call_tool(
            "search_concepts", {"query": "agents"}, progress_callback=progress
        )
    assert not result.isError
    assert events == [0.0, 1.0]
