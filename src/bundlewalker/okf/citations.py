# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""The form of the citations in a document body, stated once.

A claim carries a marker, ``[n]``. Below the heading ``# Citations`` stands one reference for
each number: a line that names the cited concept and may end in the raw lines that support the
claim. A proposal, an answer and a wiki are all held to this form, each with errors of its own,
so what the form is and where its limits lie is decided here and nowhere else.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from urllib.parse import quote

from bundlewalker.domain import MAX_CITATION_LINE, MAX_CITATIONS, Citation

MAX_MARKERS = 1_000
"""How many markers one text may hold. A number may stand in it more than once."""

_HEADING = "# Citations"
_HEADING_LINE = re.compile(r"^# Citations[ \t]*$", re.MULTILINE)
_MARKER = re.compile(r"\[(\d+)]")
_REFERENCE_PREFIX = re.compile(r"^\[(\d+)]")
_REFERENCE = re.compile(
    r"^\[(?P<number>\d+)]\s+\[[^]]+]\((?P<target>[^)]+)\)"
    r"(?:\s+[—-]\s+raw lines (?P<start>\d+)[\u2013-](?P<end>\d+))?\s*$"
)
_MAX_NUMBER_DIGITS = len(str(MAX_CITATIONS))
_MAX_LINE_DIGITS = len(str(MAX_CITATION_LINE))


class MarkerProblem(Enum):
    """The limit that a marker broke."""

    TOO_MANY = "more markers than one text may hold"
    TOO_MANY_DIGITS = "a number with more digits than the largest citation number has"
    TOO_LARGE = "a number above the largest citation number"
    ZERO = "the number zero"


@dataclass(frozen=True, slots=True)
class MarkerScan:
    """The markers of a text in reading order, up to the first that breaks a limit."""

    numbers: tuple[int, ...]
    problem: MarkerProblem | None = None


@dataclass(frozen=True, slots=True)
class CitationLayout:
    """A document body, divided at its heading ``# Citations``."""

    body: str
    heading: tuple[int, int] | None
    """Where the line of the heading starts and ends in the body."""

    @property
    def claims(self) -> str:
        """The body above the heading: all of it, if there is none."""
        return self.body if self.heading is None else self.body[: self.heading[0]]

    @property
    def references(self) -> str:
        """What stands below the heading: nothing, if there is none."""
        return "" if self.heading is None else self.body[self.heading[1] :]

    def claim_markers(self) -> MarkerScan:
        """Scan the claims for markers."""
        return _scan(self.claims)

    def markers(self) -> MarkerScan:
        """Scan the whole body for markers, the references included."""
        return _scan(self.body)


@dataclass(frozen=True, slots=True)
class Reference:
    """One line below the heading, as far as it could be read."""

    number: int
    target: str
    start_line: int | None
    end_line: int | None


def read_citations(body: str) -> CitationLayout:
    """Find the heading that divides a body into claims and references."""
    heading = _HEADING_LINE.search(body)
    return CitationLayout(body, None if heading is None else heading.span())


def with_references(claims: str, references: Iterable[str]) -> str:
    """Return the claims with the heading and one line for each reference below them."""
    return f"{claims.rstrip()}\n\n{_HEADING}\n\n" + "\n".join(references)


def render_reference(citation: Citation, title: str) -> str:
    """Render the line that stands below the heading for one citation."""
    escaped_title = title.replace("\\", "\\\\").replace("[", r"\[").replace("]", r"\]")
    target = quote(f"/{citation.concept_id}.md", safe="/")
    rendered = f"[{citation.number}] [{escaped_title}]({target})"
    if citation.start_line is not None:
        assert citation.end_line is not None
        rendered += f" — raw lines {citation.start_line}\u2013{citation.end_line}"
    return rendered


def parse_references(text: str) -> tuple[list[Reference], list[str]]:
    """Read the references of a body.

    A line that does not start with a marker is not a reference. Returned beside the
    references are the numbers, shortened for display, of the lines that start with a marker
    and are not of the form that ``render_reference`` writes, or name a number or a raw line
    beyond the limits.
    """
    references: list[Reference] = []
    malformed: list[str] = []
    for line in text.splitlines():
        prefix = _REFERENCE_PREFIX.match(line)
        if prefix is None:
            continue
        match = _REFERENCE.fullmatch(line)
        if match is None:
            malformed.append(_shortened(prefix.group(1)))
            continue
        number = _bounded_positive_int(match.group("number"), MAX_CITATIONS, _MAX_NUMBER_DIGITS)
        start = match.group("start")
        end = match.group("end")
        start_line = (
            _bounded_positive_int(start, MAX_CITATION_LINE, _MAX_LINE_DIGITS)
            if start is not None
            else None
        )
        end_line = (
            _bounded_positive_int(end, MAX_CITATION_LINE, _MAX_LINE_DIGITS)
            if end is not None
            else None
        )
        if number is None or (start is not None and (start_line is None or end_line is None)):
            malformed.append(_shortened(match.group("number")))
            continue
        references.append(
            Reference(
                number=number,
                target=match.group("target"),
                start_line=start_line,
                end_line=end_line,
            )
        )
    return references, malformed


def _scan(text: str) -> MarkerScan:
    numbers: list[int] = []
    for count, match in enumerate(_MARKER.finditer(text), start=1):
        if count > MAX_MARKERS:
            return MarkerScan(tuple(numbers), MarkerProblem.TOO_MANY)
        digits = match.group(1)
        # The digits are counted before they are converted: a text may hold a number that is
        # thousands of digits long.
        if len(digits) > _MAX_NUMBER_DIGITS:
            return MarkerScan(tuple(numbers), MarkerProblem.TOO_MANY_DIGITS)
        number = int(digits)
        if number > MAX_CITATIONS:
            return MarkerScan(tuple(numbers), MarkerProblem.TOO_LARGE)
        if number < 1:
            return MarkerScan(tuple(numbers), MarkerProblem.ZERO)
        numbers.append(number)
    return MarkerScan(tuple(numbers))


def _bounded_positive_int(digits: str, maximum: int, max_digits: int) -> int | None:
    if len(digits) > max_digits:
        return None
    value = int(digits)
    return value if 1 <= value <= maximum else None


def _shortened(digits: str) -> str:
    return digits if len(digits) <= _MAX_NUMBER_DIGITS else f"{digits[:3]}..."
