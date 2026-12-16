# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import pytest

import bundlewalker.okf.markdown as markdown_module
from bundlewalker.okf.markdown import (
    MAX_NUMBERS_OF_A_KIND,
    BracketedNumber,
    LastBlock,
    MarkdownReading,
    extract_links,
    forget_readings,
    read_markdown,
)

FENCE = "```"


def _numbers(markdown: str) -> list[tuple[str, bool]]:
    return [(number.digits, number.in_text) for number in read_markdown(markdown).numbers]


def test_links_are_read_in_reading_order_wherever_they_stand() -> None:
    markdown = (
        "See **[Pydantic](/entities/pydantic.md)** and [the guide](https://example.com/guide).\n\n"
        "> - A [nested](/topics/nested.md) one, and ![a picture of [a link](/in/alt.md)](p.png).\n"
    )

    assert read_markdown(markdown).links == (
        "/entities/pydantic.md",
        "https://example.com/guide",
        "/topics/nested.md",
        "/in/alt.md",
    )
    assert extract_links(markdown) == read_markdown(markdown).links


def test_a_bracketed_number_in_the_text_is_read_wherever_the_text_stands() -> None:
    markdown = (
        "# A heading [1]\n\n"
        "A paragraph [2] with *emphasis [3]* and a [link to [4]](/topics/a.md).\n\n"
        "- An item [5]\n\n"
        "> A quote [6]\n\n"
        "<div>\nText in an HTML block [7]\n</div>\n\n"
        "Text between <span>tags [8]</span>.\n"
    )

    assert _numbers(markdown) == [(str(number), True) for number in range(1, 9)]


@pytest.mark.parametrize(
    "markdown",
    [
        "The program is `sys.argv[0]`.\n",
        f"{FENCE}python\nfirst = rows[0]\n{FENCE}\n",
        "~~~\nfirst = rows[0]\n~~~\n",
        "A paragraph.\n\n    first = rows[0]\n",
        f"- An item.\n\n  {FENCE}\n  first = rows[0]\n  {FENCE}\n",
        "![The picture of rows[0]](rows.png)\n",
        'Text in a <span title="rows[0]">tag</span>.\n',
    ],
    ids=["code-span", "fence", "tilde-fence", "indented", "fence-in-a-list", "image", "html-tag"],
)
def test_a_bracketed_number_outside_the_text_is_told_apart(markdown: str) -> None:
    assert _numbers(markdown) == [("0", False)]


@pytest.mark.parametrize(
    "markdown",
    [
        r"An escaped pair \[3\].",
        r"An escaped opening bracket \[3].",
        r"An escaped closing bracket [3\].",
        "Entities &#91;3&#93;.",
        "Emphasis inside [*3*].",
        "A word inside [3a].",
        "Nothing inside [].",
        "![3](three.png)",
        "[3]: /topics/three.md\n",
    ],
)
def test_what_is_no_bracketed_number(markdown: str) -> None:
    assert _numbers(markdown) == []


@pytest.mark.parametrize(
    "markdown",
    [
        "[3](/sources/three.md)",
        "[3][three]\n\n[three]: /sources/three.md\n",
        "[3]\n\n[3]: /sources/three.md\n",
        "[[3]](/sources/three.md)",
        "<https://example.com/a[3]>",
    ],
    ids=["inline-link", "reference-link", "shortcut-link", "bracketed-link-text", "autolink"],
)
def test_a_number_that_is_a_link_is_a_bracketed_number_in_the_text(markdown: str) -> None:
    assert _numbers(markdown) == [("3", True)]


def test_a_link_with_more_than_a_number_as_its_text_is_none() -> None:
    assert _numbers("[3 and more](/a.md) [**3**](/b.md) [3`x`](/c.md)") == []


def test_numbers_keep_the_order_of_the_text_across_kinds() -> None:
    markdown = f"One [1], `two[2]`, three [3].\n\n{FENCE}\nfour[4]\n{FENCE}\n\nFive [5].\n"

    assert _numbers(markdown) == [
        ("1", True),
        ("2", False),
        ("3", True),
        ("4", False),
        ("5", True),
    ]


