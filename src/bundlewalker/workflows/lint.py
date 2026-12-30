# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Literal

from bundlewalker.agents.common import AgentDependencies, AgentModel
from bundlewalker.agents.semantic_lint import (
    run_semantic_lint_agent,
    validate_semantic_findings,
)
from bundlewalker.changes import require_unchanged_reads
from bundlewalker.coordination import off_event_loop
from bundlewalker.domain import LintFinding, OkfDocument, Severity
from bundlewalker.errors import AgentRunError, OkfError
from bundlewalker.okf.findings import finding_order
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.snapshot import consistent_tree, optional_tree
from bundlewalker.transactions import recover_transactions
from bundlewalker.workflows.context import (
    agent_dependencies,
    chosen_model,
    validate_repository_path,
)
from bundlewalker.workspace import Workspace

type SemanticLintRunner = Callable[
    [AgentModel, AgentDependencies, tuple[LintFinding, ...]],
    Awaitable[tuple[list[LintFinding], frozenset[str]]],
]


@dataclass(frozen=True, slots=True)
class LintRun:
    findings: tuple[LintFinding, ...]
    deterministic_has_errors: bool


@dataclass(frozen=True, slots=True)
class _SemanticPass:
    """The deterministic result and what a model needs to look at the wiki after it."""

    findings: tuple[LintFinding, ...]
    has_errors: bool
    model: AgentModel
    dependencies: AgentDependencies
    audited_reads: set[str]


async def run_lint(
    workspace: Workspace,
    *,
    semantic: bool,
    explicit_model: str | None,
    environment: Mapping[str, str] | None = None,
    runner: SemanticLintRunner | None = None,
    profile: Literal["workspace", "okf"] = "workspace",
) -> LintRun:
    """Run deterministic lint and, when requested, one read-only semantic pass.

    Only the model call runs on the event loop. The deterministic lint and everything else
    that reads the workspace runs on a worker thread.
    """
    deterministic = await off_event_loop(
        workspace,
        partial(_deterministic_lint, workspace, semantic, explicit_model, environment, profile),
    )
    if isinstance(deterministic, LintRun):
        return deterministic
    selected_runner = runner if runner is not None else run_semantic_lint_agent
    semantic_findings, reported_reads = await selected_runner(
        deterministic.model,
        deterministic.dependencies,
        deterministic.findings,
    )
    actual_reads = frozenset(deterministic.dependencies.read_ids)
    independent_reads = frozenset(deterministic.audited_reads)
    if not reported_reads == actual_reads == independent_reads:
        raise AgentRunError(
            "semantic lint runner read history does not match the independent read audit"
        )
    if deterministic.dependencies.read_revisions:
        revisions = frozenset(deterministic.dependencies.read_revisions)

        def recheck() -> None:
            with consistent_tree(workspace.wiki_dir):
                require_unchanged_reads(revisions, OkfRepository(workspace.wiki_dir).get)

        await off_event_loop(workspace, recheck)
    validated_semantic = validate_semantic_findings(
        semantic_findings, independent_reads & deterministic.dependencies.complete_ids
    )
    return _lint_run(
        (*deterministic.findings, *validated_semantic),
        deterministic.has_errors,
    )


def _deterministic_lint(
    workspace: Workspace,
    semantic: bool,
    explicit_model: str | None,
    environment: Mapping[str, str] | None,
    profile: Literal["workspace", "okf"],
) -> LintRun | _SemanticPass:
    """Lint without a model; return the finished run unless a semantic pass is to follow."""
    recover_transactions(workspace)
    originals = optional_tree(workspace.raw_dir) if profile == "workspace" else nullcontext()
    with consistent_tree(workspace.wiki_dir), originals:
        deterministic_findings = tuple(
            lint_bundle(workspace.wiki_dir, workspace)
            if profile == "workspace"
            else lint_bundle(workspace.wiki_dir, workspace, profile="okf")
        )
        deterministic_has_errors = has_errors(deterministic_findings)
        if not semantic:
            return _lint_run(deterministic_findings, deterministic_has_errors)

        model = chosen_model(explicit_model, environment)
        if _deterministic_parsing_is_unusable(deterministic_findings):
            return _lint_run(deterministic_findings, deterministic_has_errors)

        validate_repository_path(workspace)
        repository, audited_reads = _audited_repository(workspace.wiki_dir)
        try:
            repository.scan()
        except OkfError:
            return _lint_run(deterministic_findings, deterministic_has_errors)

        return _SemanticPass(
            findings=deterministic_findings,
            has_errors=deterministic_has_errors,
            model=model,
            dependencies=agent_dependencies(workspace, repository),
            audited_reads=audited_reads,
        )


def _audited_repository(root: Path) -> tuple[OkfRepository, set[str]]:
    audited_reads: set[str] = set()

    class AuditedRepository(OkfRepository):
        def get(self, concept_id: str) -> OkfDocument:
            document = super().get(concept_id)
            audited_reads.add(document.concept_id)
            return document

    return AuditedRepository(root), audited_reads


def _deterministic_parsing_is_unusable(findings: tuple[LintFinding, ...]) -> bool:
    return any(
        finding.code == "OKF001" and finding.severity is Severity.ERROR for finding in findings
    )


def _lint_run(
    findings: tuple[LintFinding, ...],
    deterministic_has_errors: bool,
) -> LintRun:
    return LintRun(
        findings=tuple(sorted(findings, key=finding_order)),
        deterministic_has_errors=deterministic_has_errors,
    )
