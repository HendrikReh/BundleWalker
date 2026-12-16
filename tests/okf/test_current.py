# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

from bundlewalker.okf.repository import OkfRepository
from bundlewalker.retrieval import LexicalRetriever


def test_current_only_follows_before_limiting(tmp_path: Path) -> None:
    for name in ("old", "older", "loop", "new", "draft", "other"):
        info = {
            "old": "status: deprecated\nsuperseded_by: /new.md",
            "older": "status: deprecated\nsuperseded_by: new.md",
            "draft": "status: draft",
            "loop": "status: deprecated\nsuperseded_by: loop.md",
        }.get(name, "")
        body = "" if name == "new" else "term"
        (tmp_path / f"{name}.md").write_text(f"---\ntype: Topic\n{info}\n---\n{body}")
    retriever = LexicalRetriever(OkfRepository(tmp_path))
    assert [s.concept_id for s in retriever.search("term", None, 2, current_only=True)] == [
        "new",
        "other",
    ]
