# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import pytest

from bundlewalker.domain import MAX_CITATION_LINE, MAX_CITATIONS, Citation
from bundlewalker.okf.citations import (
    MAX_MARKERS,
    MarkerProblem,
    MarkerScan,
    Reference,
    parse_references,
    read_citations,
    render_reference,
    with_references,
)

FENCE = "```"


def test_a_body_is_divided_at_the_citations_heading() -> None:
    body = "# Agents\n\nA claim [1].\n\n# Citations\n\n[1] [Source](/sources/source.md)\n"

    layout = read_citations(body)

    assert layout.claims == "# Agents\n\nA claim [1].\n\n"
    assert layout.references == "\n\n[1] [Source](/sources/source.md)\n"


def test_a_body_without_the_heading_is_all_claims() -> None:
    layout = read_citations("# Agents\n\nA claim [1].\n")

    assert layout.claims == "# Agents\n\nA claim [1].\n"
    assert layout.references == ""
    assert layout.heading is None


@pytest.mark.parametrize("line", ["# Citations", "# Citations \t "])
def test_the_heading_may_end_in_spaces_and_tabs(line: str) -> None:
    layout = read_citations(f"A claim [1].\n\n{line}\n\n[1] reference\n")

    assert layout.claims == "A claim [1].\n\n"
    assert layout.references == "\n\n[1] reference\n"


@pytest.mark.parametrize(
    "line",
    ["## Citations", "# Citations and notes", " # Citations", "#Citations", "# citations"],
)
def test_no_other_line_is_the_heading(line: str) -> None:
    body = f"A claim [1].\n\n{line}\n\n[1] reference\n"

    assert read_citations(body).claims == body


def test_the_first_heading_divides_the_body() -> None:
    layout = read_citations("Claim.\n\n# Citations\n\nfirst\n\n# Citations\n\nsecond\n")

    assert layout.claims == "Claim.\n\n"
    assert layout.references == "\n\nfirst\n\n# Citations\n\nsecond\n"


def test_a_line_in_a_code_block_is_not_the_heading() -> None:
    body = (
        "A claim [1].\n\n"
        f"{FENCE}markdown\n# Citations\n\n[9] an example of a reference\n{FENCE}\n\n"
        "A closing paragraph [2].\n"
    )

    layout = read_citations(body)

    assert layout.heading is None
    assert layout.claims == body
    assert layout.references == ""
    assert layout.claim_markers() == MarkerScan((1, 2))


def test_the_heading_below_a_code_block_that_holds_the_line_divides_the_body() -> None:
    claims = f"A claim [1].\n\n{FENCE}markdown\n# Citations\n\n[9] an example\n{FENCE}\n\n"
    body = f"{claims}# Citations\n\n[1] [Source](/sources/source.md)\n"

    layout = read_citations(body)

    assert layout.claims == claims
    assert layout.references == "\n\n[1] [Source](/sources/source.md)\n"
    assert layout.claim_markers() == MarkerScan((1,))


def test_a_line_in_an_html_block_that_more_text_follows_is_not_the_heading() -> None:
    body = "A claim [1].\n\n<div>\n# Citations\n</div>\n\nMore text [2].\n"

    layout = read_citations(body)

    assert layout.claims == body
    assert layout.claim_markers() == MarkerScan((1, 2))


@pytest.mark.parametrize(
    ("opening", "content"),
    [
        (f"{FENCE}python", "first = rows[0]"),
        ("~~~~", "first = rows[0]"),
        ("<!--", "a comment that never ends"),
        ("<pre>", "preformatted text that never ends"),
    ],
    ids=["fence", "tilde-fence", "html-comment", "pre"],
)
def test_a_heading_that_an_unclosed_block_has_taken_in_still_divides_the_body(
    opening: str,
    content: str,
) -> None:
    # The writer left a block open, and the section written below it became part of the block.
    # A document of this kind was accepted before code was told apart from text.
    claims = f"A claim [1].\n\n{opening}\n{content}\n\n"
    body = f"{claims}# Citations\n\n[1] [Source](/sources/source.md)\n"

    layout = read_citations(body)

    assert layout.claims == claims
    assert layout.references == "\n\n[1] [Source](/sources/source.md)\n"
    assert layout.claim_markers(cited={1}) == MarkerScan((1,))


