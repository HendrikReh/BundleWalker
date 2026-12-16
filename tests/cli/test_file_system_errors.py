# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What the command line says when the file system refuses something."""

from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

import bundlewalker.interfaces.cli as cli_module
from bundlewalker.cli import app
from bundlewalker.workspace import Workspace, initialize_workspace

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)
runner = CliRunner()
needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="the superuser can enter every directory"
)


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    monkeypatch.chdir(workspace.root)
    return workspace


@pytest.fixture
def locked_raw(workspace: Workspace) -> Iterator[Path]:
    workspace.raw_dir.chmod(0o000)
    yield workspace.raw_dir
    workspace.raw_dir.chmod(0o700)


@needs_permissions
def test_a_folder_that_cannot_be_read_ends_a_command_with_an_error(
    tmp_path: Path,
    locked_raw: Path,
) -> None:
    source = tmp_path / "notes.md"
    source.write_text("A note.\n", encoding="utf-8")

    result = runner.invoke(app, ["ingest", str(source), "--model", "test:model"])

    assert result.exit_code == 1
    error, detail = result.output.splitlines()
    assert error == "Error: a file or folder could not be read or written"
    assert detail.startswith("Detail: ")
    assert "Permission denied" in detail
    assert str(locked_raw) in detail


@needs_permissions
def test_debug_shows_where_the_file_system_refused(tmp_path: Path, locked_raw: Path) -> None:
    source = tmp_path / "notes.md"
    source.write_text("A note.\n", encoding="utf-8")

    result = runner.invoke(app, ["--debug", "ingest", str(source), "--model", "test:model"])

    assert result.exit_code == 1
    assert "DEBUG bundlewalker.interfaces.cli: PermissionError: " in result.output
    assert "Traceback (most recent call last):" in result.output
    assert result.output.splitlines()[-2:][0] == (
        "Error: a file or folder could not be read or written"
    )


def test_a_full_disk_ends_a_command_with_an_error(
    workspace: Workspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(_start: Path | None = None) -> Workspace:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(cli_module, "discover_workspace", fail)

    result = runner.invoke(app, ["lint"])

    assert result.exit_code == 1
    assert result.output.splitlines() == [
        "Error: a file or folder could not be read or written",
        "Detail: [Errno 28] No space left on device",
    ]


@pytest.mark.parametrize("error", [TimeoutError("late"), ConnectionResetError(54, "reset")])
def test_an_error_of_a_connection_is_not_called_one_of_the_file_system(
    workspace: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    error: OSError,
) -> None:
    def fail(_start: Path | None = None) -> Workspace:
        raise error

    monkeypatch.setattr(cli_module, "discover_workspace", fail)

    result = runner.invoke(app, ["lint"])

    assert result.exception is error
