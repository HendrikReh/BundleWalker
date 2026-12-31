# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

import anyio
import pytest
from mcp import ClientSession, types
from mcp.client.stdio import StdioServerParameters, stdio_client
from pydantic import AnyUrl

from bundlewalker.application import WorkspaceApplication
from bundlewalker.coordination import prompt_thread_switches
from bundlewalker.domain import Citation, CitedAnswer, OkfMetadata
from bundlewalker.interfaces import mcp as mcp_module
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.transactions import discard_pending_review, get_pending_review
from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis
from bundlewalker.workspace import Workspace, initialize_workspace

NOW = datetime(2026, 7, 17, 12, tzinfo=UTC)
PROJECT_ROOT = Path(__file__).parents[2]
STDIO_TIMEOUT_SECONDS = 15


def _captured_text(stream: TextIO) -> str:
    stream.seek(0)
    return stream.read()


def _workspace(tmp_path: Path) -> Workspace:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    concept_path = workspace.wiki_dir / "topics" / "agents.md"
    concept_path.write_text(
        render_document(
            OkfMetadata(
                type="Topic",
                title="Agents",
                description="Knowledge about agents.",
                tags=["agents"],
                timestamp=NOW,
            ),
            "# Agents\n\nAgents can use tools.\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)
    return workspace


def _parameters(
    *,
    workspace: Workspace | None = None,
    cwd: Path | None = None,
) -> StdioServerParameters:
    arguments = ["-m", "bundlewalker.interfaces.mcp"]
    if workspace is not None:
        arguments.extend(["--workspace", str(workspace.root)])
    return StdioServerParameters(
        command=sys.executable,
        args=arguments,
        env=os.environ.copy(),
        cwd=cwd,
    )


def _console_parameters(workspace: Workspace) -> StdioServerParameters:
    return StdioServerParameters(
        command="uv",
        args=[
            "run",
            # uv tells what it does when the project has changed since it was last installed.
            "--quiet",
            "--project",
            str(PROJECT_ROOT),
            "bundlewalker-mcp",
            "--workspace",
            str(workspace.root),
        ],
        env=os.environ.copy(),
        cwd=PROJECT_ROOT,
    )


@pytest.fixture
def workspace_with_pending_review(tmp_path: Path) -> tuple[Workspace, str, str]:
    workspace = _workspace(tmp_path)
    prepare_synthesis(
        workspace,
        AnsweredQuestion(
            answer=CitedAnswer(
                title="Agent tools",
                body="# Answer\n\nAgents can use tools [1].\n",
                citations=[Citation(number=1, concept_id="topics/agents")],
            ),
            read_ids=frozenset({"topics/agents"}),
        ),
        occurred_at=NOW,
    )
    pending = get_pending_review(workspace)
    assert pending is not None
    return workspace, pending.review_id, pending.diff


async def _inspect_pending_review(
    parameters: StdioServerParameters,
) -> tuple[dict[str, Any], str]:
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as error_output:
        with anyio.fail_after(STDIO_TIMEOUT_SECONDS):
            async with (
                stdio_client(parameters, errlog=error_output) as (read, write),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                result = await session.call_tool("get_pending_review", {})
                resource = await session.read_resource(AnyUrl("bundlewalker://review/pending"))

        assert _captured_text(error_output) == ""
    assert result.isError is False
    assert result.structuredContent is not None
    content = resource.contents[0]
    assert isinstance(content, types.TextResourceContents)
    return result.structuredContent, content.text


async def test_registered_console_entrypoint_binds_workspace_without_protocol_noise(
    tmp_path: Path,
) -> None:
    workspace = _workspace(tmp_path)
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as error_output:
        with anyio.fail_after(STDIO_TIMEOUT_SECONDS):
            async with (
                stdio_client(_console_parameters(workspace), errlog=error_output) as (read, write),
                ClientSession(read, write) as session,
            ):
                initialized = await session.initialize()
                result = await session.call_tool("workspace_status", {})

        assert _captured_text(error_output) == ""
    assert result.isError is False
    assert result.structuredContent is not None
    assert result.structuredContent["display_name"] == workspace.root.name
    assert initialized.capabilities.resources is not None
    assert initialized.capabilities.resources.subscribe is False
    assert initialized.capabilities.resources.listChanged is False
    assert initialized.capabilities.tools is not None
    assert initialized.capabilities.tools.listChanged is False
    assert initialized.capabilities.prompts is None
    assert initialized.capabilities.experimental == {}
    assert initialized.capabilities.tasks is None


async def test_stdio_entrypoint_discovers_workspace_from_process_cwd(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    nested = workspace.root / "nested" / "directory"
    nested.mkdir(parents=True)

    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as error_output:
        with anyio.fail_after(STDIO_TIMEOUT_SECONDS):
            async with (
                stdio_client(_parameters(cwd=nested), errlog=error_output) as (read, write),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                result = await session.call_tool("workspace_status", {})

        assert _captured_text(error_output) == ""

    assert result.isError is False
    assert result.structuredContent is not None
    assert result.structuredContent["display_name"] == workspace.root.name


async def test_stdio_entrypoint_supports_deterministic_lint_and_resource_read(
    tmp_path: Path,
) -> None:
    workspace = _workspace(tmp_path)

    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as error_output:
        with anyio.fail_after(STDIO_TIMEOUT_SECONDS):
            async with (
                stdio_client(_parameters(workspace=workspace), errlog=error_output) as (
                    read,
                    write,
                ),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                linted = await session.call_tool("lint", {"semantic": False})
                resource = await session.read_resource(
                    AnyUrl("bundlewalker://concept/topics/agents")
                )

        assert _captured_text(error_output) == ""

    assert linted.isError is False
    assert linted.structuredContent is not None
    assert linted.structuredContent["deterministic_has_errors"] is False
    content = resource.contents[0]
    assert isinstance(content, types.TextResourceContents)
    assert content.mimeType == "text/markdown"
    assert "# Agents" in content.text


async def test_pending_review_survives_two_stdio_process_restarts(
    workspace_with_pending_review: tuple[Workspace, str, str],
) -> None:
    workspace, review_id, expected_diff = workspace_with_pending_review
    parameters = _parameters(workspace=workspace)

    first_result, first_resource = await _inspect_pending_review(parameters)
    second_result, second_resource = await _inspect_pending_review(parameters)

    for result, resource in (
        (first_result, first_resource),
        (second_result, second_resource),
    ):
        assert result["review"]["review_id"] == review_id
        assert result["review"]["diff"] == expected_diff
        assert expected_diff in resource

    discard_pending_review(workspace, review_id)
    assert get_pending_review(workspace) is None


def test_module_help_and_argparse_errors_use_standard_streams() -> None:
    helped = subprocess.run(
        [sys.executable, "-m", "bundlewalker.interfaces.mcp", "--help"],
        check=False,
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
    )
    invalid = subprocess.run(
        [sys.executable, "-m", "bundlewalker.interfaces.mcp", "--unknown"],
        check=False,
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
    )

    assert helped.returncode == 0
    assert helped.stderr == ""
    assert "usage: bundlewalker-mcp" in helped.stdout
    assert "--workspace WORKSPACE" in helped.stdout
    assert invalid.returncode == 2
    assert invalid.stdout == ""
    assert "usage: bundlewalker-mcp" in invalid.stderr
    assert "unrecognized arguments: --unknown" in invalid.stderr


def test_main_serves_with_prompt_thread_switches_and_puts_the_setting_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = _workspace(tmp_path)
    before = sys.getswitchinterval()
    with prompt_thread_switches():
        prompt = sys.getswitchinterval()
    while_serving: list[float] = []

    async def serve(
        _application: WorkspaceApplication,
        *,
        read_only: bool,
        trusted: bool,
        prepare: bool,
        full_access: bool,
        grants: object,
    ) -> None:
        assert not read_only and not trusted and not prepare and not full_access and grants is None
        while_serving.append(sys.getswitchinterval())

    monkeypatch.setattr(mcp_module, "serve_stdio", serve)

    mcp_module.main(["--workspace", str(workspace.root)])

    # The thread that answers requests must not wait long for a thread that is busy with a wiki.
    assert while_serving == [prompt]
    assert sys.getswitchinterval() == pytest.approx(before)


def test_startup_workspace_failure_is_bounded_and_uses_domain_exit_code(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "private" / "missing"

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bundlewalker.interfaces.mcp",
            "--workspace",
            str(missing),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == "Error: workspace operation failed\n"
    assert str(tmp_path) not in result.stderr


def test_startup_failure_adds_the_diagnostic_log_only_when_asked(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "private" / "missing"

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bundlewalker.interfaces.mcp",
            "--workspace",
            str(missing),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        env={**os.environ, "BUNDLEWALKER_DEBUG": "1"},
    )

    assert result.returncode == 1
    assert result.stdout == ""
    lines = result.stderr.splitlines()
    assert lines[0].startswith(
        "DEBUG bundlewalker.application.errors: WorkspaceError: could not find bundlewalker.toml"
    )
    assert lines[1] == "Traceback (most recent call last):"
    assert lines[-1] == "Error: workspace operation failed"


def test_console_script_is_registered() -> None:
    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert project["project"]["scripts"]["bundlewalker-mcp"] == ("bundlewalker.interfaces.mcp:main")


def test_mcp_runtime_dependencies_are_direct_and_bounded() -> None:
    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = project["project"]["dependencies"]
    assert "jsonschema>=4.26,<5" in dependencies
    assert "mcp>=1.30.0,<2" in dependencies

    lock = tomllib.loads((PROJECT_ROOT / "uv.lock").read_text(encoding="utf-8"))
    packages = {package["name"]: package for package in lock["package"]}
    assert packages["mcp"]["version"] == "1.30.0"
    assert packages["jsonschema"]["version"].startswith("4.")


@pytest.mark.parametrize("flag", ["--trusted", "--read-only"])
async def test_offline_profiles_over_stdio(tmp_path: Path, flag: str) -> None:
    ws = _workspace(tmp_path)
    params = _parameters(workspace=ws)
    params.args.append(flag)
    with anyio.fail_after(STDIO_TIMEOUT_SECONDS):
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            assert {t.name for t in (await session.list_tools()).tools} == {
                "search_concepts",
                "read_concept",
                "concept_evidence",
            }
            result = await session.call_tool("search_concepts", {"query": "agents"})
            assert not result.isError and result.structuredContent is not None
            expected = "ok" if flag == "--read-only" else "insufficient_evidence"
            assert result.structuredContent["status"] == expected
            assert result.structuredContent["policy"]["require_source_evidence"] == (
                flag == "--trusted"
            )
            assert bool((await session.list_resources()).resources) == (flag == "--read-only")


@pytest.mark.parametrize("role", ["--prepare", "--full-access"])
@pytest.mark.parametrize("restricted", [False, True])
async def test_transition_profiles_over_stdio(
    workspace_with_pending_review: tuple[Workspace, str, str], role: str, restricted: bool
) -> None:
    ws, identity, _ = workspace_with_pending_review
    if restricted:
        with (ws.root / "bundlewalker.toml").open("a") as out:
            out.write("\n[agent_policy]\n")
    params = _parameters(workspace=ws)
    params.args.extend([role, "--allow-model", "test:approved", "--allow-source"])
    full = role == "--full-access" and not restricted
    expected = {"search_concepts", "concept_evidence"}
    if restricted:
        expected.add("read_concept")
    else:
        expected.update(
            {"lint", "ask", "prepare_ingestion", "prepare_synthesis", "prepare_refresh"}
        )
    if full:
        expected.update({"workspace_status", "get_pending_review", "request_review_decision"})
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = (await session.list_tools()).tools
        assert {t.name for t in tools} == expected
        assert all(t.annotations and not t.annotations.destructiveHint for t in tools)
        uris = {str(r.uri) for r in (await session.list_resources()).resources}
        pending_uri = "bundlewalker://review/pending"
        assert (pending_uri in uris) == full
        if not full:
            from mcp.shared.exceptions import McpError

            with pytest.raises(McpError):
                await session.read_resource(AnyUrl(pending_uri))
        for tool in ("apply_review", "discard_review"):
            assert (await session.call_tool(tool, {"review_id": identity})).isError
        handoff = await session.call_tool(
            "request_review_decision", {"review_id": identity, "action": "apply"}
        )
        assert handoff.isError != full
        if full:
            assert handoff.structuredContent and handoff.structuredContent["owner_required"] is True
        pending = get_pending_review(ws)
        assert pending and pending.review_id == identity


@pytest.mark.parametrize(
    "args",
    [
        ["--trusted", "--prepare"],
        ["--read-only", "--full-access"],
        ["--prepare", "--full-access"],
        ["--allow-configured-model"],
        ["--prepare", "--allow-source"],
        ["--prepare", "--allow-semantic"],
        ["--full-access", "--allow-configured-model"],
        ["--prepare", "--allow-model", " "],
    ],
)
def test_conflicting_grants_stop_before_discovery(
    args: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BUNDLEWALKER_MODEL", raising=False)

    def unexpected(*args: object) -> None:
        pytest.fail("unexpected discovery")

    monkeypatch.setattr(mcp_module, "discover_workspace", unexpected)
    with pytest.raises(SystemExit) as failure:
        mcp_module.main(args)
    assert failure.value.code == 2
