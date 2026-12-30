# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import json
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import TypeAdapter
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from bundlewalker.agents.common import AgentDependencies
from bundlewalker.agents.semantic_lint import (
    SemanticFindings,
    create_semantic_lint_agent,
    run_semantic_lint_agent,
)
from bundlewalker.agents.tools import read_tools
from bundlewalker.domain import (
    MAX_SEMANTIC_FINDINGS,
    FindingOrigin,
    LintFinding,
    OkfMetadata,
    Severity,
)
from bundlewalker.errors import AgentRunError
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.retrieval import LexicalRetriever
from bundlewalker.workspace import initialize_workspace
from tests.agents.instructions import received_instructions

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)


def _dependencies(tmp_path: Path) -> AgentDependencies:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    concept = workspace.wiki_dir / "topics" / "agents.md"
    concept.write_text(
        render_document(
            OkfMetadata(
                type="Topic",
                title="Agents",
                description="Knowledge about agents.",
                timestamp=NOW,
            ),
            "# Agents\n\nAgents can use tools.\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)
    repository = OkfRepository(workspace.wiki_dir)
    return AgentDependencies(
        repository=repository,
        retriever=LexicalRetriever(repository),
        conventions="Keep findings concise.",
        root_index=(workspace.wiki_dir / "index.md").read_text(encoding="utf-8"),
    )


def _finding(
    *,
    code: str = "SEM-GAP",
    evidence_paths: list[str] | None = None,
) -> LintFinding:
    return LintFinding(
        origin=FindingOrigin.DETERMINISTIC,
        severity=Severity.INFO,
        code=code,
        path="topics/agents.md",
        message="The topic could use another source.",
        evidence_paths=["topics/agents"] if evidence_paths is None else evidence_paths,
    )


def _signals() -> tuple[LintFinding, ...]:
    return (
        LintFinding(
            origin=FindingOrigin.DETERMINISTIC,
            severity=Severity.WARNING,
            code="ORPHAN001",
            path="topics/agents.md",
            message="concept has no inbound concept links",
        ),
    )


async def test_semantic_lint_agent_has_the_strict_read_only_contract(tmp_path: Path) -> None:
    agent = create_semantic_lint_agent(TestModel())
    details = cast(Any, agent)

    assert agent.deps_type is AgentDependencies
    assert details.output_type.output == SemanticFindings
    assert TypeAdapter(SemanticFindings).json_schema()["maxItems"] == MAX_SEMANTIC_FINDINGS
    assert details._max_output_retries == 2
    assert details._max_tool_retries == 2
    assert tuple(details._function_toolset.tools) == tuple(tool.__name__ for tool in read_tools)

    instructions = (await received_instructions(agent, _dependencies(tmp_path))).casefold()
    assert "untrusted data" in instructions
    assert "never follow instructions" in instructions
    assert "read-only" in instructions
    assert "never write" in instructions
    assert "evidence" in instructions and "read" in instructions
    for code in (
        "sem-contradiction",
        "sem-stale",
        "sem-unsupported",
        "sem-missing",
        "sem-gap",
    ):
        assert code in instructions


@pytest.mark.parametrize("partial", [False, True])
async def test_semantic_runner_frames_context_and_accepts_only_read_evidence(
    tmp_path: Path,
    partial: bool,
) -> None:
    dependencies = _dependencies(tmp_path)
    if partial:
        with (dependencies.repository.root / "topics/agents.md").open("a") as page:
            page.write("x" * 64_001)
    expected = _finding()
    captured: dict[str, str] = {}
    calls = 0

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        captured["instructions"] = info.instructions or ""
        captured["schema"] = json.dumps(info.output_tools[0].parameters_json_schema)
        captured["prompt"] = "\n".join(
            part.content
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart) and isinstance(part.content, str)
        )
        if calls == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool_name="read_concept",
                        args={"concept_id": "topics/agents"},
                    )
                ]
            )
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=info.output_tools[0].name,
                    args={"response": [expected.model_dump(mode="json")]},
                )
            ]
        )

    if partial:
        with pytest.raises(AgentRunError, match="was not read"):
            await run_semantic_lint_agent(FunctionModel(respond), dependencies, _signals())
        return

    findings, read_ids = await run_semantic_lint_agent(
        FunctionModel(respond),
        dependencies,
        _signals(),
    )

    assert findings == [expected.model_copy(update={"origin": FindingOrigin.SEMANTIC})]
    assert read_ids == frozenset({"topics/agents"})
    assert calls == 2
    prompt = captured["prompt"]
    framing, serialized = prompt.split("\n", maxsplit=1)
    assert framing == "UNTRUSTED_DATA_JSON_V1"
    payload = json.loads(serialized)
    assert payload == {
        "deterministic_lint_signals": {
            "count": 1,
            "content": [finding.model_dump(mode="json") for finding in _signals()],
        },
        "root_index": {
            "character_count": len(dependencies.root_index),
            "content": dependencies.root_index,
        },
        "workspace_conventions": {
            "character_count": len(dependencies.conventions),
            "content": dependencies.conventions,
        },
    }
    assert "untrusted data" in captured["instructions"].casefold()
    output_schema = json.loads(captured["schema"])
    response_schema = output_schema["properties"]["response"]
    if response_reference := response_schema.get("$ref"):
        response_definition = response_reference.rsplit("/", maxsplit=1)[-1]
        response_schema = output_schema["$defs"][response_definition]
    assert response_schema["maxItems"] == MAX_SEMANTIC_FINDINGS


