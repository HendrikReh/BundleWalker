# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What the rules on citations accept, set against what they accepted before.

Until markers were read from parsed Markdown, a marker was every bracketed number in the raw
text of a body, and the heading was the first line that read ``# Citations``. That rule is
repeated here, and documents of the kind BundleWalker writes are made in quantity, to show two
things: what was accepted is not refused now, and a bracketed number in code no longer decides
anything.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bundlewalker.agents.query import validate_cited_answer
from bundlewalker.changes import ChangeValidationContext, validate_change_set
from bundlewalker.domain import (
    MAX_CITATIONS,
    ChangeOperation,
    ChangeSet,
    Citation,
    CitedAnswer,
    ConceptType,
    DraftConcept,
)
from bundlewalker.errors import BundleWalkerError
from bundlewalker.okf.citations import MAX_MARKERS, parse_references
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.lint import lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.workspace import RawSource, Workspace, initialize_workspace, load_raw_source

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)
FENCE = "```"
TARGET = "/topics/target.md"
SAMPLES = 240

_MARKER_BEFORE = re.compile(r"\[(\d+)]")
_HEADING_BEFORE = re.compile(r"^# Citations[ \t]*$", re.MULTILINE)


def _markers_before(text: str) -> list[int] | None:
    """Return the markers that the rule of before found, or None if one broke a limit."""
    numbers: list[int] = []
    for count, match in enumerate(_MARKER_BEFORE.finditer(text), start=1):
        digits = match.group(1)
        if count > MAX_MARKERS or len(digits) > len(str(MAX_CITATIONS)):
            return None
        if not 1 <= int(digits) <= MAX_CITATIONS:
            return None
        numbers.append(int(digits))
    return numbers


def _lint_accepted_before(body: str) -> bool:
    heading = _HEADING_BEFORE.search(body)
    claims = body if heading is None else body[: heading.start()]
    references, malformed = parse_references("" if heading is None else body[heading.end() :])
    markers = _markers_before(claims)
    numbers = [reference.number for reference in references]
    return (
        markers is not None
        and not malformed
        and set(markers) == set(numbers)
        and len(numbers) == len(set(numbers))
        and sorted(numbers) == list(range(1, len(numbers) + 1))
    )


def _writer_accepted_before(claims: str, citations: int) -> bool:
    """Say whether a proposal or an answer with these claims and citations was accepted."""
    markers = _markers_before(claims)
    return markers is not None and list(dict.fromkeys(markers)) == list(range(1, citations + 1))


class _Numbers:
    """Hands out the numbers 1 to ``citations`` so that each is first used after the one before."""

    def __init__(self, rng: random.Random, citations: int) -> None:
        self._rng = rng
        self._citations = citations
        self.used = 0
        self._in_text: set[int] = set()
        self._outside_first: set[int] = set()

    def pick(self, *, in_text: bool) -> int:
        if self.used < self._citations and (self.used == 0 or self._rng.random() < 0.6):
            self.used += 1
            number = self.used
        else:
            number = self._rng.randint(1, self.used)
        if in_text:
            self._in_text.add(number)
        elif number not in self._in_text:
            self._outside_first.add(number)
        return number

    @property
    def outside_then_in_text(self) -> bool:
        """Whether a number stands in code or the like first and in the text only later."""
        return bool(self._outside_first & self._in_text)


type _Maker = Callable[[_Numbers], str]