def test_a_line_in_a_code_block_that_is_closed_at_the_end_of_the_body_is_not_the_heading() -> None:
    body = f"A claim.\n\n{FENCE}markdown\n# Citations\n\n[1] an example\n{FENCE}\n"

    layout = read_citations(body)

    assert layout.heading is None
    assert layout.claim_markers(cited={1}) == MarkerScan((1,))
    assert layout.claim_markers() == MarkerScan(())


@pytest.mark.parametrize(
    "code",
    [
        "The program is `sys.argv[0]`.",
        f"{FENCE}python\nfirst = rows[0]\nbuffer[4096] = rows[{'9' * 5_000}]\n{FENCE}",
        "    first = rows[0]\n    third = rows[3]",
        f"- An item:\n\n  {FENCE}\n  rows[7]\n  {FENCE}",
        "~~~\n" + "rows[1] = rows[2]\n" * (MAX_MARKERS + 1) + "~~~",
    ],
    ids=["code-span", "fence", "indented", "fence-in-a-list", "more-than-the-limit"],
)
def test_a_number_in_code_is_no_marker(code: str) -> None:
    layout = read_citations(f"A claim [1].\n\n{code}\n\nAnother claim [2].\n")

    assert layout.claim_markers(cited={1, 2}) == MarkerScan((1, 2))
    assert layout.markers(cited={1, 2}) == MarkerScan((1, 2))


@pytest.mark.parametrize(
    ("claims", "numbers"),
    [
        (r"An escaped pair \[2\] is two brackets, and [1] is a marker.", (1,)),
        (
            "A marker may be a link [1](/sources/a.md), in brackets or not [[2]](/sources/b.md).",
            (1, 2),
        ),
        ("![Figure [2]](figure.png) shows it [1].", (1,)),
        ('The text of <span title="[2]">a tag</span> counts [1].', (1,)),
        ("<div>\nText in an HTML block counts [1].\n</div>", (1,)),
        ("# A heading [1]\n\n- An item [2]\n\n> A quote [3]", (1, 2, 3)),
    ],
    ids=["escaped", "links", "image", "html-tag", "html-block", "blocks"],
)
def test_a_marker_is_a_bracketed_number_in_the_text(claims: str, numbers: tuple[int, ...]) -> None:
    assert read_citations(claims).claim_markers(cited=set(numbers)) == MarkerScan(numbers)


def test_a_citation_that_the_text_never_marks_is_marked_by_its_number_in_code() -> None:
    # Before code was told apart from text this was a marker like any other, so a document
    # whose only marker for a citation stands in code must stay valid.
    body = f"A claim [1].\n\n{FENCE}python\nvalue = compute()  # [2]\n{FENCE}\n\nMore [3].\n"
    layout = read_citations(body)

    assert layout.claim_markers(cited={1, 2, 3}) == MarkerScan((1, 2, 3))
    assert layout.claim_markers(cited={1, 3}) == MarkerScan((1, 3))


def test_a_number_in_code_does_not_stand_for_a_citation_that_the_text_marks() -> None:
    layout = read_citations("Read `rows[2]` first [1], then the rest [2] of `rows[1]`.\n")

    assert layout.claim_markers(cited={1, 2}) == MarkerScan((1, 2))


def test_a_limit_is_broken_only_by_a_marker_in_the_text() -> None:
    in_code = read_citations("A claim [1] about `rows[0]` and `rows[101]`.\n")
    in_text = read_citations("A claim [1] about `rows[0]` and [101].\n")

    assert in_code.claim_markers(cited={1}) == MarkerScan((1,))
    assert in_text.claim_markers(cited={1}) == MarkerScan((1,), MarkerProblem.TOO_LARGE)


