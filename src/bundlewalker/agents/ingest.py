# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

from importlib import resources
from typing import TYPE_CHECKING, Any

from bundlewalker.agents.common import (
    AgentDependencies,
    AgentModel,
    frame_untrusted_data,
    import_model_library,
)
from bundlewalker.changes import ChangeValidationContext, validate_change_set
from bundlewalker.domain import ChangeSet
from bundlewalker.errors import ChangeSetError
from bundlewalker.workspace import RawSource

if TYPE_CHECKING:
    # At run time the model library is reached through bundlewalker.agents.runtime, which
    # the functions below import when they are called: see that module.
    from pydantic_ai import Agent, RunContext


def create_ingestion_agent(model: AgentModel) -> Agent[AgentDependencies, ChangeSet]:
    """Create the provider-neutral ingestion agent with read-only knowledge tools."""
    from bundlewalker.agents.runtime import create_agent

    instructions = (
        resources.files("bundlewalker.agents.prompts")
        .joinpath("ingest.md")
        .read_text(encoding="utf-8")
    )
    return create_agent(model, ChangeSet, instructions)


async def run_ingestion_agent(
    model: AgentModel,
    dependencies: AgentDependencies,
    source: RawSource,
) -> tuple[ChangeSet, frozenset[str]]:
    """Run one ingestion proposal and return its read-history snapshot."""
    await import_model_library()
    from bundlewalker.agents.runtime import retry_with, run_agent

    numbered_source = "\n".join(
        f"{number:06d} | {line}" for number, line in enumerate(source.text.splitlines(), start=1)
    )
    payload: dict[str, Any] = {
        "workspace_conventions": {
            "character_count": len(dependencies.conventions),
            "content": dependencies.conventions,
        },
        "root_index": {
            "character_count": len(dependencies.root_index),
            "content": dependencies.root_index,
        },
        "numbered_source": {
            "character_count": len(numbered_source),
            "concept_id": source.concept_id,
            "content": numbered_source,
            "sha256": source.sha256,
        },
    }
    prompt = frame_untrusted_data(payload)
    agent = create_ingestion_agent(model)

    @agent.output_validator
    def validate_ingestion_output(  # pyright: ignore[reportUnusedFunction]
        ctx: RunContext[AgentDependencies],
        output: ChangeSet,
    ) -> ChangeSet:
        context = ChangeValidationContext(
            mode="ingest",
            repository=ctx.deps.repository,
            readable_concepts=frozenset(ctx.deps.read_ids),
            source=source,
        )
        try:
            validate_change_set(output, context)
        except ChangeSetError as exc:
            raise retry_with(str(exc)) from None
        return output

    change_set = await run_agent(
        agent,
        prompt,
        dependencies,
        model=model,
        failure="ingestion agent could not produce a proposal",
    )
    return change_set, frozenset(dependencies.read_ids)
