# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What the model-backed commands say when the selected model cannot be set up."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bundlewalker.cli import app
from bundlewalker.domain import OkfMetadata
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.workspace import initialize_workspace

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)
SYNTHESIS_ID = "syntheses/current-agent-framework"
MISSING_KEY = "the agent model needs the OPENAI_API_KEY environment variable"
UNKNOWN_MODEL = "the agent model name is not known; check --model or BUNDLEWALKER_MODEL"
runner = CliRunner()


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


@pytest.fixture
def workspace_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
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
    synthesis = workspace.wiki_dir / f"{SYNTHESIS_ID}.md"
    synthesis.parent.mkdir(parents=True, exist_ok=True)
    synthesis.write_text(
        render_document(
            OkfMetadata(
                type="Synthesis",
                title="Current Agent Framework",
                description="A maintained decision framework.",
                timestamp=NOW,
            ),
            "# Current answer\n\nAgents can use tools [1].\n\n"
            "# Citations\n\n[1] [Agents](/topics/agents.md)\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)
    (tmp_path / "notes.txt").write_text("Agents can use tools.\n", encoding="utf-8")
    monkeypatch.chdir(workspace.root)
    for name in ("BUNDLEWALKER_MODEL", "OPENAI_API_KEY", "OPENAI_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    return workspace.root


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(["ingest", "../notes.txt"], id="ingest"),
        pytest.param(["ask", "What do agents use?"], id="ask"),
        pytest.param(["ask", "What do agents use?", "--save"], id="ask-save"),
        pytest.param(["ask", "Refresh this.", "--refresh", SYNTHESIS_ID], id="ask-refresh"),
        pytest.param(["lint", "--semantic"], id="lint-semantic"),
    ],
)
@pytest.mark.parametrize(
    ("model", "message"),
    [
        pytest.param("openai:gpt-4o", MISSING_KEY, id="missing-key"),
        pytest.param("gpt-4o", UNKNOWN_MODEL, id="no-provider"),
        pytest.param("nonsense:model", UNKNOWN_MODEL, id="unknown-provider"),
    ],
)
def test_a_model_that_cannot_be_set_up_is_a_configuration_error(
    workspace_root: Path,
    command: list[str],
    model: str,
    message: str,
) -> None:
    before = _tree_bytes(workspace_root)

    result = runner.invoke(app, [*command, "--model", model])

    assert result.exit_code == 2, result.output
    assert isinstance(result.exception, SystemExit)
    assert f"Error: {message}" in result.output.splitlines()
    assert "Traceback" not in result.output
    assert _tree_bytes(workspace_root) == before


def test_the_model_from_the_environment_is_reported_the_same_way(
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BUNDLEWALKER_MODEL", "openai:gpt-4o")

    result = runner.invoke(app, ["ask", "What do agents use?"])

    assert result.exit_code == 2, result.output
    assert f"Error: {MISSING_KEY}" in result.output.splitlines()
