# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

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
