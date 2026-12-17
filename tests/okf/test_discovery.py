# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

import pytest

from bundlewalker.changes import validate_change_set
from bundlewalker.errors import ChangeSetError, InvalidDocumentError
from bundlewalker.okf.repository import OkfRepository
from tests.test_changes import (
    _draft,  # pyright: ignore[reportPrivateUsage]
    _ingest_context,  # pyright: ignore[reportPrivateUsage]
    _valid_ingest,  # pyright: ignore[reportPrivateUsage]
)


def test_mixed_tree(tmp_path: Path) -> None:
    for name, content in {
        "README.md": "# Intro",
        "notes.md": "---\ntitle: Notes\n---\n",
        "blank.md": "---\ntype: ''\n---\n",
        "custom.md": "---\n# comment\ntype: Metric\n---\n",
        ".secret.md": "hidden",
        "nested/index.md": "---\ntype: Metric\n---\n",
        "nested/log.md": "log",
    }.items():
        target = tmp_path / name
        target.parent.mkdir(exist_ok=True)
        target.write_text(content)
    (tmp_path / "logo.png").write_bytes(b"\xff")
    repo = OkfRepository(tmp_path)
    assert set(repo.scan()) == {"custom"}
    assert repo.scan_readable().skipped == ()
    assert repo.find_readable("README") is None
    (tmp_path / "broken.md").write_text("---\ntype: [\n---\n")
    with pytest.raises(InvalidDocumentError):
        repo.scan()
    assert len(repo.scan_readable().skipped) == 1


@pytest.mark.parametrize("name", ["plan.md", "PLAN.md", "directory"])
def test_nonconcept_blocks_create(tmp_path: Path, name: str) -> None:
    workspace, source, ctx = _ingest_context(tmp_path)
    path = workspace.wiki_dir / "topics" / ("plan.md" if name == "directory" else name)
    if name == "directory":
        path.mkdir()
    else:
        path.write_text("# Keep me")
    with pytest.raises(ChangeSetError, match="occupied"):
        validate_change_set(_valid_ingest(source, _draft(path="topics/plan")), ctx)
    assert path.is_dir() or path.read_text() == "# Keep me"
