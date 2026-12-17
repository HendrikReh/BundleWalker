# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

import pytest
from typer.testing import CliRunner

from bundlewalker.cli import app
from bundlewalker.workspace import initialize_workspace

runner = CliRunner()


def test_bookmarks_outside_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
    workspace = initialize_workspace(tmp_path / "research")
    monkeypatch.chdir(tmp_path)

    added = runner.invoke(app, ["workspace", "add", "research", "--name", "Notes", "--favorite"])
    assert added.exit_code == 0, added.output
    listing = runner.invoke(app, ["workspace", "list"])
    assert listing.exit_code == 0
    assert "Notes" in listing.output and "favorite" in listing.output
    assert str(workspace.root) in listing.output

    workspace.root.rename(tmp_path / "moved")
    assert "unavailable" in runner.invoke(app, ["workspace", "list"]).output
    refused = runner.invoke(app, ["workspace", "open", "Notes"])
    assert refused.exit_code == 2 and "unavailable" in refused.output
    assert runner.invoke(app, ["workspace", "remove", "Notes"]).exit_code == 0
    assert "Notes" not in runner.invoke(app, ["workspace", "list"]).output
    assert (tmp_path / "moved" / "bundlewalker.toml").is_file()