def test_the_markers_of_a_whole_body_include_those_of_its_references() -> None:
    body = (
        "A claim [1] about `rows[3]`.\n\n# Citations\n\n[1] [Source](/a.md)\n[2] [Other](/b.md)\n"
    )
    layout = read_citations(body)

    assert layout.claim_markers(cited={1, 2}) == MarkerScan((1,))
    assert layout.markers(cited={1, 2}) == MarkerScan((1, 1, 2))


def test_claim_markers_are_the_markers_above_the_heading_in_reading_order() -> None:
    layout = read_citations("One [2], two [1] and again [2].\n\n# Citations\n\n[3] reference\n")

    assert layout.claim_markers() == MarkerScan((2, 1, 2))
    assert layout.markers() == MarkerScan((2, 1, 2, 3))


@pytest.mark.parametrize(
    ("marker", "problem"),
    [
        ("[0]", MarkerProblem.ZERO),
        (f"[{MAX_CITATIONS + 1}]", MarkerProblem.TOO_LARGE),
        (f"[{'9' * (len(str(MAX_CITATIONS)) + 1)}]", MarkerProblem.TOO_MANY_DIGITS),
        # Python refuses to convert a number of this length, so it must never be converted.
        (f"[{'9' * 5_000}]", MarkerProblem.TOO_MANY_DIGITS),
    ],
)
def test_a_scan_ends_at_the_first_marker_that_breaks_a_limit(
    marker: str,
    problem: MarkerProblem,
) -> None:
    layout = read_citations(f"First [1], then [2], then {marker}, then [3].\n")

    assert layout.claim_markers() == MarkerScan((1, 2), problem)


def test_the_largest_citation_number_is_a_marker() -> None:
    assert read_citations(f"[{MAX_CITATIONS}]").claim_markers() == MarkerScan((MAX_CITATIONS,))


def test_a_text_holds_no_more_markers_than_the_limit() -> None:
    at_the_limit = read_citations("[1] " * MAX_MARKERS).claim_markers()
    above_it = read_citations("[1] " * (MAX_MARKERS + 1)).claim_markers()

    assert at_the_limit == MarkerScan((1,) * MAX_MARKERS)
    assert above_it == MarkerScan((1,) * MAX_MARKERS, MarkerProblem.TOO_MANY)


@pytest.mark.parametrize(
    ("citation", "title", "line"),
    [
        (
            Citation(number=1, concept_id="sources/source"),
            "A source",
            "[1] [A source](/sources/source.md)",
        ),
        (
            Citation(number=2, concept_id="sources/source", start_line=3, end_line=7),
            "A source",
            "[2] [A source](/sources/source.md) — raw lines 3\N{EN DASH}7",
        ),
        (
            Citation(number=3, concept_id="topics/c# and more"),
            r"Arrays [and] back\slashes",
            r"[3] [Arrays \[and\] back\\slashes](/topics/c%23%20and%20more.md)",
        ),
    ],
)
def test_a_reference_is_rendered_on_one_line(citation: Citation, title: str, line: str) -> None:
    assert render_reference(citation, title) == line


def test_a_rendered_reference_is_read_back_as_it_was_written() -> None:
    citations = [
        Citation(number=1, concept_id="sources/source", start_line=3, end_line=7),
        Citation(number=2, concept_id="topics/agents"),
    ]
    body = with_references(
        "A claim [1] and another [2].\n\n",
        (render_reference(citation, "A title") for citation in citations),
    )

    assert body == (
        "A claim [1] and another [2].\n\n"
        "# Citations\n\n"
        "[1] [A title](/sources/source.md) — raw lines 3\N{EN DASH}7\n"
        "[2] [A title](/topics/agents.md)"
    )
    assert parse_references(read_citations(body).references) == (
        [
            Reference(number=1, target="/sources/source.md", start_line=3, end_line=7),
            Reference(number=2, target="/topics/agents.md", start_line=None, end_line=None),
        ],
        [],
    )


