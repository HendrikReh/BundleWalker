# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.graph import edges_for
from bundlewalker.okf.lint import lint_bundle
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.repository import OkfRepository


def test_body_and_field_edges(tmp_path: Path) -> None:
    fields = (
        "resource: /a.md\nsources: {resource: b.md}\n"
        "executor: {resource: c.md}\nattester: {resource: d.md}\n"
        "computation: e.md\nstatus: deprecated\nsuperseded_by: f.md"
    )
    (tmp_path / "root.md").write_text(
        "---\ntype: Topic\n"
        + fields
        + "\n---\n| X |\n|---|\n| [G](g.md#hi) |\n\n![img](h.md) \x60[H](h.md)\x60"
    )
    for letter in "abcdefgh":
        (tmp_path / (letter + ".md")).write_text("---\ntype: Topic\n---\nText")
    docs = OkfRepository(tmp_path).scan()
    inventory = Inventory.scan(tmp_path, (k + ".md" for k in docs))
    edges = edges_for(docs["root"], bundle=BundleInfo(), inventory=inventory)
    assert {e.target for e in edges} == set("abcdefg")
    assert {f.path for f in lint_bundle(tmp_path, profile="okf") if f.code == "ORPHAN001"} == {
        "root.md",
        "h.md",
    }
