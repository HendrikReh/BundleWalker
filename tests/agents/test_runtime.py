# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""How an agent hands in its answer.

The model library knows more than one way and picks one by the model, so every test here runs a
model for which the library would pick JSON text, as it does for the current Claude models.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.profiles import ModelProfile

from bundlewalker.agents.common import AgentDependencies, AgentModel
from bundlewalker.agents.ingest import create_ingestion_agent
from bundlewalker.agents.query import create_query_agent, run_query_agent
from bundlewalker.agents.semantic_lint import create_semantic_lint_agent
from bundlewalker.domain import Citation, CitedAnswer, OkfMetadata
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.retrieval import LexicalRetriever
from bundlewalker.workspace import initialize_workspace

type Respond = Callable[[list[ModelMessage], AgentInfo], ModelResponse]

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)
PREFERS_JSON_TEXT = ModelProfile(
    default_structured_output_mode="native",
    supports_json_schema_output=True,
)


def _dependencies(tmp_path: Path) -> AgentDependencies:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    (workspace.wiki_dir / "topics" / "agents.md").write_text(
        render_document(
            OkfMetadata(type="Topic", title="Agents", description="Knowledge about agents."),
            "# Agents\n\nAgents can use tools.\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)
    repository = OkfRepository(workspace.wiki_dir)
    return AgentDependencies(
        repository=repository,
        retriever=LexicalRetriever(repository),
        conventions="Keep answers concise.",
        root_index=(workspace.wiki_dir / "index.md").read_text(encoding="utf-8"),
    )


def _model(respond: Respond) -> FunctionModel:
    return FunctionModel(respond, profile=PREFERS_JSON_TEXT)


@pytest.mark.parametrize(
    "create_agent",
    [create_ingestion_agent, create_query_agent, create_semantic_lint_agent],
)
async def test_every_agent_asks_for_its_answer_through_a_tool(
    create_agent: Callable[[AgentModel], Agent[AgentDependencies, Any]],
    tmp_path: Path,
) -> None:
    offered: list[str] = []

    def respond(_messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        offered.extend(tool.name for tool in info.output_tools)
        raise RuntimeError("seen enough")

    with pytest.raises(RuntimeError, match="seen enough"):
        await create_agent(_model(respond)).run("question", deps=_dependencies(tmp_path))

    assert offered == ["final_result"]


async def test_an_answer_that_comes_with_a_reading_call_ends_the_run(tmp_path: Path) -> None:
    expected = CitedAnswer(
        title="How agents use tools",
        body="Agents can use tools [1].",
        citations=[Citation(number=1, concept_id="topics/agents")],
    )
    answer = expected.model_dump(mode="json")
    requests = 0

    def respond(_messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal requests
        requests += 1
        tools = [tool.name for tool in info.output_tools]
        return ModelResponse(
            parts=[
                ToolCallPart(tool_name=tools[0], args=answer)
                if tools
                else TextPart(json.dumps(answer)),
                ToolCallPart(tool_name="read_concept", args={"concept_id": "topics/agents"}),
            ]
        )

    received, read_ids = await run_query_agent(
        _model(respond),
        _dependencies(tmp_path),
        "How do agents use tools?",
    )

    assert received == expected
    assert read_ids == frozenset({"topics/agents"})
    assert requests == 1
