# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import runpy
from datetime import UTC, datetime
from itertools import product

import pytest
import yaml

from bundlewalker.domain import OkfMetadata
from bundlewalker.okf import frontmatter as frontmatter_module
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.frontmatter import load_frontmatter, split_page
from bundlewalker.okf.provenance import generated_record

NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)

# What BundleWalker writes, with the characters that make its writer quote a value.
WRITTEN = render_document(
    OkfMetadata.model_validate(
        {
            "type": "Topic",
            "title": "What is an agent? Notes: 'one' & \"two\"",
            "description": "Größe, 日本語, 😀, a # b, a long description that the writer folds: "
            * 3,
            "tags": ["agents", "yes", "1.5", "2026-12-15"],
            "timestamp": NOW,
            "generated": generated_record(by="bundlewalker/0.6.0", at=NOW),
            "sources": [
                {
                    "id": "1",
                    "resource": "/sources/0123456789ab-notes.md",
                    "title": "Notes",
                    "x-bundlewalker-raw-lines": {"start": 1, "end": 9},
                }
            ],
        }
    ),
    "# Agents\n",
).split("---\n")[1]

needs_libyaml = pytest.mark.skipif(
    not yaml.__with_libyaml__,
    reason="this PyYAML was built without libyaml",
)


def _outcome(load: object, text: str) -> str:
    """Describe what reading gives: the value with its types, or the kind of failure."""
    assert callable(load)
    try:
        return repr(load(text))
    except yaml.YAMLError:
        return "YAMLError"
    except (ValueError, OverflowError) as exc:
        return type(exc).__name__


@needs_libyaml
@pytest.mark.parametrize(
    "text",
    [
        pytest.param(WRITTEN, id="written-by-bundlewalker"),
        pytest.param("title: Agents\ntags: [a, 'b', \"c\"]\nowner: {team: x}\n", id="flow-style"),
        pytest.param("# note\ntitle: Agents # note\n\ntags: []\n", id="comments"),
        pytest.param("a: &x {b: 1}\nc: *x\nd:\n  <<: *x\n  e: ~\n", id="anchors-and-merges"),
        pytest.param("a: [1, 0x1F, 1e3, .inf, yes, 2026-02-28, 1:30]\n", id="typed-values"),
        pytest.param("title: plain text\n  over lines\nb: 'x\n\n  y'\n", id="many-lines"),
        pytest.param("title: Agents\r\ntags:\r\n- a\r\n", id="windows-line-ends"),
        pytest.param("", id="empty"),
    ],
)
def test_ordinary_front_matter_is_read_by_libyaml(
    text: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = frontmatter_module.load_python(text)

    def not_asked(_text: str) -> object:
        raise AssertionError("PyYAML's own parser was asked")

    monkeypatch.setattr(yaml, "safe_load", not_asked)

    assert repr(load_frontmatter(text)) == repr(expected)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("title:\tAgents\n", id="tab-after-a-colon"),
        pytest.param("title: Agents\t\n", id="tab-at-a-line-end"),
        pytest.param("title: |\n  \tAgents\n", id="tab-in-a-block"),
        pytest.param("title: |#\n  Agents\n", id="comment-touching-a-block-header"),
        pytest.param("tags:\n- !\n", id="tag-without-a-value"),
        pytest.param("\n\ufeff", id="byte-order-mark-as-text"),
        pytest.param("tags: [why?]\n", id="question-mark-in-a-list"),
        pytest.param("owner: {name:}\n", id="key-without-a-value"),
        pytest.param('title: "\\ud83d\\ude00"\n', id="emoji-escaped-as-in-json"),
        pytest.param('title: "\\U00110000"\n', id="escape-beyond-unicode"),
        pytest.param("at: 2026-02-30\n", id="impossible-date"),
        pytest.param("tags: [\n", id="unclosed-list"),
    ],
)
def test_unusual_front_matter_is_read_like_python_core(text: str) -> None:
    assert _outcome(load_frontmatter, text) == _outcome(frontmatter_module.load_python, text)


def test_every_short_text_is_read_like_python_core() -> None:
    characters = "-:? \n\ta\"'#[]{},|>&*!0\\\ufeff"
    different = [
        text
        for length in range(4)
        for text in map("".join, product(characters, repeat=length))
        if _outcome(load_frontmatter, text) != _outcome(frontmatter_module.load_python, text)
    ]

    assert different == []


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("tags: " + "[" * 10_000, id="lists-in-one-line"),
        pytest.param("tags:\n" + "- " * 10_000 + "a", id="items-in-one-line"),
    ],
)
def test_deep_nesting_ends_in_a_recursion_error(text: str) -> None:
    # libyaml's own way to build values has no such limit: deep enough, it ends the process.
    with pytest.raises(RecursionError):
        load_frontmatter(text)


def test_front_matter_is_read_without_libyaml(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(yaml, "__with_libyaml__", False)
    monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    module = runpy.run_path(frontmatter_module.__file__)

    assert module["load_frontmatter"](WRITTEN) == frontmatter_module.load_python(WRITTEN)


@pytest.mark.parametrize(
    ("page", "parts"),
    [
        ("---\ntype: A\n---\nBody\n", ("---\n", "type: A\n", "---\n", "Body\n")),
        ("---\r\ntype: A\r\n---\r\nB\r\n", ("---\r\n", "type: A\r\n", "---\r\n", "B\r\n")),
        ("---\ntype: A\n---", ("---\n", "type: A\n", "---", "")),
        ("---\n---\n---\n", ("---\n", "", "---\n", "---\n")),
        ("---\na: 1\r\n---\r\nB\x0bC", ("---\n", "a: 1\r\n", "---\r\n", "B\x0bC")),
    ],
)
def test_a_page_is_cut_at_its_front_matter_byte_for_byte(
    page: str, parts: tuple[str, str, str, str]
) -> None:
    cut = split_page(page)
    assert cut is not None
    assert (cut.opening, cut.frontmatter, cut.closing, cut.body) == parts
    assert "".join(parts) == page
    assert cut.newline == parts[0][3:]


@pytest.mark.parametrize(
    "page",
    ["", "Body\n", "---", "---\n", "---\ntype: A\n", "--- \na: 1\n---\n", "\n---\na: 1\n---\n"],
)
def test_a_page_with_a_fence_missing_is_not_cut(page: str) -> None:
    assert split_page(page) is None
