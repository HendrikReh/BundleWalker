# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest
from click import unstyle
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from typer.testing import CliRunner

import bundlewalker.workflows.lint as lint_workflow
from bundlewalker.agents.common import AgentDependencies
from bundlewalker.agents.semantic_lint import AgentModel
from bundlewalker.agents.tools import read_concept
from bundlewalker.cli import app
from bundlewalker.domain import (
    Citation,
    CitedAnswer,
    FindingOrigin,
    LintFinding,
    OkfMetadata,
    Severity,
)
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.lint import BundleWorkspace
from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis
from bundlewalker.workspace import discover_workspace, initialize_workspace

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)
runner = CliRunner()


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, regenerate: bool) -> Path:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    (workspace.wiki_dir / "topics" / "agents.md").write_text(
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
    if regenerate:
        regenerate_indexes(workspace.wiki_dir)
    monkeypatch.chdir(workspace.root)
    return workspace.root


def test_lint_help_does_not_require_a_workspace() -> None:
    result = runner.invoke(app, ["lint", "--help"], catch_exceptions=False)
    output = unstyle(result.output)

    assert result.exit_code == 0, result.output
    assert "--semantic" in output
    assert "--model" in output


def test_a_command_works_on_the_main_thread_where_ctrl_c_reaches_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _workspace(tmp_path, monkeypatch, regenerate=True)
    lint_bundle = lint_workflow.lint_bundle
    threads: list[threading.Thread] = []

    def observed_lint(
        wiki_root: Path,
        workspace: BundleWorkspace | None = None,
    ) -> list[LintFinding]:
        threads.append(threading.current_thread())
        return lint_bundle(wiki_root, workspace)

    monkeypatch.setattr(lint_workflow, "lint_bundle", observed_lint)

    result = runner.invoke(app, ["lint"])

    assert result.exit_code == 0, result.output
    # A command runs one use case and exits: there is no other request to keep a loop free
    # for, and only the main thread is told about Ctrl-C.
    assert threads == [threading.main_thread()]


def test_plain_lint_reports_sorted_findings_and_exits_on_deterministic_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _workspace(tmp_path, monkeypatch, regenerate=False)
    before = _tree_bytes(root)

    result = runner.invoke(app, ["lint"])

    assert result.exit_code == 1, result.output
    assert result.output.index("INDEX001") < result.output.index("ORPHAN001")
    assert "deterministic" in result.output
    assert _tree_bytes(root) == before


def test_lint_cli_recovers_authenticated_swap_before_reporting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _workspace(tmp_path, monkeypatch, regenerate=True)
    discovered = discover_workspace(root)
    prepared = prepare_synthesis(
        discovered,
        AnsweredQuestion(
            answer=CitedAnswer(
                title="Interrupted lint fixture",
                body="Agents use tools [1].",
                citations=[Citation(number=1, concept_id="topics/agents")],
            ),
            read_ids=frozenset({"topics/agents"}),
        ),
        occurred_at=NOW,
    )
    expected_wiki = _tree_bytes(discovered.wiki_dir)
    manifest_path = prepared.transaction_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["phase"] = "swapping"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    discovered.wiki_dir.rename(prepared.backup_wiki)

    result = runner.invoke(app, ["lint"])

    assert result.exit_code == 0, result.output
    assert discovered.wiki_dir.is_dir()
    assert _tree_bytes(discovered.wiki_dir) == expected_wiki
    assert not prepared.transaction_dir.exists()


def test_semantic_lint_requires_a_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace(tmp_path, monkeypatch, regenerate=True)
    monkeypatch.delenv("BUNDLEWALKER_MODEL", raising=False)

    result = runner.invoke(app, ["lint", "--semantic"])

    assert result.exit_code == 2
    assert "--model MODEL" in result.output
    assert "BUNDLEWALKER_MODEL" in result.output


def test_semantic_findings_are_printed_but_do_not_control_exit_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _workspace(tmp_path, monkeypatch, regenerate=True)
    before = _tree_bytes(root)

    async def fake_runner(
        _model: AgentModel,
        dependencies: AgentDependencies,
        _deterministic_findings: tuple[LintFinding, ...],
    ) -> tuple[list[LintFinding], frozenset[str]]:
        read_result = read_concept(
            RunContext(deps=dependencies, model=TestModel(), usage=RunUsage()),
            "topics/agents",
        )
        assert "error" not in read_result
        return (
            [
                LintFinding(
                    origin=FindingOrigin.SEMANTIC,
                    severity=Severity.ERROR,
                    code="SEM-UNSUPPORTED",
                    path="topics/agents.md",
                    message="A claim needs stronger support.",
                    evidence_paths=["topics/agents"],
                )
            ],
            frozenset({"topics/agents"}),
        )

    monkeypatch.setattr(lint_workflow, "run_semantic_lint_agent", fake_runner)

    result = runner.invoke(app, ["lint", "--semantic", "--model", "test:model"])

    assert result.exit_code == 0, result.output
    assert "SEM-UNSUPPORTED" in result.output
    assert "semantic" in result.output
    assert "ORPHAN001" in result.output
    assert _tree_bytes(root) == before
