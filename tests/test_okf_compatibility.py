# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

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


@pytest.mark.parametrize("release", ["0.4.0", "0.5.0", "0.6.0"])
def test_refresh_on_released_tree(tmp_path: Path, release: str) -> None:
    from datetime import UTC, datetime

    from bundlewalker.domain import Citation, CitedAnswer
    from bundlewalker.transactions import PreparedTransaction
    from bundlewalker.upgrades import upgrade_workspace
    from bundlewalker.workflows.ask import (
        AnsweredQuestion,
        AnsweredSynthesisRefresh,
        SynthesisAlreadyCurrent,
        prepare_synthesis,
        prepare_synthesis_refresh,
    )

    data = json.loads((Path(__file__).parent / "fixtures" / "okf" / f"{release}.json").read_bytes())
    root = tmp_path / "released"
    root.mkdir()
    for name, value in data["pending"].items():
        if value is None:
            (root / name).mkdir()
        else:
            (root / name).write_bytes(value.encode())
    ws = discover_workspace(root)
    pending = get_pending_review(ws)
    assert pending
    apply_pending_review(ws, pending.review_id)
    now = datetime(2026, 12, 16, tzinfo=UTC)
    reads = frozenset({"topics/agents"})
    answer = CitedAnswer(
        title="Query", body="Claim [1].", citations=[Citation(concept_id="topics/agents", number=1)]
    )
    tx = prepare_synthesis(ws, AnsweredQuestion(answer, reads), occurred_at=now)
    apply_pending_review(ws, tx.transaction_id)
    doc = OkfRepository(ws.wiki_dir).get("syntheses/query")
    assert ("[^bw-" in doc.body) == (release == "0.6.0")
    before = snapshot(ws.wiki_dir)
    refresh = AnsweredSynthesisRefresh(answer, reads, doc)
    assert isinstance(prepare_synthesis_refresh(ws, refresh), SynthesisAlreadyCurrent)
    upgrade_workspace(ws, backup_dir=tmp_path / "backups")
    answer.body = "Updated claim [1]."
    revised = prepare_synthesis_refresh(ws, refresh)
    assert isinstance(revised, PreparedTransaction)
    assert snapshot(ws.wiki_dir) == before
    apply_pending_review(ws, revised.transaction_id)
    assert "Updated claim" in doc.path.read_text()


@pytest.mark.parametrize("name", ["synthesis", "aside"])
def test_released_numbered_synthesis(tmp_path: Path, name: str) -> None:
    from bundlewalker.domain import Citation, CitedAnswer
    from bundlewalker.workflows.ask import (
        AnsweredSynthesisRefresh,
        SynthesisAlreadyCurrent,
        prepare_synthesis_refresh,
    )

    data = json.loads(
        (Path(__file__).parent / "fixtures" / "okf" / f"0.6.0-{name}.json").read_bytes()
    )
    for path, value in data["pending"].items():
        target = tmp_path / path
        if value is None:
            target.mkdir()
        else:
            target.write_bytes(value.encode())
            assert sha256(target.read_bytes()).hexdigest() == data["sha256"][path]
    ws = discover_workspace(tmp_path)
    pending = get_pending_review(ws)
    assert pending
    expected = snapshot(
        tmp_path / ".bundlewalker/transactions" / pending.review_id / "prospective-wiki"
    )
    assert b'okf_version: "0.3"' in (expected["index.md"] or b"")
    assert b"# Citations" in (expected["syntheses/query.md"] or b"")
    apply_pending_review(ws, pending.review_id)
    assert snapshot(ws.wiki_dir) == expected
    doc = OkfRepository(ws.wiki_dir).get("syntheses/query")
    answer = CitedAnswer(
        title="Query",
        body=data["answer"],
        citations=[Citation(concept_id="topics/agents", number=1)],
    )
    result = prepare_synthesis_refresh(
        ws, AnsweredSynthesisRefresh(answer, frozenset({"topics/agents"}), doc)
    )
    assert isinstance(result, SynthesisAlreadyCurrent)
    assert snapshot(ws.wiki_dir) == expected
    assert get_pending_review(ws) is None
