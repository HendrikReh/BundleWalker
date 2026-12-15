# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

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
