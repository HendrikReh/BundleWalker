# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

from bundlewalker.changes import build_prospective_wiki
from bundlewalker.okf.attribution import read_attribution
from bundlewalker.okf.repository import OkfRepository
from tests import test_changes as fixtures


def test_mixed_workspace_transition(tmp_path: Path) -> None:
    ws, source, ctx = fixtures._ingest_context(tmp_path)  # pyright: ignore[reportPrivateUsage]
    (ws.root / source.stored_relative_path).write_bytes(source.content)
    change = fixtures._valid_ingest(source)  # pyright: ignore[reportPrivateUsage]
    change.drafts[0].body += "\nExample: \x60[1]\x60\n"
    build_prospective_wiki(ws, change, ctx, tmp_path / "native", fixtures.NOW)
    doc = OkfRepository(tmp_path / "native").get(source.concept_id)
    (binding,) = read_attribution(doc).bindings
    assert binding.label.startswith("bw-")
    assert binding.resource == doc.metadata.resource
    assert "\x60[1]\x60" in doc.body and "# Citations" not in doc.body
    root = ws.wiki_dir / "index.md"
    root.write_text(root.read_text().split("---\n")[-1].lstrip())
    build_prospective_wiki(ws, change, ctx, tmp_path / "legacy", fixtures.NOW)
    older = OkfRepository(tmp_path / "legacy").get(source.concept_id)
    assert "# Citations" in older.body
    assert "okf_version" not in (tmp_path / "legacy/index.md").read_text()


def test_ids_follow_resources_and_spans_after_reorder() -> None:
    from bundlewalker.okf.bundle import BundleInfo
    from bundlewalker.okf.writer import render_attribution

    bundle = BundleInfo(declared="0.3", version=(0, 3))

    def entry(start: int) -> dict[str, object]:
        return {
            "title": "Notes",
            "resource": "/t.md",
            "x-bundlewalker-raw-lines": {"start": start, "end": start},
        }

    body = "A [1]. B [2]."
    _, first = render_attribution(body, [entry(1), entry(3)], None, bundle)
    _, second = render_attribution(body, [entry(3), entry(1)], None, bundle)
    assert first[0]["id"] != first[1]["id"]
    assert second == first[::-1]
    result, repeated = render_attribution(body, [entry(1), entry(1)], None, bundle)
    assert repeated == first[:1]
    assert result.count("[^") == 3


def test_claim_swap_and_code_change_require_review(tmp_path: Path) -> None:
    from bundlewalker.okf.equivalence import equivalent_content

    page = tmp_path / "a.md"
    refs = "\n\n# Citations\n\n[1] [A](/a.md)\n[2] [B](/b.md)\n"
    page.write_text("---\ntype: Synthesis\n---\nA [1]. B [2]." + refs)
    before = OkfRepository(tmp_path).get("a")
    assert not equivalent_content(
        before, before.model_copy(update={"body": "A [2]. B [1]." + refs})
    )