def test_a_number_in_a_block_of_code_or_html_knows_its_line() -> None:
    markdown = (
        "Line zero [1]\nline one [2]\n\n"  # lines 0 to 2: one paragraph, known by its first line
        f"{FENCE}\nline four [3]\n\nline six [4]\n{FENCE}\n\n"  # the fence opens on line 3
        "    line nine [5]\n\n    line eleven [6]\n\n"
        "<div>\nline fourteen [7]\n</div>\n"
    )

    assert [(number.digits, number.line) for number in read_markdown(markdown).numbers] == [
        ("1", 0),
        ("2", 0),
        ("3", 4),
        ("4", 6),
        ("5", 9),
        ("6", 11),
        ("7", 14),
    ]


def test_lines_are_counted_as_markdown_counts_them() -> None:
    markdown = f"Zero\r\n\r\n{FENCE}\r\nthree [1]\r\n{FENCE}\r\n"

    assert read_markdown(markdown).numbers == (BracketedNumber("1", 3, False),)


def test_only_a_heading_of_the_document_itself_is_recorded() -> None:
    markdown = (
        "# First\n\n"
        "> # In a quote\n\n"
        "- # In a list\n\n"
        f"{FENCE}\n# In code\n{FENCE}\n\n"
        "<div>\n# In HTML\n</div>\n\n"
        "## Second\n\n"
        "Third\n=====\n"
    )

    assert read_markdown(markdown).heading_lines == frozenset({0, 14, 16})


@pytest.mark.parametrize(
    ("markdown", "last_block"),
    [
        ("A paragraph.\n", None),
        (f"Text.\n\n{FENCE}python\ncode\n{FENCE}\n", LastBlock(2, 5, FENCE)),
        (f"Text.\n\n{FENCE}python\ncode\n\nmore\n", LastBlock(2, 6, FENCE)),
        ("~~~~\ncode\n", LastBlock(0, 2, "~~~~")),
        ("Text.\n\n<!--\nnever closed\n", LastBlock(2, 4, None)),
        (f"{FENCE}\ncode\n{FENCE}\n\nText.\n", None),
        (f"- An item.\n\n  {FENCE}\n  code\n", None),
        ("Text.\n\n    indented code\n", None),
    ],
    ids=[
        "paragraph",
        "closed-fence",
        "unclosed-fence",
        "tilde-fence",
        "html",
        "fence-before-text",
        "fence-in-a-list",
        "indented-code",
    ],
)
def test_the_block_that_a_text_ends_with_is_recorded_if_it_can_stay_open(
    markdown: str,
    last_block: LastBlock | None,
) -> None:
    assert read_markdown(markdown).last_block == last_block


def test_no_more_numbers_of_a_kind_are_recorded_than_the_limit() -> None:
    in_text = "[1] " * (MAX_NUMBERS_OF_A_KIND + 5)
    in_code = "`[2]` " * (MAX_NUMBERS_OF_A_KIND + 5)

    numbers = read_markdown(f"{in_code}\n\n{in_text}\n\nThe last one [3] and `[4]`.\n").numbers

    assert [number.in_text for number in numbers].count(True) == MAX_NUMBERS_OF_A_KIND
    assert [number.in_text for number in numbers].count(False) == MAX_NUMBERS_OF_A_KIND
    assert {number.digits for number in numbers} == {"1", "2"}


def test_a_number_of_any_length_is_recorded_by_its_first_digits() -> None:
    (number,) = read_markdown(f"A number [{'9' * 5_000}].").numbers

    assert number.digits == "9" * 32


def test_a_text_is_parsed_once_for_everything_that_is_read_out_of_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parsed: list[str] = []
    real_read = markdown_module._read  # pyright: ignore[reportPrivateUsage]

    def recording_read(markdown: str) -> MarkdownReading:
        parsed.append(markdown)
        return real_read(markdown)

    monkeypatch.setattr(markdown_module, "_read", recording_read)
    first = "A claim [1] with [a link](/topics/a.md).\n"
    second = "Another text.\n"

    assert read_markdown(first).links == ("/topics/a.md",)
    assert read_markdown(first).numbers == (BracketedNumber("1", 0, True),)
    assert read_markdown(second).links == ()
    assert read_markdown(first) is read_markdown(first)
    assert parsed == [first, second]

    forget_readings()

    assert read_markdown(first).links == ("/topics/a.md",)
    assert parsed == [first, second, first]


def test_a_text_that_cannot_be_encoded_is_read_like_any_other() -> None:
    markdown = "An unpaired surrogate \ud800, [a link](/topics/guide.md) and a marker [1].\n"

    assert read_markdown(markdown).links == ("/topics/guide.md",)
    assert read_markdown(markdown).numbers == (BracketedNumber("1", 0, True),)
