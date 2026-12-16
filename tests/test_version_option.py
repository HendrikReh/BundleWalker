# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bundlewalker import __version__
from bundlewalker.interfaces import mcp
from bundlewalker.interfaces.cli import app
from bundlewalker.interfaces.web import server


def test_the_command_line_prints_its_version_without_a_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["--version"], catch_exceptions=False)

    assert result.exit_code == 0
    assert result.output == f"bundlewalker {__version__}\n"


def test_the_command_line_can_be_started_as_a_module(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "bundlewalker", "--version"],
        capture_output=True,
        check=False,
        cwd=tmp_path,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0
    assert result.stdout == f"bundlewalker {__version__}\n"


@pytest.mark.parametrize(
    ("main", "name"),
    [(mcp.main, "bundlewalker-mcp"), (server.main, "bundlewalker-web")],
)
def test_the_servers_print_their_version_and_do_not_start(
    main: object,
    name: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    assert callable(main)

    with pytest.raises(SystemExit) as raised:
        main(["--version"])

    assert raised.value.code == 0
    captured = capsys.readouterr()
    assert captured.out == f"{name} {__version__}\n"
    assert captured.err == ""