@pytest.mark.parametrize(
    ("opening", "closing"),
    [(f"{FENCE}python", FENCE), ("~~~~", "~~~~"), (f"{FENCE}`markdown", f"{FENCE}`")],
    ids=["fence", "tilde-fence", "long-fence"],
)
def test_references_are_not_written_into_a_code_block_that_the_claims_leave_open(
    opening: str,
    closing: str,
) -> None:
    claims = f"A claim [1].\n\n{opening}\nfirst = rows[0]\n"

    body = with_references(claims, ["[1] [Source](/sources/source.md)"])

    assert body == (
        f"A claim [1].\n\n{opening}\nfirst = rows[0]\n{closing}\n\n"
        "# Citations\n\n[1] [Source](/sources/source.md)"
    )
    layout = read_citations(body)
    assert layout.claims == f"A claim [1].\n\n{opening}\nfirst = rows[0]\n{closing}\n\n"
    assert layout.claim_markers() == MarkerScan((1,))


@pytest.mark.parametrize(
    "claims",
    [
        f"A claim [1].\n\n{FENCE}python\nfirst = rows[0]\n{FENCE}\n",
        f"A claim [1].\n\n- An item:\n\n  {FENCE}\n  left open in the item\n",
        "A claim [1].\n\n    indented code\n",
        "A claim [1].\n\n<div>\nAn HTML block.\n</div>\n",
        "A claim [1].\n\n<!-- a comment that never ends\n",
    ],
    ids=["closed-fence", "fence-in-a-list", "indented", "html", "unclosed-html"],
)
def test_references_are_written_below_any_other_claims_as_they_are(claims: str) -> None:
    body = with_references(claims, ["[1] [Source](/sources/source.md)"])

    assert body == f"{claims.rstrip()}\n\n# Citations\n\n[1] [Source](/sources/source.md)"
    assert read_citations(body).claims == f"{claims.rstrip()}\n\n"


def test_a_line_span_may_be_written_with_plain_hyphens() -> None:
    references, malformed = parse_references("[1] [Source](/sources/source.md) - raw lines 3-7")

    assert references == [Reference(1, "/sources/source.md", 3, 7)]
    assert malformed == []


def test_only_a_line_that_starts_with_a_marker_is_a_reference() -> None:
    text = "\nSee also the notes.\n\n [1] [Indented](/a.md)\n[1] [Source](/sources/source.md)\n"

    assert parse_references(text) == ([Reference(1, "/sources/source.md", None, None)], [])


@pytest.mark.parametrize(
    ("line", "number"),
    [
        ("[1] stale", "1"),
        ("[2] [Source](/sources/source.md) and more", "2"),
        ("[3] [Source](/sources/source.md) — raw lines 3", "3"),
        ("[0] [Source](/sources/source.md)", "0"),
        (f"[{MAX_CITATIONS + 1}] [Source](/sources/source.md)", str(MAX_CITATIONS + 1)),
        (f"[4] [Source](/sources/source.md) — raw lines 1-{MAX_CITATION_LINE + 1}", "4"),
        ("[5] [Source](/sources/source.md) — raw lines 0-2", "5"),
        (f"[{'9' * 5_000}] [Source](/sources/source.md)", "999..."),
        (f"[{'9' * 5_000}] stale", "999..."),
    ],
)
def test_a_reference_of_another_form_or_beyond_the_limits_is_named_by_its_number(
    line: str,
    number: str,
) -> None:
    assert parse_references(f"[1] [Source](/sources/source.md)\n{line}\n") == (
        [Reference(1, "/sources/source.md", None, None)],
        [number],
    )