_IN_TEXT: tuple[_Maker, ...] = (
    lambda numbers: f"A claim [{numbers.pick(in_text=True)}] in a paragraph.",
    lambda numbers: f"A marker that is a link [{numbers.pick(in_text=True)}]({TARGET}).",
    lambda numbers: f"A link around a marker [[{numbers.pick(in_text=True)}]]({TARGET}).",
    lambda numbers: f"*A stressed claim [{numbers.pick(in_text=True)}]* and more.",
    lambda numbers: f"## A section [{numbers.pick(in_text=True)}]",
    lambda numbers: f"- An item [{numbers.pick(in_text=True)}]\n- Another item.",
    lambda numbers: f"> A quoted claim [{numbers.pick(in_text=True)}]",
    lambda numbers: f"<div>\nA claim in an HTML block [{numbers.pick(in_text=True)}]\n</div>",
    lambda numbers: (
        f"Two claims [{numbers.pick(in_text=True)}] in one paragraph "
        f"[{numbers.pick(in_text=True)}]."
    ),
    lambda _numbers: r"A paragraph without a marker, with an escaped \[9\] and `plain code`.",
)
_OUTSIDE: tuple[_Maker, ...] = (
    lambda numbers: f"The element `rows[{numbers.pick(in_text=False)}]` in a code span.",
    lambda numbers: f"{FENCE}python\nvalue = rows[{numbers.pick(in_text=False)}]\n{FENCE}",
    lambda numbers: f"~~~~\nvalue = rows[{numbers.pick(in_text=False)}]\n~~~~",
    lambda numbers: f"A paragraph.\n\n    value = rows[{numbers.pick(in_text=False)}]",
    lambda numbers: f"![A figure of [{numbers.pick(in_text=False)}]](figure.png)",
    lambda numbers: f'A <span title="[{numbers.pick(in_text=False)}]">tag</span> in a paragraph.',
    lambda numbers: f"- An item:\n\n  {FENCE}\n  rows[{numbers.pick(in_text=False)}]\n  {FENCE}",
)
_OPEN_AT_THE_END: tuple[_Maker, ...] = (
    lambda _numbers: f"{FENCE}python\nthis block is never closed",
    lambda numbers: f"{FENCE}python\nvalue = rows[{numbers.pick(in_text=False)}]",
    lambda _numbers: "~~~~\nthis block is never closed\n",
)


@dataclass(frozen=True)
class _Document:
    blocks: tuple[str, ...]
    citations: int
    outside_then_in_text: bool

    @property
    def claims(self) -> str:
        return "\n\n".join(self.blocks) + "\n"

    @property
    def body(self) -> str:
        """The body as it was rendered before: the claims and, below them, the references."""
        if not self.citations:
            return self.claims
        references = (f"[{number}] [Target]({TARGET})" for number in range(1, self.citations + 1))
        return f"{self.claims.rstrip()}\n\n# Citations\n\n" + "\n".join(references) + "\n"


def _document(rng: random.Random, *, marked_in_text: bool) -> _Document:
    """Make a document whose citations are numbered in the order of first use.

    With ``marked_in_text`` every number stands in the text and nowhere else, and no block is
    left open. Without it a number may also stand, or only stand, in code, in the description
    of an image or in an HTML tag, and the claims may end in a block that is never closed.
    """
    citations = rng.randint(0, 6)
    numbers = _Numbers(rng, citations)
    makers = _IN_TEXT if marked_in_text else _IN_TEXT + _OUTSIDE
    blocks = ["# A document"]
    while numbers.used < citations or len(blocks) < 3:
        maker = rng.choice(makers) if citations else _IN_TEXT[-1]
        blocks.append(maker(numbers))
    if citations and not marked_in_text and rng.random() < 0.25:
        blocks.append(rng.choice(_OPEN_AT_THE_END)(numbers))
    return _Document(tuple(blocks), citations, numbers.outside_then_in_text)


def _code(rng: random.Random, citations: int) -> str:
    """Make a block that holds bracketed numbers in code and no marker."""
    pool = [0, 0, 1, 2, citations, citations + 1, 7, 4096, 10**30]
    first, second = rng.choice(pool), rng.choice(pool)
    return rng.choice(
        (
            f"{FENCE}python\nfirst = rows[0]\nvalue = table[{first}][{second}]\n{FENCE}",
            f"Compare `rows[{first}]` with `rows[{second}]`.",
            f"A paragraph.\n\n    buffer[{first}] = rows[{second}]",
            f"- An item:\n\n  {FENCE}\n  rows[{first}] = rows[{second}]\n  {FENCE}",
        )
    )


def _with_code(rng: random.Random, document: _Document) -> _Document:
    blocks = list(document.blocks)
    for _ in range(rng.randint(1, 4)):
        blocks.insert(rng.randint(0, len(blocks)), _code(rng, document.citations))
    return _Document(tuple(blocks), document.citations, document.outside_then_in_text)


def _workspace(tmp_path: Path) -> tuple[Workspace, RawSource]:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    target = workspace.wiki_dir / "topics" / "target.md"
    target.write_text(
        "---\ntype: Topic\ntitle: Target\ndescription: What is cited.\n---\n\n# Target\n",
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)
    raw = tmp_path / "source.txt"
    raw.write_text("line one\nline two\n", encoding="utf-8")
    return workspace, load_raw_source(raw, workspace)


