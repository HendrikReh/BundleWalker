# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest
from click import unstyle
from typer.testing import CliRunner

import bundlewalker.workflows.ask as ask_workflow
import bundlewalker.workflows.context as workflow_context
from bundlewalker import __version__
from bundlewalker.agents.common import AgentDependencies
from bundlewalker.agents.query import AgentModel
from bundlewalker.application import MAX_QUESTION_CHARACTERS
from bundlewalker.cli import app
from bundlewalker.domain import Citation, CitedAnswer, OkfDocument, OkfMetadata
from bundlewalker.errors import AgentFailure, AgentRunError
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.provenance import format_timestamp
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import get_pending_review
from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis
from bundlewalker.workspace import discover_workspace, initialize_workspace
from tests.runners import refreshed_answer
from tests.trees import tree_bytes

runner = CliRunner()
NOW = datetime(2026, 7, 16, 12, tzinfo=UTC)


def test_ask_help_does_not_require_a_workspace() -> None:
    result = runner.invoke(app, ["ask", "--help"], catch_exceptions=False)
    output = unstyle(result.output)
    normalized = " ".join(output.split())

    assert result.exit_code == 0, result.output
    assert "question <str>" in normalized
    assert "--model" in output
    assert "--save" in output
    assert "--refresh" in output
    assert "SYNTHESIS_ID" in output


