# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""No sequence of reviews, edits and interruptions loses anything.

The other tests of transactions each set one situation up. This one makes them up: it ingests,
applies and discards, writes into the wiki by hand, loses raw sources, and ends operations at
any step or lets a step fail. After each operation that came to its end it looks at the whole
workspace, and compares it with what was done.

An ordinary run tries the same sequences every time. To search for longer, and elsewhere:

    BUNDLEWALKER_TEST_SEQUENCES=5000 uv run pytest tests/test_review_sequences.py
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import pytest
from hypothesis import HealthCheck, note, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from bundlewalker import files
from bundlewalker.domain import ReviewKind, ReviewStatus
from bundlewalker.errors import BundleWalkerError, TransactionError
from bundlewalker.transactions import (
    apply_pending_review,
    discard_pending_review,
    get_pending_review,
    prepare_transaction,
    recover_transactions,
    repair_transactions,
)
from bundlewalker.workspace import initialize_workspace
from tests.interruptions import Interruptions, private_entries, source_change
from tests.test_transaction_interruptions import NOW
from tests.trees import tree_bytes

type Fault = tuple[str, int] | None
"""A "crash" or an "error", and the step of an operation that it comes at, if it does."""

# The exchange of the two wikis is among the first steps of an apply, so those come up more
# often. A step that an operation does not have is one that it never gets to.
_STEP = st.integers(min_value=1, max_value=12) | st.integers(min_value=1, max_value=45)
FAULTS: st.SearchStrategy[Fault] = st.none() | st.tuples(st.sampled_from(["crash", "error"]), _STEP)

_LONGER_SEARCH = int(os.environ.get("BUNDLEWALKER_TEST_SEQUENCES", "0"))


class Fate(Enum):
    """What has become of the change that a review proposes."""

    OPEN = "open"
    """An operation on it was interrupted, and it can be either of the others."""
    PENDING = "pending"
    APPLIED = "applied"
    GONE = "gone"
    """Discarded, undone, or never prepared."""


@dataclass
class Change:
    """The Source document that one ingestion adds to the wiki."""

    claim: bytes
    """A text that only this document has."""
    base: dict[str, bytes]
    """The wiki that it was prepared for."""
    raw_source: Path
    """Where an apply stores the text that was ingested."""
    fate: Fate = Fate.OPEN


class Outcome(Enum):
    DONE = "done"
    REFUSED = "refused"
    INTERRUPTED = "interrupted"