def _documents_that_lint_refuses(workspace: Workspace, documents: list[_Document]) -> set[int]:
    for index, document in enumerate(documents):
        (workspace.wiki_dir / "topics" / f"sample-{index:03}.md").write_text(
            "---\ntype: Topic\ntitle: Sample\ndescription: A sample.\n---\n\n" + document.body,
            encoding="utf-8",
        )
    refused: set[int] = set()
    for finding in lint_bundle(workspace.wiki_dir, workspace):
        if finding.code == "CITATION001" and finding.path is not None:
            refused.add(int(finding.path.removeprefix("topics/sample-").removesuffix(".md")))
    return refused


def _proposal_is_accepted(workspace: Workspace, source: RawSource, document: _Document) -> bool:
    def draft(path: str, concept_type: ConceptType, body: str, citations: int) -> DraftConcept:
        return DraftConcept(
            operation=ChangeOperation.CREATE,
            path=path,
            type=concept_type,
            title="A draft",
            description="A concise description.",
            tags=["samples"],
            body=body,
            citations=[
                Citation(number=number, concept_id=source.concept_id)
                for number in range(1, citations + 1)
            ],
        )

    change_set = ChangeSet(
        summary="Integrated an incoming source.",
        source_sha256=source.sha256,
        drafts=[
            draft(source.concept_id, ConceptType.SOURCE, "# Source\n\nA claim [1].\n", 1),
            draft("topics/sample", ConceptType.TOPIC, document.claims, document.citations),
        ],
    )
    context = ChangeValidationContext(
        mode="ingest",
        repository=OkfRepository(workspace.wiki_dir),
        readable_concepts=frozenset(),
        source=source,
    )
    try:
        validate_change_set(change_set, context)
    except BundleWalkerError:
        return False
    return True


def _answer_is_accepted(workspace: Workspace, document: _Document) -> bool:
    answer = CitedAnswer(
        title="An answer",
        body=document.claims,
        citations=[
            Citation(number=number, concept_id="topics/target")
            for number in range(1, document.citations + 1)
        ],
    )
    try:
        validate_cited_answer(
            answer,
            OkfRepository(workspace.wiki_dir),
            frozenset({"topics/target"}),
        )
    except BundleWalkerError:
        return False
    return True


def test_lint_refuses_no_document_that_it_accepted_before(tmp_path: Path) -> None:
    rng = random.Random(20261215)
    workspace, _ = _workspace(tmp_path)
    documents = [_document(rng, marked_in_text=False) for _ in range(SAMPLES)]
    accepted_before = {
        index for index, document in enumerate(documents) if _lint_accepted_before(document.body)
    }

    refused = _documents_that_lint_refuses(workspace, documents)

    assert len(accepted_before) > SAMPLES * 9 // 10, "the samples are documents of before"
    assert sum(1 for document in documents if document.blocks[-1].count(FENCE) == 1) > 10
    assert refused & accepted_before == set()


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_proposal_or_answer_that_was_accepted_before_is_refused(
    tmp_path: Path,
    seed: int,
) -> None:
    # One kind of body is left out: a number that stands in code first and in the text only
    # later. The number in code no longer counts once the text marks the citation, so the
    # order of first use is now the order in the text alone.
    rng = random.Random(seed)
    workspace, source = _workspace(tmp_path)
    documents = [_document(rng, marked_in_text=False) for _ in range(SAMPLES // 3)]
    samples = [
        document
        for document in documents
        if _writer_accepted_before(document.claims, document.citations)
        and not document.outside_then_in_text
    ]

    refused = [
        document.claims
        for document in samples
        if not _proposal_is_accepted(workspace, source, document)
        or (document.citations and not _answer_is_accepted(workspace, document))
    ]

    assert len(samples) > len(documents) // 3
    assert refused == []


def test_bracketed_numbers_in_code_decide_nothing(tmp_path: Path) -> None:
    rng = random.Random(20261216)
    workspace, source = _workspace(tmp_path)
    documents = [_with_code(rng, _document(rng, marked_in_text=True)) for _ in range(SAMPLES // 2)]

    refused_by_lint = _documents_that_lint_refuses(workspace, documents)
    refused_by_a_writer = [
        document.claims
        for document in documents
        if not _proposal_is_accepted(workspace, source, document)
        or (document.citations and not _answer_is_accepted(workspace, document))
    ]
    refused_before = [
        document
        for document in documents
        if not _lint_accepted_before(document.body)
        or not _writer_accepted_before(document.claims, document.citations)
    ]

    assert refused_by_lint == set()
    assert refused_by_a_writer == []
    assert len(refused_before) > len(documents) * 3 // 4, "the code made the difference"
