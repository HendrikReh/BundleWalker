# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""The command line's opt-in diagnostic output."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from click import unstyle
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel
from typer.testing import CliRunner

import bundlewalker.workflows.ask as ask_workflow
from bundlewalker.agents.common import AgentDependencies
from bundlewalker.agents.query import AgentModel, run_query_agent
from bundlewalker.cli import app
from bundlewalker.domain import CitedAnswer
from bundlewalker.workspace import initialize_workspace

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)
SECRET = "source-secret-that-must-not-survive"
runner = CliRunner()


@pytest.fixture
def blocked_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace whose transaction storage holds an entry that recovery refuses."""
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    entry = workspace.root / ".bundlewalker" / "transactions" / ("d" * 32)
    (entry / "prospective-wiki").mkdir(parents=True)
    monkeypatch.chdir(workspace.root)
    return workspace.root


def test_a_failure_has_no_traceback_by_default(blocked_workspace: Path) -> None:
    result = runner.invoke(app, ["lint"])

    assert result.exit_code == 1
    assert result.output.splitlines()[0] == "Error: transaction operation failed"
    assert "Traceback" not in result.output
    assert "DEBUG" not in result.output


@pytest.mark.parametrize(
    ("arguments", "environment"),
    [
        pytest.param(["--debug", "lint"], {}, id="flag"),
        pytest.param(["lint"], {"BUNDLEWALKER_DEBUG": "1"}, id="variable"),
    ],
)
def test_debug_shows_where_the_core_failure_came_from(
    blocked_workspace: Path,
    arguments: list[str],
    environment: dict[str, str],
) -> None:
    result = runner.invoke(app, arguments, env=environment)

    assert result.exit_code == 1
    lines = result.output.splitlines()
    assert lines[0] == (
        "DEBUG bundlewalker.application.errors: TransactionError: "
        "schema-v2 transaction authentication state is unavailable"
    )
    assert lines[1] == "Traceback (most recent call last):"
    assert any("bundlewalker/transactions/" in line for line in lines)
    assert "Error: transaction operation failed" in lines
    assert lines.index("Error: transaction operation failed") > 1


def test_debug_is_a_global_option_that_help_explains() -> None:
    result = runner.invoke(app, ["--help"])
    output = unstyle(result.output)

    assert result.exit_code == 0
    assert "--debug" in output
    assert "BUNDLEWALKER_DEBUG" in output


def test_debug_shows_a_discovery_failure_too(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)

    result = runner.invoke(app, ["--debug", "lint"])

    assert result.exit_code == 1
    assert "DEBUG bundlewalker.interfaces.cli: WorkspaceError: could not find" in result.output
    assert "Traceback (most recent call last):" in result.output
    assert result.output.splitlines()[-1].startswith("Error: could not find bundlewalker.toml")


def test_debug_never_shows_what_a_provider_said(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    monkeypatch.chdir(workspace.root)

    def fail(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        raise ModelHTTPError(401, "provider-model", body={"echo": SECRET})

    async def failing_provider(
        _model: AgentModel,
        dependencies: AgentDependencies,
        question: str,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        return await run_query_agent(FunctionModel(fail), dependencies, question)

    monkeypatch.setattr(ask_workflow, "run_query_agent", failing_provider)

    result = runner.invoke(
        app, ["--debug", "ask", f"What about {SECRET}?", "--model", "test:model"]
    )

    assert result.exit_code == 1
    assert "(ModelHTTPError, status 401)" in result.output
    assert "Traceback (most recent call last):" in result.output
    assert SECRET not in result.output
    assert "provider-model" not in result.output
    assert result.output.splitlines()[-2:] == [
        "Error: the model provider rejected the credentials or denied access to the model",
        "Detail: query agent could not produce an answer (ModelHTTPError, status 401)",
    ]
