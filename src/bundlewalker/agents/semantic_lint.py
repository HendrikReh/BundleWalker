# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from importlib import resources
from typing import TYPE_CHECKING, Annotated, Any, TypeAlias, cast

from pydantic import Field

from bundlewalker.agents.common import (
    AgentDependencies,
    AgentModel,
    frame_untrusted_data,
    import_model_library,
)
from bundlewalker.domain import MAX_SEMANTIC_FINDINGS, FindingOrigin, LintFinding
from bundlewalker.errors import AgentFailure, AgentRunError

if TYPE_CHECKING:
    # At run time the model library is reached through bundlewalker.agents.runtime, which
    # the functions below import when they are called: see that module.
    from pydantic_ai import Agent
    from pydantic_ai.output import OutputSpec

SemanticFindings: TypeAlias = Annotated[  # noqa: UP040 - PydanticAI needs runtime Annotated
    list[LintFinding],
    Field(max_length=MAX_SEMANTIC_FINDINGS),
]

_ALLOWED_CODES = frozenset(
    {
        "SEM-CONTRADICTION",
        "SEM-STALE",
        "SEM-UNSUPPORTED",
        "SEM-MISSING",
        "SEM-GAP",
    }
)


def create_semantic_lint_agent(
    model: AgentModel,
) -> Agent[AgentDependencies, SemanticFindings]:
    """Create the provider-neutral semantic reviewer with read-only knowledge tools."""
    from bundlewalker.agents.runtime import create_agent

    instructions = (
        resources.files("bundlewalker.agents.prompts")
        .joinpath("semantic-lint.md")
        .read_text(encoding="utf-8")
    )
    return create_agent(model, cast("OutputSpec[SemanticFindings]", SemanticFindings), instructions)


async def run_semantic_lint_agent(
    model: AgentModel,
    dependencies: AgentDependencies,
    deterministic_findings: tuple[LintFinding, ...],
) -> tuple[list[LintFinding], frozenset[str]]:
    """Run one advisory semantic pass and verify evidence against this run's reads."""
    await import_model_library()
    from bundlewalker.agents.runtime import run_agent

    previous_reads = frozenset(dependencies.read_ids)
    payload: dict[str, Any] = {
        "workspace_conventions": {
            "character_count": len(dependencies.conventions),
            "content": dependencies.conventions,
        },
        "root_index": {
            "character_count": len(dependencies.root_index),
            "content": dependencies.root_index,
        },
        "deterministic_lint_signals": {
            "count": len(deterministic_findings),
            "content": [finding.model_dump(mode="json") for finding in deterministic_findings],
        },
    }
    output = await run_agent(
        create_semantic_lint_agent(model),
        frame_untrusted_data(payload),
        dependencies,
        model=model,
        failure="semantic lint agent could not produce findings",
    )
    run_reads = frozenset(dependencies.read_ids).difference(previous_reads)
    return validate_semantic_findings(output, run_reads), run_reads


def validate_semantic_findings(
    findings: list[LintFinding],
    read_ids: frozenset[str],
) -> list[LintFinding]:
    """Normalize semantic origin and reject unsupported codes or unread evidence."""
    if len(findings) > MAX_SEMANTIC_FINDINGS:
        raise _rejected(
            f"semantic lint returned too many findings; maximum is {MAX_SEMANTIC_FINDINGS}"
        )
    validated: list[LintFinding] = []
    for finding in findings:
        if finding.code not in _ALLOWED_CODES:
            raise _rejected(f"semantic lint code is not allowed: {finding.code}")
        if not finding.evidence_paths:
            raise _rejected("semantic lint finding must include evidence paths")
        for evidence_path in finding.evidence_paths:
            if evidence_path not in read_ids:
                raise _rejected(f"semantic lint evidence path was not read: {evidence_path}")
        validated.append(finding.model_copy(update={"origin": FindingOrigin.SEMANTIC}))
    return validated


def _rejected(message: str) -> AgentRunError:
    return AgentRunError(message, reason=AgentFailure.OUTPUT_REJECTED)
