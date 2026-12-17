# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

from bundlewalker.domain import Citation, CitedAnswer
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.workflows.ask import (
    AnsweredSynthesisRefresh,
    SynthesisAlreadyCurrent,
    prepare_synthesis_refresh,
)
from tests.workflows import test_ask as fixtures


def test_refresh_equivalence_across_versions(tmp_path: Path) -> None:
    workspace = fixtures._workspace(tmp_path)  # pyright: ignore[reportPrivateUsage]
    doc = fixtures._write_refresh_target(workspace, timestamp=None)  # pyright: ignore[reportPrivateUsage]
    before = doc.path.read_bytes().replace(b"owner:", b"# note\nowner:").replace(b"\n", b"\r\n")
    doc.path.write_bytes(before)
    doc = OkfRepository(workspace.wiki_dir).get(doc.concept_id)
    answer = CitedAnswer(
        title="Current Agent Framework",
        body="# Current answer\n\nAgents can use tools [1].\n",
        citations=[Citation(number=1, concept_id="topics/agents")],
    )
    result = prepare_synthesis_refresh(
        workspace,
        AnsweredSynthesisRefresh(answer, frozenset({"topics/agents"}), doc),
        occurred_at=fixtures.NOW,
    )
    assert isinstance(result, SynthesisAlreadyCurrent)
    assert doc.path.read_bytes() == before


def test_relative_source_keeps_identity_after_refresh(tmp_path: Path) -> None:
    from bundlewalker.transactions import PreparedTransaction, apply_pending_review
    from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis

    ws = fixtures._workspace(tmp_path)  # pyright: ignore[reportPrivateUsage]
    reads = frozenset({"topics/agents"})
    answer = CitedAnswer(
        title="Query", body="A [1].", citations=[Citation(number=1, concept_id="topics/agents")]
    )
    tx = prepare_synthesis(ws, AnsweredQuestion(answer, reads), occurred_at=fixtures.NOW)
    apply_pending_review(ws, tx.transaction_id)
    path = ws.wiki_dir / "syntheses/query.md"
    path.write_text(
        path.read_text()
        .replace("bw-816d57a1c386e484", "policy")
        .replace("/topics/agents.md", "../topics/agents.md")
    )
    before = path.read_bytes()
    assert b"[^policy]" in before
    doc = OkfRepository(ws.wiki_dir).get("syntheses/query")
    refresh = AnsweredSynthesisRefresh(answer, reads, doc)
    assert isinstance(prepare_synthesis_refresh(ws, refresh), SynthesisAlreadyCurrent)
    assert path.read_bytes() == before
    answer.body = "Revised [1]."
    update = prepare_synthesis_refresh(ws, refresh)
    assert isinstance(update, PreparedTransaction)
    apply_pending_review(ws, update.transaction_id)
    assert "Revised [^policy]." in path.read_text()
