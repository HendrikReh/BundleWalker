# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""The form of the citations in a document body, stated once.

A claim carries a marker, ``[n]``. Below the heading ``# Citations`` stands one reference for
each number: a line that names the cited concept and may end in the raw lines that support the
claim. A proposal, an answer and a wiki are all held to this form, each with errors of its own,
so what the form is and where its limits lie is decided here and nowhere else.

Markers and the heading are read from the Markdown of a body, not from its raw text. A
bracketed number in code is an index or an example, and a line ``# Citations`` that a code
block shows is part of the code.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from enum import Enum
from urllib.parse import quote

from bundlewalker.domain import MAX_CITATION_LINE, MAX_CITATIONS, Citation
from bundlewalker.okf.markdown import BracketedNumber, LastBlock, MarkdownReading, read_markdown

MAX_MARKERS = 1_000
"""How many markers one text may hold. A number may stand in it more than once.

A reading of Markdown records more bracketed numbers than this, so a text that breaks the
limit is always seen to break it.
"""

_HEADING = "# Citations"
_HEADING_LINE = re.compile(r"^# Citations[ \t]*$", re.MULTILINE)
_LINE_END = re.compile(r"\r\n?|\n")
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
    numbers: tuple[BracketedNumber, ...]
    """The bracketed numbers of the body, in reading order."""
    claim_count: int
    """How many of the numbers stand above the heading."""

    @property
    def claims(self) -> str:
        """The body above the heading: all of it, if there is none."""
        return self.body if self.heading is None else self.body[: self.heading[0]]

    @property
    def references(self) -> str:
        """What stands below the heading: nothing, if there is none."""
        return "" if self.heading is None else self.body[self.heading[1] :]

    def claim_markers(self, cited: Collection[int] = ()) -> MarkerScan:
        """Scan the claims for markers.

        ``cited`` are the numbers of the citations that the body has: those of its references,
        or of the structured citations that come with it.
        """
        return _scan(self.numbers[: self.claim_count], cited)

    def markers(self, cited: Collection[int] = ()) -> MarkerScan:
        """Scan the whole body for markers, the references included."""
        return _scan(self.numbers, cited)


@dataclass(frozen=True, slots=True)
class Reference:
    """One line below the heading, as far as it could be read."""

    number: int
    target: str
    start_line: int | None
    end_line: int | None


def read_citations(body: str) -> CitationLayout:
    """Find the heading that divides a body into claims and references."""
    body = body.replace("\r\n", "\n")
    reading = read_markdown(body)
    numbers = reading.numbers
    heading = _find_heading(body, reading)
    if heading is None:
        return CitationLayout(body, None, numbers, len(numbers))
    line, span = heading
    below = (index for index, number in enumerate(numbers) if number.line >= line)
    return CitationLayout(body, span, numbers, next(below, len(numbers)))


def with_references(claims: str, references: Iterable[str]) -> str:
    """Return the claims with the heading and one line for each reference below them.

    Claims that end in a fenced code block which is never closed would take the heading and
    the references into the block. The block is closed first.
    """
    claims = claims.rstrip()
    section = f"\n\n{_HEADING}\n\n" + "\n".join(references)
    last = read_markdown(claims).last_block
    if last is not None and last.fence is not None and _takes_in_what_follows(claims, last):
        closed = f"{claims}\n{last.fence}{section}"
        # Closing a block that was closed already would open a new one, so the outcome is
        # read back before it is used.
        heading_line = _line_of(closed, len(closed) - len(section) + 2)
        if heading_line in read_markdown(closed).heading_lines:
            return closed
    return claims + section


def render_reference(citation: Citation, title: str) -> str:
    """Render the line that stands below the heading for one citation."""
    escaped_title = title.replace("\\", "\\\\").replace("[", r"\[").replace("]", r"\]")
    rendered = f"[{citation.number}] [{escaped_title}]({reference_target(citation)})"
    if citation.start_line is not None:
        assert citation.end_line is not None
        rendered += f" — raw lines {citation.start_line}\u2013{citation.end_line}"
    return rendered


