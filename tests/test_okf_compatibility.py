# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

import json
from hashlib import sha256
from pathlib import Path

import pytest

from bundlewalker.backups import create_workspace_backup, restore_workspace_backup
from bundlewalker.errors import ReviewStaleError
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import (
    apply_pending_review,
    discard_pending_review,
    get_pending_review,
)
from bundlewalker.workspace import discover_workspace


def snapshot(path: Path) -> dict[str, bytes | None]:
    return {
        p.relative_to(path).as_posix(): p.read_bytes() if p.is_file() else None
        for p in path.rglob("*")
    }


@pytest.mark.parametrize("release", ["0.4.0", "0.5.0", "0.6.0"])
@pytest.mark.parametrize("action", ["clean", "apply", "discard", "stale"])
def test_real_review(tmp_path: Path, release: str, action: str) -> None:
    data = json.loads((Path(__file__).parent / "fixtures" / "okf" / f"{release}.json").read_bytes())
    root = tmp_path / "workspace"
    root.mkdir()
    for name, value in data["clean" if action == "clean" else "pending"].items():
        target = root / name
        if value is None:
            target.mkdir()
        else:
            target.write_bytes(value.encode())
            if action != "clean":
                assert sha256(target.read_bytes()).hexdigest() == data["sha256"][name]
    ws = discover_workspace(root)
    before = snapshot(ws.wiki_dir)
    assert not OkfRepository(ws.wiki_dir).scan()
    pending = get_pending_review(ws)
    assert snapshot(ws.wiki_dir) == before
    if action == "clean":
        assert pending is None
        archive = tmp_path / "archive.zip"
        create_workspace_backup(ws, archive)
        restored = restore_workspace_backup(archive, tmp_path / "copy").workspace
        assert snapshot(restored.wiki_dir) == before
        assert snapshot(restored.raw_dir) == {}
        return
    assert pending is not None
    proposal = root / ".bundlewalker/transactions" / pending.review_id / "prospective-wiki"
    expected = snapshot(proposal)
    if action == "apply":
        apply_pending_review(ws, pending.review_id)
        assert snapshot(ws.wiki_dir) == expected
        assert len(OkfRepository(ws.wiki_dir).scan()) == 2
        return
    if action == "stale":
        (ws.wiki_dir / "README.md").write_text("another editor")
        before = snapshot(ws.wiki_dir)
        with pytest.raises(ReviewStaleError):
            apply_pending_review(ws, pending.review_id)
    discard_pending_review(ws, pending.review_id)
    assert snapshot(ws.wiki_dir) == before
    assert snapshot(ws.raw_dir) == {}