@pytest.fixture
def cli_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    workspace = initialize_workspace(tmp_path / "knowledge")
    concept = workspace.wiki_dir / "topics" / "agents.md"
    concept.write_text(
        render_document(
            OkfMetadata(
                type="Topic",
                title="Agents",
                description="Knowledge about agents.",
            ),
            "# Agents\n\nAgents can use tools.\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)
    monkeypatch.chdir(workspace.root)
    return workspace.root


def _answer() -> CitedAnswer:
    return CitedAnswer(
        title="Agent Tool Use",
        body="# Answer\n\nAgents can use tools [1].\n",
        citations=[Citation(number=1, concept_id="topics/agents")],
    )


def _write_refresh_target(
    root: Path,
    *,
    concept_id: str = "syntheses/current-agent-framework",
    concept_type: str = "Synthesis",
) -> OkfDocument:
    target = root / "wiki" / f"{concept_id}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render_document(
            OkfMetadata.model_validate(
                {
                    "type": concept_type,
                    "title": "Current Agent Framework",
                    "description": "A maintained decision framework.",
                    "tags": ["agents", "decision-framework"],
                    "timestamp": NOW,
                    "owner": "hendrik",
                }
            ),
            "# Current answer\n\nAgents can use tools [1].\n\n"
            "# Citations\n\n[1] [Agents](/topics/agents.md)\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(root / "wiki")
    return OkfRepository(root / "wiki").get(concept_id)


def _install_refresh_runner(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[str],
    *,
    answer: CitedAnswer | None = None,
) -> None:
    async def fake_runner(
        model: AgentModel,
        dependencies: AgentDependencies,
        question: str,
        target: OkfDocument,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        calls.append(question)
        assert model == "test:model"
        assert target.concept_id == "syntheses/current-agent-framework"
        dependencies.read_ids.add("topics/agents")
        return answer or refreshed_answer(), frozenset({"topics/agents"})

    monkeypatch.setattr(ask_workflow, "run_refresh_query_agent", fake_runner)


def _install_runner(monkeypatch: pytest.MonkeyPatch, calls: list[str]) -> None:
    async def fake_runner(
        model: AgentModel,
        dependencies: AgentDependencies,
        question: str,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        calls.append(question)
        assert model == "test:model"
        dependencies.read_ids.add("topics/agents")
        return _answer(), frozenset({"topics/agents"})

    monkeypatch.setattr(ask_workflow, "run_query_agent", fake_runner)


def test_usage_is_opt_in_and_kept_off_standard_output(
    cli_workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.agents.budget import report_usage

    async def counted(
        model: AgentModel, dependencies: AgentDependencies, question: str
    ) -> tuple[CitedAnswer, frozenset[str]]:
        report_usage(requests=2, tools=3)
        dependencies.read_ids.add("topics/agents")
        return _answer(), frozenset({"topics/agents"})

    monkeypatch.setattr(ask_workflow, "run_query_agent", counted)
    monkeypatch.delenv("BUNDLEWALKER_USAGE", raising=False)
    args = ["ask", "How do agents use tools?", "--model", "test:model"]
    default = runner.invoke(app, args)
    enabled = runner.invoke(app, args, env={"BUNDLEWALKER_USAGE": "1"})
    assert default.exit_code == enabled.exit_code == 0
    assert default.stdout == enabled.stdout
    assert "Model usage" not in default.output
    assert enabled.stderr == "Model usage requests=2, tools=3\n"


def test_plain_ask_prints_answer_and_citations_without_writing(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    _install_runner(monkeypatch, calls)
    before = tree_bytes(cli_workspace)

    result = runner.invoke(
        app,
        ["ask", "How do agents use tools?", "--model", "test:model"],
    )

    assert result.exit_code == 0, result.output
    assert "Agents can use tools [1]." in result.output
    assert "# Citations" in result.output
    assert "[1] [Agents](/topics/agents.md)" in result.output
    assert "Apply these changes?" not in result.output
    assert calls == ["How do agents use tools?"]
    assert tree_bytes(cli_workspace) == before


@pytest.mark.parametrize(
    ("reason", "message"),
    [
        (
            AgentFailure.CREDENTIALS_REJECTED,
            "the model provider rejected the credentials or denied access to the model",
        ),
        (
            AgentFailure.PROVIDER_UNREACHABLE,
            "the model provider could not be reached; check the network connection",
        ),
        (
            AgentFailure.OUTPUT_REJECTED,
            "the model did not return a usable result; try again or use another model",
        ),
    ],
)
def test_a_failed_model_call_names_its_kind_and_exits_one(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    reason: AgentFailure,
    message: str,
) -> None:
    async def failing_runner(
        _model: AgentModel,
        _dependencies: AgentDependencies,
        _question: str,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        raise AgentRunError("query agent could not produce an answer (Failure)", reason=reason)

    monkeypatch.setattr(ask_workflow, "run_query_agent", failing_runner)
    before = tree_bytes(cli_workspace)

    result = runner.invoke(app, ["ask", "How do agents use tools?", "--model", "test:model"])

    assert result.exit_code == 1, result.output
    assert result.output.splitlines() == [
        f"Error: {message}",
        "Detail: query agent could not produce an answer (Failure)",
    ]
    assert tree_bytes(cli_workspace) == before


@pytest.mark.parametrize("confirmation", ["n\n", ""])
def test_ask_save_decline_discards_review_without_second_model_call(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    confirmation: str,
) -> None:
    calls: list[str] = []
    _install_runner(monkeypatch, calls)
    before_wiki = tree_bytes(cli_workspace / "wiki")

    result = runner.invoke(
        app,
        ["ask", "How do agents use tools?", "--model", "test:model", "--save", "--show-evidence"],
        input=confirmation,
    )

    assert result.exit_code == 0, result.output
    assert "Agents can use tools [1]." in result.output
    assert "[1] unverified" in result.output
    assert "Saved synthesis: Agent Tool Use" in result.output
    assert "--- wiki/" in result.output and "+++ wiki/" in result.output
    assert "No changes applied." in result.output
    assert calls == ["How do agents use tools?"]
    assert tree_bytes(cli_workspace / "wiki") == before_wiki
    assert not list((cli_workspace / ".bundlewalker" / "transactions").glob("*"))


def test_ask_save_accepts_review_without_second_model_call(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    _install_runner(monkeypatch, calls)

    result = runner.invoke(
        app,
        ["ask", "How do agents use tools?", "--model", "test:model", "--save"],
        input="y\n",
    )

    assert result.exit_code == 0, result.output
    assert calls == ["How do agents use tools?"]
    synthesis = cli_workspace / "wiki" / "syntheses" / "agent-tool-use.md"
    assert synthesis.is_file()
    text = synthesis.read_text(encoding="utf-8")
    assert "Agents can use tools [^bw-816d57a1c386e484]." in text
    assert "[^bw-816d57a1c386e484]: [Agents](/topics/agents.md)" in text
    assert "Saved synthesis: Agent Tool Use" in (cli_workspace / "wiki" / "log.md").read_text(
        encoding="utf-8"
    )


def test_ask_cli_sanitizes_injected_raw_line_spans(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unsafe = CitedAnswer.model_construct(
        title="Unsafe spans",
        body="Agents can use tools [1].",
        citations=[Citation(number=1, concept_id="topics/agents", start_line=1, end_line=2)],
    )

    async def fake_runner(
        _model: AgentModel,
        dependencies: AgentDependencies,
        _question: str,
    ) -> tuple[CitedAnswer, frozenset[str]]:
        dependencies.read_ids.add("topics/agents")
        return unsafe, frozenset({"topics/agents"})

    monkeypatch.setattr(ask_workflow, "run_query_agent", fake_runner)

    result = runner.invoke(app, ["ask", "Question?", "--model", "test:model"])

    assert result.exit_code == 1
    assert "line spans" in result.output
    assert "raw lines 1" not in result.output


def test_ask_save_and_refresh_are_mutually_exclusive_before_model_or_staging(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    model_resolutions: list[tuple[str | None, Mapping[str, str]]] = []

    def unexpected_model_resolution(
        explicit_model: str | None,
        environment: Mapping[str, str],
    ) -> str:
        model_resolutions.append((explicit_model, environment))
        raise AssertionError("model resolution must not run")

    _install_refresh_runner(monkeypatch, calls)
    monkeypatch.setattr(workflow_context, "resolve_model", unexpected_model_resolution)
    before = tree_bytes(cli_workspace)

    result = runner.invoke(
        app,
        [
            "ask",
            "Refresh this synthesis.",
            "--model",
            "test:model",
            "--save",
            "--refresh",
            "syntheses/current-agent-framework",
        ],
    )

    assert result.exit_code == 2
    assert "mutually exclusive" in result.output
    assert calls == []
    assert model_resolutions == []
    assert tree_bytes(cli_workspace) == before
    assert not (cli_workspace / ".bundlewalker").exists()


@pytest.mark.parametrize(
    ("target_id", "write_target", "expected"),
    [
        ("Synthesis/Not-Canonical", False, "canonical Synthesis concept ID"),
        ("syntheses/missing", False, "does not exist"),
        ("syntheses/not-a-synthesis", True, "is not a Synthesis"),
    ],
)
def test_ask_refresh_rejects_invalid_target_before_model_or_staging(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    target_id: str,
    write_target: bool,
    expected: str,
) -> None:
    if write_target:
        _write_refresh_target(
            cli_workspace,
            concept_id=target_id,
            concept_type="Topic",
        )
    calls: list[str] = []
    model_resolutions: list[tuple[str | None, Mapping[str, str]]] = []

    def unexpected_model_resolution(
        explicit_model: str | None,
        environment: Mapping[str, str],
    ) -> str:
        model_resolutions.append((explicit_model, environment))
        raise AssertionError("model resolution must not run")

    _install_refresh_runner(monkeypatch, calls)
    monkeypatch.setattr(workflow_context, "resolve_model", unexpected_model_resolution)
    before = tree_bytes(cli_workspace)

    result = runner.invoke(
        app,
        [
            "ask",
            "Refresh this synthesis.",
            "--model",
            "test:model",
            "--refresh",
            target_id,
        ],
    )

    assert result.exit_code == 2
    assert expected in result.output
    assert calls == []
    assert model_resolutions == []
    assert tree_bytes(cli_workspace) == before
    assert not (cli_workspace / ".bundlewalker").exists()


@pytest.mark.parametrize("confirmation", ["n\n", ""])
def test_ask_refresh_decline_or_interruption_discards_replacement(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    confirmation: str,
) -> None:
    target = _write_refresh_target(cli_workspace)
    calls: list[str] = []
    _install_refresh_runner(monkeypatch, calls)
    before_wiki = tree_bytes(cli_workspace / "wiki")

    result = runner.invoke(
        app,
        [
            "ask",
            "Refresh this synthesis.",
            "--model",
            "test:model",
            "--refresh",
            target.concept_id,
            "--show-evidence",
        ],
        input=confirmation,
    )

    assert result.exit_code == 0, result.output
    assert "Current evidence supports tool use [1]." in result.output
    assert "[1] unverified" in result.output
    assert "Refreshed synthesis: Updated Agent Framework" in result.output
    assert "--- wiki/syntheses/current-agent-framework.md" in result.output
    assert "+++ wiki/syntheses/current-agent-framework.md" in result.output
    assert "No changes applied." in result.output
    assert calls == ["Refresh this synthesis."]
    assert tree_bytes(cli_workspace / "wiki") == before_wiki
    assert not list((cli_workspace / ".bundlewalker" / "transactions").glob("*"))


def test_ask_refresh_accepts_in_place_and_preserves_metadata_extensions(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = _write_refresh_target(cli_workspace)
    calls: list[str] = []
    _install_refresh_runner(monkeypatch, calls)

    result = runner.invoke(
        app,
        [
            "ask",
            "Refresh this synthesis.",
            "--model",
            "test:model",
            "--refresh",
            target.concept_id,
        ],
        input="y\n",
    )

    assert result.exit_code == 0, result.output
    assert calls == ["Refresh this synthesis."]
    assert "Changes applied." in result.output
    refreshed = OkfRepository(cli_workspace / "wiki").get(target.concept_id)
    assert refreshed.path == target.path
    assert refreshed.metadata.title == "Updated Agent Framework"
    assert refreshed.metadata.description == "A maintained decision framework."
    assert refreshed.metadata.tags == ["agents", "decision-framework"]
    assert refreshed.metadata.timestamp is not None
    assert refreshed.metadata.model_extra == {
        "generated": {
            "by": f"bundlewalker/{__version__}",
            "at": format_timestamp(refreshed.metadata.timestamp),
        },
        "sources": [
            {"id": "bw-816d57a1c386e484", "resource": "/topics/agents.md", "title": "Agents"}
        ],
        "owner": "hendrik",
    }
    assert "Current evidence supports tool use [^bw-816d57a1c386e484]." in refreshed.body
    assert "[^bw-816d57a1c386e484]: [Agents](/topics/agents.md)" in refreshed.body
    assert "Refreshed synthesis: Updated Agent Framework" in (
        cli_workspace / "wiki" / "log.md"
    ).read_text(encoding="utf-8")


def test_ask_equivalent_refresh_reports_no_op_without_prompt_or_staging(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = _write_refresh_target(cli_workspace)
    answer = CitedAnswer(
        title="Current Agent Framework",
        body="# Current answer\n\nAgents can use tools [1].\n",
        citations=[Citation(number=1, concept_id="topics/agents")],
    )
    calls: list[str] = []
    _install_refresh_runner(monkeypatch, calls, answer=answer)
    render_calls: list[CitedAnswer] = []
    original_render = ask_workflow.render_cited_answer

    def tracking_render(answered: CitedAnswer, documents: Mapping[str, OkfDocument]) -> str:
        render_calls.append(answered)
        return original_render(answered, documents)

    monkeypatch.setattr(ask_workflow, "render_cited_answer", tracking_render)
    before = tree_bytes(cli_workspace)

    result = runner.invoke(
        app,
        [
            "ask",
            "Refresh this synthesis.",
            "--model",
            "test:model",
            "--refresh",
            target.concept_id,
        ],
    )

    assert result.exit_code == 0, result.output
    assert "Synthesis is already current; no changes applied." in result.output
    assert "Apply these changes?" not in result.output
    assert calls == ["Refresh this synthesis."]
    assert render_calls == [answer]
    assert tree_bytes(cli_workspace) == before
    assert not (cli_workspace / ".bundlewalker").exists()


@pytest.mark.parametrize(
    ("question", "concept_id", "target_type", "expected_message"),
    [
        (" ", "syntheses/current-agent-framework", "Synthesis", "question must not be empty"),
        (
            "x" * (MAX_QUESTION_CHARACTERS + 1),
            "syntheses/current-agent-framework",
            "Synthesis",
            "refresh instruction exceeds the supported limit",
        ),
        (
            "Refresh this synthesis.",
            "syntheses/missing",
            None,
            "refresh target does not exist",
        ),
        (
            "Refresh this synthesis.",
            "syntheses/not-a-synthesis",
            "Topic",
            "refresh target is not a Synthesis",
        ),
    ],
    ids=["empty", "oversized", "missing-target", "wrong-target-type"],
)
def test_ask_refresh_validation_precedes_pending_review_through_cli(
    cli_workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    question: str,
    concept_id: str,
    target_type: str | None,
    expected_message: str,
) -> None:
    if target_type is not None:
        _write_refresh_target(
            cli_workspace,
            concept_id=concept_id,
            concept_type=target_type,
        )
    workspace = discover_workspace(cli_workspace)
    prepare_synthesis(
        workspace,
        AnsweredQuestion(answer=_answer(), read_ids=frozenset({"topics/agents"})),
        occurred_at=NOW,
    )
    pending = get_pending_review(workspace)
    assert pending is not None
    runner_calls: list[str] = []
    model_resolutions: list[tuple[str | None, Mapping[str, str]]] = []

    def unexpected_model_resolution(
        explicit_model: str | None,
        environment: Mapping[str, str],
    ) -> str:
        model_resolutions.append((explicit_model, environment))
        raise AssertionError("invalid refresh resolved a model")

    _install_refresh_runner(monkeypatch, runner_calls)
    monkeypatch.setattr(workflow_context, "resolve_model", unexpected_model_resolution)

    result = runner.invoke(
        app,
        [
            "ask",
            question,
            "--model",
            "test:model",
            "--refresh",
            concept_id,
        ],
    )

    assert result.exit_code == 2
    assert expected_message in result.output
    assert "pending review" not in result.output.casefold()
    assert runner_calls == []
    assert model_resolutions == []
    current = get_pending_review(workspace)
    assert current is not None
    assert current.review_id == pending.review_id


@pytest.mark.parametrize("current_only", [True, False])
def test_evidence_matches_answer_even_after_page_is_edited_and_verified(
    cli_workspace: Path, monkeypatch: pytest.MonkeyPatch, current_only: bool
) -> None:
    from typing import Any

    import typer

    from bundlewalker.okf.documents import document_digest
    from tests.interfaces.test_agent_access import verify

    _install_runner(monkeypatch, [])
    ws = discover_workspace(cli_workspace)
    page = ws.wiki_dir / "topics/agents.md"
    original = document_digest(page.read_bytes())
    echo = typer.echo

    def after_answer(message: Any = None, **kwargs: Any) -> None:
        echo(message, **kwargs)
        if "Agents can use tools" in str(message):
            page.write_text(page.read_text().replace("can use", "cannot use"))
            verify(ws, page)

    monkeypatch.setattr(typer, "echo", after_answer)
    result = runner.invoke(
        app,
        [
            "ask",
            "What can agents do?",
            "--model",
            "test:model",
            "--show-evidence",
            *(["--current-only"] if current_only else []),
        ],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.output
    assert "cannot use" in page.read_text()
    assert "[1] unverified" in result.output
    assert original in result.output
    assert "checked at" in result.output
    assert "human-reviewed" not in result.output