def reference_target(citation: Citation) -> str:
    """Return the path of the cited concept from the root of the bundle, as a link has it."""
    return quote(f"/{citation.concept_id}.md", safe="/")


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


def _find_heading(body: str, reading: MarkdownReading) -> tuple[int, tuple[int, int]] | None:
    """Return the line that the heading stands on and its place in the body.

    The heading is the first line ``# Citations`` that Markdown reads as a heading. In a block
    of code or HTML such a line is part of the block, with one exception: a block that is never
    closed has taken in everything below it, the heading and the references with it. A body
    like that was divided at the line before Markdown was consulted, and still is.
    """
    if _HEADING not in body:
        return None
    passed_over: list[tuple[int, tuple[int, int]]] = []
    line = 0
    position = 0
    for match in _HEADING_LINE.finditer(body):
        line += _line_of(body, match.start(), since=position)
        position = match.start()
        if line in reading.heading_lines:
            return line, match.span()
        passed_over.append((line, match.span()))
    last = reading.last_block
    if last is not None and passed_over and _takes_in_what_follows(body, last):
        for line, span in passed_over:
            if last.first_line < line < last.end_line:
                return line, span
    return None


def _line_of(text: str, position: int, *, since: int = 0) -> int:
    """Count the lines from ``since`` to a position, as Markdown counts them."""
    return sum(1 for _ in _LINE_END.finditer(text, since, position))


def _takes_in_what_follows(text: str, block: LastBlock) -> bool:
    """Say whether what is written below the last block of a text becomes part of the block."""
    if block.fence is None:
        # A block of HTML ends at a blank line, at its closing tag, or never, depending on how
        # it starts. Reading it as open keeps a body divided in it as it always was.
        return True
    if block.end_line - block.first_line < 2:
        return True
    fence = block.fence
    closing = re.compile(rf" {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*")
    return closing.fullmatch(_LINE_END.split(text)[block.end_line - 1]) is None


def _scan(numbers: Sequence[BracketedNumber], cited: Collection[int]) -> MarkerScan:
    values = [(_value(number.digits), number.in_text) for number in numbers]
    marked = {value for value, in_text in values if in_text and isinstance(value, int)}
    found: list[int] = []
    for value, in_text in values:
        # A bracketed number outside the text is no marker. One exception keeps bodies valid
        # that were accepted when every bracketed number counted: a citation that the text
        # never marks is taken as marked where its number stands in code.
        if not in_text and (not isinstance(value, int) or value not in cited or value in marked):
            continue
        if len(found) == MAX_MARKERS:
            return MarkerScan(tuple(found), MarkerProblem.TOO_MANY)
        if isinstance(value, MarkerProblem):
            return MarkerScan(tuple(found), value)
        found.append(value)
    return MarkerScan(tuple(found))


def _value(digits: str) -> int | MarkerProblem:
    # The digits are counted before they are converted: a text may hold a number that is
    # thousands of digits long.
    if len(digits) > _MAX_NUMBER_DIGITS:
        return MarkerProblem.TOO_MANY_DIGITS
    number = int(digits)
    if number > MAX_CITATIONS:
        return MarkerProblem.TOO_LARGE
    if number < 1:
        return MarkerProblem.ZERO
    return number


def _bounded_positive_int(digits: str, maximum: int, max_digits: int) -> int | None:
    if len(digits) > max_digits:
        return None
    value = int(digits)
    return value if 1 <= value <= maximum else None


def _shortened(digits: str) -> str:
    return digits if len(digits) <= _MAX_NUMBER_DIGITS else f"{digits[:3]}..."


def numbers_match(markers: Iterable[int], references: list[int]) -> bool:
    """Each marker has exactly one reference and each reference a marker, counted from 1."""
    return set(markers) == set(references) and sorted(references) == list(
        range(1, len(references) + 1)
    )
