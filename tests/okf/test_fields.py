# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

import pytest

from bundlewalker.errors import WorkspaceError
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.workflows.ask import _query_dependencies  # pyright: ignore[reportPrivateUsage]
from bundlewalker.workspace import initialize_workspace


@pytest.mark.parametrize(
    ("tags", "expected"),
    [("a,b", ["a,b"]), ("null", []), ("''", []), ("[]", []), ("[red, blue]", ["red", "blue"])],
)
def test_single_and_blank_values(tmp_path: Path, tags: str, expected: list[str]) -> None:
    (tmp_path / "a.md").write_text(f"---\ntype: Metric\ntags: {tags}\n---\n")
    assert OkfRepository(tmp_path).get("a").metadata.tags == expected


def test_missing_index_context_is_in_memory(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "ws")
    index = workspace.wiki_dir / "index.md"
    index.unlink()
    (workspace.wiki_dir / "README.md").write_text("# Start")
    (workspace.wiki_dir / "metric.md").write_text("---\ntype: Metric\ntitle: Margin\n---\n")
    repo = OkfRepository(workspace.wiki_dir)
    assert "Margin" in _query_dependencies(workspace, repo).root_index
    assert not index.exists()
    index.symlink_to(workspace.root / "conventions.md")
    with pytest.raises(WorkspaceError):
        _query_dependencies(workspace, repo)
