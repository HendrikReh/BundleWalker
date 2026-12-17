# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

import pytest

from bundlewalker.application.errors import ApplicationError
from bundlewalker.application.facade import WorkspaceApplication
from bundlewalker.workspace import initialize_workspace


async def test_batch_evidence(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "docs")
    (ws.wiki_dir / "old.md").write_text(
        "---\ntype: Topic\nstatus: deprecated\nsuperseded_by: /new.md\n---\n"
    )
    (ws.wiki_dir / "new.md").write_text(
        "---\ntype: Topic\nverified: {by: 'human:private', at: 2026-01-01}\n---\n"
    )
    app = WorkspaceApplication(ws)
    result = await app.evidence(("old", "new"))
    assert result.items[0].successor == "new"
    assert result.items[1].trust == "human-reviewed"
    assert "private" not in result.model_dump_json()
    with pytest.raises(ApplicationError):
        await app.evidence(("old",) * 101)
