# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

import pytest
from markdown_it import MarkdownIt
from markdown_it.token import Token

from bundlewalker.okf.attribution import read_attribution
from bundlewalker.okf.bundle import read_bundle_info
from bundlewalker.okf.computations import computation_state
from bundlewalker.okf.documents import clear_parse_cache
from bundlewalker.okf.lint import lint_bundle
from bundlewalker.okf.references import Inventory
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


def test_nothing_that_is_read_out_of_a_body_is_parsed_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "claim.md").write_text(
        "---\ntype: Topic\nsources:\n- {id: s, resource: /sum.md}\n---\n"
        "A claim.[^s]\n\n[^s]: [Sum](/sum.md)\n"
    )
    (tmp_path / "sum.md").write_text(
        "---\ntype: Attested Computation\n---\n# Computation\n\n~~~\n1 + 1\n~~~\n"
    )
    parsed: list[str] = []
    parse = MarkdownIt.parse

    def recording_parse(
        self: MarkdownIt, src: str, env: dict[str, object] | None = None
    ) -> list[Token]:
        parsed.append(src)
        return parse(self, src, env)

    monkeypatch.setattr(MarkdownIt, "parse", recording_parse)

    def read() -> list[object]:
        documents = OkfRepository(tmp_path).scan()
        bundle = read_bundle_info(tmp_path)
        inventory = Inventory.for_concepts(tmp_path, documents)
        states = [
            computation_state(document, bundle=bundle, inventory=inventory)
            for document in documents.values()
        ]
        attributions = [read_attribution(document) for document in documents.values()]
        return [states, attributions, lint_bundle(tmp_path)]

    first = read()
    assert parsed
    parsed.clear()
    assert read() == first
    assert parsed == []

    clear_parse_cache()
    assert read() == first
    assert parsed