class ReviewSequences(RuleBasedStateMachine):
    """One workspace, and what must be true of it after all that has happened."""

    def __init__(self) -> None:
        super().__init__()
        self.directory = Path(tempfile.mkdtemp(prefix="bundlewalker-sequences-"))
        self.patches = pytest.MonkeyPatch()
        # Takes the drive some milliseconds each time, and nothing here can tell.
        self.patches.setattr(files, "_FULL_FLUSH", None)
        self.interruptions = Interruptions(self.patches)
        self.workspace = initialize_workspace(self.directory / "knowledge", occurred_at=NOW)
        self.number = 0
        self.changes: dict[str, Change] = {}
        self.review_id: str | None = None
        self.under_review: str | None = None
        self.written: dict[str, bytes] = {}
        """What a person or another program wrote into the wiki last, by path."""
        self.unsettled = False
        """An operation was interrupted, and nothing has come to its end since."""
        self.changed_since = False
        """Somebody changed after that what recovery goes by: the wiki, or the raw source that the
        interrupted apply had stored. What was damage and what was work cannot be told apart."""
        self.fault_hit = False
        self.sources_lost = False

    def teardown(self) -> None:
        try:
            self.settle()
        finally:
            self.patches.undo()
            shutil.rmtree(self.directory, ignore_errors=True)

    # What BundleWalker does

    @rule(fault=FAULTS)
    def ingest(self, fault: Fault) -> None:
        source_path = self.directory / f"source-{self.next_number()}.txt"
        source_path.write_text(f"line {self.number}\n", encoding="utf-8")
        title = f"Claim {self.number}"
        proposed: list[str] = []

        def operation() -> None:
            # Every command begins with recovery.
            recover_transactions(self.workspace)
            source, change, context = source_change(self.workspace, source_path, title)
            path = f"{source.concept_id}.md"
            self.changes[path] = Change(
                f"# {title}\n".encode(),
                base=self.wiki(),
                raw_source=self.workspace.root / source.stored_relative_path,
            )
            proposed.append(path)
            prepare_transaction(
                self.workspace, change, context, source, NOW, kind=ReviewKind.INGESTION
            )

        may_be_refused = self.unsettled or self.sources_lost or self.review_id is not None
        outcome = self.perform(operation, fault)
        if outcome is Outcome.INTERRUPTED:
            return
        assert outcome is Outcome.DONE or may_be_refused or self.fault_hit
        self.settle()
        if outcome is Outcome.DONE:
            assert [self.under_review] == proposed

    @precondition(lambda self: self.review_id is not None)
    @rule(fault=FAULTS)
    def apply(self, fault: Fault) -> None:
        self.resolve(apply_pending_review, Fate.APPLIED, fault)

    @precondition(lambda self: self.review_id is not None)
    @rule(fault=FAULTS)
    def discard(self, fault: Fault) -> None:
        self.resolve(discard_pending_review, Fate.GONE, fault)

    def resolve(self, operation: Callable[..., None], fate: Fate, fault: Fault) -> None:
        assert self.under_review is not None
        change = self.changes[self.under_review]
        review_id = self.review_id
        is_stale = self.wiki() != change.base
        may_be_refused = self.unsettled or (
            fate is Fate.APPLIED and (is_stale or self.sources_lost)
        )
        was_settled = not self.unsettled
        outcome = self.perform(lambda: operation(self.workspace, review_id), fault)
        if outcome is not Outcome.REFUSED or self.fault_hit or not was_settled:
            change.fate = Fate.OPEN
        if outcome is Outcome.INTERRUPTED:
            return
        if outcome is Outcome.DONE:
            change.fate = fate
            assert not (fate is Fate.APPLIED and is_stale and was_settled)
        else:
            assert may_be_refused or self.fault_hit
        self.settle()

    @precondition(lambda self: self.unsettled)
    @rule(fault=FAULTS)
    def recover(self, fault: Fault) -> None:
        if self.perform(lambda: recover_transactions(self.workspace), fault) is not (
            Outcome.INTERRUPTED
        ):
            self.settle()

    # What others do

    @rule(name=st.sampled_from(["one", "two"]))
    def a_person_writes_a_document(self, name: str) -> None:
        text = f"---\ntype: Topic\ntitle: {name}\n---\n\nBy hand, {self.next_number()}.\n"
        self.write(f"topics/{name}.md", text.encode())

    @precondition(lambda self: self.applied())
    @rule(data=st.data())
    def a_person_edits_what_was_applied(self, data: st.DataObject) -> None:
        path = data.draw(st.sampled_from(self.applied()))
        current = self.wiki().get(path)
        if current is not None:
            self.write(path, current + f"\nBy hand, {self.next_number()}.\n".encode())

    @rule()
    def another_program_saves(self) -> None:
        self.write(".obsidian/workspace.json", b'{"saved": %d}' % self.next_number())

    @rule(data=st.data(), deleted=st.booleans())
    def a_raw_source_is_lost(self, data: st.DataObject, deleted: bool) -> None:
        stored = sorted(tree_bytes(self.workspace.raw_dir))
        if not stored:
            return
        path = self.workspace.raw_dir / data.draw(st.sampled_from(stored))
        if deleted:
            path.unlink()
        else:
            path.write_bytes(b"edited %d\n" % self.next_number())
        self.sources_lost = True
        if self.under_review is not None and path == self.changes[self.under_review].raw_source:
            self.changed_since = self.unsettled

    def write(self, path: str, content: bytes) -> None:
        # An editor or another program creates the folder again if it is missing just then.
        target = self.workspace.wiki_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        self.written[path] = content
        self.changed_since = self.unsettled

    # What has to hold

    def settle(self) -> None:
        """Recover as the next command does, and look at all there is."""
        before = self.wiki(of_others=True)
        repaired = False
        try:
            recover_transactions(self.workspace)
        except TransactionError as exc:
            note(f"recovery refuses: {exc}")
            assert self.changed_since, "recovery refuses what interruptions alone left behind"
            repair_transactions(self.workspace, occurred_at=NOW)
            recover_transactions(self.workspace)
            repaired = True
            assert not before or self.wiki(of_others=True) == before

        self.look_at_the_review()
        wiki = self.wiki(of_others=True)
        for path, change in self.changes.items():
            if change.fate is Fate.OPEN:
                change.fate = Fate.APPLIED if path in wiki else Fate.GONE
        if repaired:
            self.find_everything_in_the_quarantine(wiki)
        self.unsettled = self.changed_since = False
        self.the_wiki_holds_what_it_should()

    def look_at_the_review(self) -> None:
        review = get_pending_review(self.workspace)
        assert private_entries(self.workspace, "scratch") == []
        assert private_entries(self.workspace, "transactions") == (
            [review.review_id] if review else []
        )
        if review is None:
            assert all(change.fate is not Fate.PENDING for change in self.changes.values()), (
                "a review is gone that nobody resolved"
            )
            self.review_id = self.under_review = None
            return
        path = f"{review.changed_paths[0]}.md"
        change = self.changes[path]
        assert change.fate in {Fate.OPEN, Fate.PENDING}, "a review is back that was resolved"
        change.fate = Fate.PENDING
        self.review_id, self.under_review = review.review_id, path
        is_stale = self.wiki() != change.base
        assert (review.status is ReviewStatus.STALE) == is_stale

    def find_everything_in_the_quarantine(self, wiki: dict[str, bytes]) -> None:
        """A repair keeps the wiki that it finds. All that is missing there was set aside."""
        everything = tree_bytes(self.workspace.root).values()
        for path, content in self.written.items():
            assert content in everything, f"{path} is lost"
        for path in self.applied():
            claim = self.changes[path].claim
            assert any(claim in content for content in everything), f"{path} is lost"
            if path not in wiki:
                self.changes[path].fate = Fate.GONE
        self.written = {path: wiki[path] for path in self.written if path in wiki}

    @precondition(lambda self: not self.unsettled)
    @invariant()
    def the_wiki_holds_what_it_should(self) -> None:
        wiki = self.wiki(of_others=True)
        for path, content in self.written.items():
            assert wiki.get(path) == content, f"{path} is not what was written last"
        for path, change in self.changes.items():
            assert (path in wiki) == (change.fate is Fate.APPLIED), f"{path} is {change.fate}"

    # Helpers

    def perform(self, operation: Callable[[], object], fault: Fault) -> Outcome:
        kind, step = fault or (None, 0)
        try:
            interrupted = self.interruptions.run(
                operation,
                crash_at=step if kind == "crash" else None,
                fail_at=step if kind == "error" else None,
            )
            outcome = Outcome.INTERRUPTED if interrupted else Outcome.DONE
        except BundleWalkerError as exc:
            note(f"refused: {exc}")
            outcome = Outcome.REFUSED
        self.fault_hit = kind is not None and len(self.interruptions.trace) >= step
        self.unsettled = self.unsettled or outcome is Outcome.INTERRUPTED
        note(f"{outcome.value} after {len(self.interruptions.trace)} steps")
        return outcome

    def next_number(self) -> int:
        self.number += 1
        return self.number

    def applied(self) -> list[str]:
        return sorted(path for path, change in self.changes.items() if change.fate is Fate.APPLIED)

    def wiki(self, *, of_others: bool = False) -> dict[str, bytes]:
        """Return the files of the wiki, with those of other programs only if asked for."""
        return {
            path: content
            for path, content in tree_bytes(self.workspace.wiki_dir).items()
            if of_others or not path.startswith(".")
        }


TestReviewSequences = ReviewSequences.TestCase
TestReviewSequences.settings = settings(
    max_examples=_LONGER_SEARCH or 100,
    stateful_step_count=20,
    derandomize=not _LONGER_SEARCH,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
)
