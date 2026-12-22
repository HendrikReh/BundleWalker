# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Stand-ins for the model: what it would answer about the workspace that the tests build."""

from datetime import UTC, datetime

from bundlewalker.agents.common import AgentDependencies, AgentModel
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    CitedAnswer,
    ConceptType,
    DraftConcept,
    OkfDocument,
    OkfMetadata,
)
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.workspace import RawSource, Workspace

NOW = datetime(2026, 7, 17, 12, tzinfo=UTC)


def agents_answer(
    *,
    title: str = "Agent tools",
    body: str = "# Answer\n\nAgents can use tools [1].\n",
) -> CitedAnswer:
    return CitedAnswer(
        title=title,
        body=body,
        citations=[Citation(number=1, concept_id="topics/agents")],
    )


async def query_runner(
    model: AgentModel,
    dependencies: AgentDependencies,
    question: str,
) -> tuple[CitedAnswer, frozenset[str]]:
    assert model == "test:model"
    assert question == "What do agents use?"
    dependencies.read_ids.add("topics/agents")
    return agents_answer(), frozenset({"topics/agents"})


async def current_refresh_runner(
    model: AgentModel,
    dependencies: AgentDependencies,
    instruction: str,
    target: OkfDocument,
) -> tuple[CitedAnswer, frozenset[str]]:
    assert model == "test:model"
    assert instruction == "Refresh this answer"
    assert target.concept_id == "syntheses/current-agent-framework"
    dependencies.read_ids.add("topics/agents")
    return (
        CitedAnswer(
            title="Current Agent Framework",
            body="# Current answer\n\nAgents can use tools [1].\n",
            citations=[Citation(number=1, concept_id="topics/agents")],
        ),
        frozenset({"topics/agents"}),
    )


def write_refresh_target(
    workspace: Workspace,
    *,
    concept_id: str = "syntheses/current-agent-framework",
    concept_type: str = "Synthesis",
) -> None:
    path = workspace.wiki_dir / f"{concept_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_document(
            OkfMetadata(
                type=concept_type,
                title="Current Agent Framework",
                description="A maintained decision framework.",
                tags=["agents"],
                timestamp=NOW,
            ),
            "# Current answer\n\nAgents can use tools [1].\n\n"
            "# Citations\n\n[1] [Agents](/topics/agents.md)\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)


def ingestion_change_set(source: RawSource) -> ChangeSet:
    return ChangeSet(
        summary="Integrated notes.",
        source_sha256=source.sha256,
        drafts=[
            DraftConcept(
                operation=ChangeOperation.CREATE,
                path=source.concept_id,
                type=ConceptType.SOURCE,
                title="Notes",
                description="Notes from the incoming source.",
                tags=["notes"],
                body="# Notes\n\nThe source contains evidence [1].\n",
                citations=[
                    Citation(
                        number=1,
                        concept_id=source.concept_id,
                        start_line=1,
                        end_line=1,
                    )
                ],
            )
        ],
    )


async def ingestion_runner(
    model: AgentModel,
    _dependencies: AgentDependencies,
    source: RawSource,
) -> tuple[ChangeSet, frozenset[str]]:
    assert model == "test:model"
    return ingestion_change_set(source), frozenset()


def refreshed_answer() -> CitedAnswer:
    return CitedAnswer(
        title="Updated Agent Framework",
        body="# Updated answer\n\nCurrent evidence supports tool use [1].\n",
        citations=[Citation(number=1, concept_id="topics/agents")],
    )
