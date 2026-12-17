# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What is read out of the Markdown of a document body.

Parsing Markdown costs far more than everything else that reading a document involves, and one
command asks about the same bodies many times: lint follows the links of a body and checks its
citations, and so does every review that is built from it. So a body is parsed once for all
that is read out of it. What was found is remembered by the text it was found in, never by
path or modification time, so a changed file can never be answered from memory.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from hashlib import sha256

from markdown_it import MarkdownIt
from markdown_it.token import Token

from bundlewalker.okf.cache import BoundedCache

MAX_NUMBERS_OF_A_KIND = 4_096
"""How many bracketed numbers in the text, and how many outside it, one reading records."""

_MAX_DIGITS_KEPT = 32
_BRACKETED_NUMBER = re.compile(r"\[(\d+)]")
_NUMBER = re.compile(r"\d+")


def _parser() -> MarkdownIt:
    parser = MarkdownIt("commonmark").enable("table")
    # A backslash before a bracket says that the bracket is only a bracket. Left to itself the
    # parser joins an escaped character to the text around it, and after that the escaped
    # bracket cannot be told from a plain one.
    parser.core.ruler.disable("text_join")
    return parser


_MARKDOWN = _parser()


@dataclass(frozen=True, slots=True)
class BracketedNumber:
    """A number in square brackets, such as the ``[3]`` that marks a citation."""

    digits: str
    """Its digits. Of a number longer than any that is of use, only the first are kept."""
    line: int
    """The line it stands on in a block of code or HTML; else the line its block starts on."""
    in_text: bool
    """Whether a reader meets it as text: not in code, an HTML tag or an image's description."""


@dataclass(frozen=True, slots=True)
class LastBlock:
    """The block a text ends with, if it is of a kind that takes in whatever follows it.

    A fenced code block that is never closed runs to the end of the text, and so do some blocks
    of HTML. Text added below such a block becomes part of it.
    """

    first_line: int
    end_line: int
    """The line after its last."""
    fence: str | None
    """The characters that open the block and would close it; none for a block of HTML."""


@dataclass(frozen=True, slots=True)
class MarkdownReading:
    """What was read out of one text."""

    visible_links: tuple[str, ...]
    links: tuple[str, ...]
    """The target of every link, in reading order."""
    numbers: tuple[BracketedNumber, ...]
    """The bracketed numbers, in reading order, up to the limit for each kind."""
    heading_lines: frozenset[int]
    """The lines on which a heading of the document itself starts, not one inside a block."""
    last_block: LastBlock | None


_READINGS = BoundedCache[bytes, MarkdownReading](budget=32 * 1024 * 1024)


def read_markdown(markdown: str) -> MarkdownReading:
    """Return what the text holds, parsing it only if this text was not read before."""
    key = sha256(markdown.encode("utf-8", "surrogatepass")).digest()
    reading = _READINGS.get(key)
    if reading is None:
        reading = _read(markdown)
        _READINGS.put(key, reading, _cost(reading))
    return reading


def forget_readings() -> None:
    """Forget what was read so far."""
    _READINGS.clear()


def extract_links(markdown: str) -> tuple[str, ...]:
    """Return the link targets of a text that is read once and not again."""
    return _read(markdown).links


def _read(markdown: str) -> MarkdownReading:
    links: list[str] = []
    visible: list[str] = []
    numbers = _Numbers()
    heading_lines: set[int] = set()
    last: Token | None = None
    line = 0
    for token in _MARKDOWN.parse(markdown):
        if token.map is not None:
            line = token.map[0]
        if token.level == 0:
            last = token
        kind = token.type
        if kind == "inline":
            children = token.children or []
            links.extend(_links(children))
            visible.extend(_links(children, visible_only=True))
            _read_inline(children, line, numbers)
        elif kind == "fence":
            numbers.add_lines(token.content, line + 1, in_text=False)
        elif kind == "code_block":
            numbers.add_lines(token.content, line, in_text=False)
        elif kind == "html_block":
            # HTML is passed on as it is, so what stands in it is text that a reader sees.
            numbers.add_lines(token.content, line, in_text=True)
        elif kind == "heading_open" and token.level == 0:
            heading_lines.add(line)
    return MarkdownReading(
        links=tuple(links),
        visible_links=tuple(visible),
        numbers=tuple(numbers.found),
        heading_lines=frozenset(heading_lines),
        last_block=_last_block(last),
    )


def _last_block(token: Token | None) -> LastBlock | None:
    if token is None or token.map is None or token.type not in {"fence", "html_block"}:
        return None
    first_line, end_line = token.map
    return LastBlock(first_line, end_line, token.markup if token.type == "fence" else None)


def _links(tokens: Iterable[Token], *, visible_only: bool = False) -> Iterator[str]:
    for token in tokens:
        if token.type == "link_open" and isinstance(href := token.attrGet("href"), str):
            yield href
        if token.children and (not visible_only or token.type != "image"):
            yield from _links(token.children, visible_only=visible_only)


def _read_inline(children: Sequence[Token], line: int, numbers: _Numbers) -> None:
    for index, child in enumerate(children):
        kind = child.type
        if kind == "text":
            numbers.add_all(child.content, line, in_text=True)
        elif kind == "link_open":
            # "[3](/sources/a.md)" is a marker that leads to its source. The brackets belong
            # to the link, and what is left of it as text is the number alone.
            digits = _text_of_link(children, index)
            if digits is not None and _NUMBER.fullmatch(digits):
                numbers.add(digits, line, in_text=True)
        elif kind in {"code_inline", "html_inline", "image"}:
            numbers.add_all(child.content, line, in_text=False)


def _text_of_link(children: Sequence[Token], opening: int) -> str | None:
    """Return the text of a link that consists of nothing but one run of text."""
    if opening + 2 >= len(children):
        return None
    text, closing = children[opening + 1], children[opening + 2]
    if text.type != "text" or closing.type != "link_close":
        return None
    return text.content


class _Numbers:
    """Collects bracketed numbers and stops recording a kind at its limit."""

    def __init__(self) -> None:
        self.found: list[BracketedNumber] = []
        self._room = {True: MAX_NUMBERS_OF_A_KIND, False: MAX_NUMBERS_OF_A_KIND}

    def add(self, digits: str, line: int, *, in_text: bool) -> None:
        if self._room[in_text] > 0:
            self._room[in_text] -= 1
            self.found.append(BracketedNumber(digits[:_MAX_DIGITS_KEPT], line, in_text))

    def add_all(self, content: str, line: int, *, in_text: bool) -> None:
        if "[" in content:
            for digits in _BRACKETED_NUMBER.findall(content):
                self.add(digits, line, in_text=in_text)

    def add_lines(self, content: str, first_line: int, *, in_text: bool) -> None:
        if "[" in content:
            for offset, text in enumerate(content.split("\n")):
                self.add_all(text, first_line + offset, in_text=in_text)


def _cost(reading: MarkdownReading) -> int:
    """Estimate the memory that a reading takes, in bytes."""
    links = sum(64 + len(link) for link in reading.links)
    numbers = sum(120 + len(number.digits) for number in reading.numbers)
    return 512 + 8 * len(reading.visible_links) + links + numbers + 64 * len(reading.heading_lines)