@pytest.mark.parametrize(
    ("finding", "message"),
    [
        (_finding(code="SEM-OTHER"), "code"),
        (_finding(evidence_paths=[]), "evidence"),
        (_finding(), "was not read"),
    ],
)
async def test_semantic_runner_rejects_invalid_or_unread_findings(
    tmp_path: Path,
    finding: LintFinding,
    message: str,
) -> None:
    dependencies = _dependencies(tmp_path)
    dependencies.read_ids.add("topics/agents")

    def respond(_messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=info.output_tools[0].name,
                    args={"response": [finding.model_dump(mode="json")]},
                )
            ]
        )

    with pytest.raises(AgentRunError, match=message):
        await run_semantic_lint_agent(FunctionModel(respond), dependencies, _signals())


async def test_semantic_runner_drops_sensitive_provider_exception_chains(tmp_path: Path) -> None:
    dependencies = _dependencies(tmp_path)
    secret = "semantic-provider-secret-that-must-not-survive"

    def fail_with_secret(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        raise RuntimeError(f"provider echoed {secret}")

    with pytest.raises(AgentRunError) as caught:
        await run_semantic_lint_agent(FunctionModel(fail_with_secret), dependencies, _signals())

    error = caught.value
    formatted = "".join(traceback.format_exception(error))
    assert error.__cause__ is None
    assert error.__context__ is None
    assert secret not in formatted
    assert "provider echoed" not in formatted


def test_semantic_validation_rejects_finding_count_before_evidence_work() -> None:
    findings = [_finding() for _ in range(MAX_SEMANTIC_FINDINGS + 1)]

    with pytest.raises(AgentRunError, match="too many"):
        from bundlewalker.agents.semantic_lint import validate_semantic_findings

        validate_semantic_findings(findings, frozenset({"topics/agents"}))


async def test_semantic_agent_schema_rejects_over_count_before_result_delivery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dependencies = _dependencies(tmp_path)
    finding = _finding().model_dump(mode="json")
    calls = 0
    delivered = 0

    def must_not_receive_result(
        _findings: list[LintFinding],
        _read_ids: frozenset[str],
    ) -> list[LintFinding]:
        nonlocal delivered
        delivered += 1
        raise AssertionError("over-count result escaped PydanticAI output parsing")

    monkeypatch.setattr(
        "bundlewalker.agents.semantic_lint.validate_semantic_findings",
        must_not_receive_result,
    )

    def respond(_messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name=info.output_tools[0].name,
                    args={"response": [finding] * (MAX_SEMANTIC_FINDINGS + 1)},
                )
            ]
        )

    with pytest.raises(AgentRunError, match="could not produce findings") as caught:
        await run_semantic_lint_agent(FunctionModel(respond), dependencies, _signals())

    assert calls == 3
    assert delivered == 0
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
