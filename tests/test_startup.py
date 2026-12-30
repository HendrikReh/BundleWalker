# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What a command imports before it does its work.

The model library takes most of a second to import. A command that runs no model must start
without it, and so must a server before a model is asked for.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bundlewalker.workspace import initialize_workspace

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)
MODEL_LIBRARY = "pydantic_ai"
_REPORT_IMPORTS = (
    "import sys\n"
    "{statement}\n"
    "print(' '.join(sorted({{name.partition('.')[0] for name in sys.modules}})))\n"
)
_RUN_COMMAND = (
    "import sys\n"
    "from bundlewalker.cli import app\n"
    "try:\n"
    "    app(sys.argv[1:], prog_name='bundlewalker')\n"
    "except SystemExit as stop:\n"
    "    print('exit', stop.code or 0)\n"
    "print(' '.join(sorted({name.partition('.')[0] for name in sys.modules})))\n"
)
_RUN_A_MODEL = """
import asyncio
import importlib.abc
import sys
import threading
from pathlib import Path

on_the_main_thread = []


class Watch(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "pydantic_ai":
            on_the_main_thread.append(threading.current_thread() is threading.main_thread())
        return None


sys.meta_path.insert(0, Watch())

from bundlewalker.errors import BundleWalkerError
from bundlewalker.workflows.ask import answer_question
from bundlewalker.workflows.ingest import prepare_ingestion
from bundlewalker.workflows.lint import run_lint
from bundlewalker.workspace import discover_workspace


async def main(kind, root):
    workspace = discover_workspace(root)
    try:
        if kind == "ask":
            await answer_question(workspace, "What is known?", explicit_model="test")
        elif kind == "ingest":
            await prepare_ingestion(workspace, root.parent / "source.md", explicit_model="test")
        else:
            await run_lint(workspace, semantic=True, explicit_model="test")
    except BundleWalkerError as error:
        print("refused:", type(error).__name__)


asyncio.run(main(sys.argv[1], Path(sys.argv[2])))
print("imported on the main thread:", on_the_main_thread)
"""


def _run(script: str, *arguments: str, cwd: Path | None = None) -> list[str]:
    """Run a script in an interpreter of its own and return the lines that it prints."""
    return _run_with_errors(script, *arguments, cwd=cwd)[0]


def _run_with_errors(
    script: str,
    *arguments: str,
    cwd: Path | None = None,
) -> tuple[list[str], str]:
    environment = {
        name: value for name, value in os.environ.items() if name != "BUNDLEWALKER_MODEL"
    }
    completed = subprocess.run(
        [sys.executable, "-c", script, *arguments],
        capture_output=True,
        check=True,
        cwd=cwd,
        env=environment,
        text=True,
        timeout=60,
    )
    return completed.stdout.splitlines(), completed.stderr


def _imports_the_model_library(modules: str) -> bool:
    return MODEL_LIBRARY in modules.split()


@pytest.mark.parametrize(
    "module",
    [
        "bundlewalker",
        "bundlewalker.cli",
        "bundlewalker.application",
        "bundlewalker.application.administration",
        "bundlewalker.application.execution",
        "bundlewalker.application.inspection",
        "bundlewalker.application.knowledge",
        "bundlewalker.application.maintenance",
        "bundlewalker.application.model_operations",
        "bundlewalker.application.reviews",
        "bundlewalker.interfaces.mcp",
        "bundlewalker.interfaces.web.server",
    ],
)
def test_importing_an_interface_does_not_import_the_model_library(module: str) -> None:
    imported = _run(_REPORT_IMPORTS.format(statement=f"import {module}"))[-1]

    assert "bundlewalker" in imported.split()
    assert not _imports_the_model_library(imported)


def test_importing_an_agent_imports_the_model_library_only_when_it_is_built() -> None:
    imported = _run(
        _REPORT_IMPORTS.format(
            statement=(
                "import bundlewalker.agents.ingest, bundlewalker.agents.query, "
                "bundlewalker.agents.semantic_lint"
            )
        )
    )[-1]

    assert not _imports_the_model_library(imported)

    imported = _run(
        _REPORT_IMPORTS.format(
            statement=(
                "from bundlewalker.agents.query import create_query_agent\n"
                "from pydantic_ai.models.test import TestModel\n"
                "create_query_agent(TestModel())"
            )
        )
    )[-1]

    assert _imports_the_model_library(imported)


@pytest.mark.parametrize(
    ("arguments", "ends_with"),
    [
        (["--help"], "exit 0"),
        (["lint"], "exit 0"),
        # What the health check finds depends on the machine, so its result is left open.
        (["doctor"], "exit "),
        (["workspace", "status"], "exit 0"),
        (["review", "show"], "exit 0"),
    ],
    ids=["help", "lint", "doctor", "status", "review-show"],
)
def test_a_command_that_runs_no_model_does_not_import_the_model_library(
    tmp_path: Path,
    arguments: list[str],
    ends_with: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)

    *printed, status, imported = _run(_RUN_COMMAND, *arguments, cwd=workspace.root)

    assert printed
    assert status.startswith(ends_with)
    assert not _imports_the_model_library(imported)


def test_a_model_command_without_a_model_fails_before_the_model_library_is_imported(
    tmp_path: Path,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)

    output, errors = _run_with_errors(_RUN_COMMAND, "ask", "What is known?", cwd=workspace.root)

    assert "an agent model is required" in errors
    assert output[-2] == "exit 2"
    assert not _imports_the_model_library(output[-1])


@pytest.mark.parametrize("kind", ["ask", "ingest", "lint"])
def test_a_model_run_imports_the_model_library_off_the_event_loop(
    tmp_path: Path, kind: str
) -> None:
    """A server answers every request on one event loop, which an import would hold up."""
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    (tmp_path / "source.md").write_text("# Source\n\nA fact.\n", encoding="utf-8")

    output = _run(_RUN_A_MODEL, kind, os.fspath(workspace.root))

    assert output[-1] == "imported on the main thread: [False]"
