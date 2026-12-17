# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

from bundlewalker.okf.attribution import read_attribution
from bundlewalker.okf.repository import OkfRepository


def test_label_join_survives_reordering(tmp_path: Path) -> None:
    page = tmp_path / "a.md"
    first = "- {id: policy, resource: /policy.md}\n"
    second = "- {id: alt, resource: /alt.md}\n"
    for entries in (first + second, second + first):
        page.write_text(
            "---\ntype: Topic\nsources:\n"
            + entries
            + "---\nRevenue.[^policy] Again.[^policy]\n\n`[^alt]`\n\n[^policy]: See document\n"
        )
        parsed = read_attribution(OkfRepository(tmp_path).get("a"))
        assert parsed.style == "footnote"
        assert [binding.resource for binding in parsed.bindings] == ["/policy.md", "/policy.md"]
        assert not parsed.issues
