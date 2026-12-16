# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Every state that an interrupted commit can be found in, and what recovery does about it.

The table lists the states that recovery settles. It is complete: the first test goes through
every combination there is, and whatever the table does not name has to be refused. The other
tests hold for every row at once what must never happen to somebody's wiki.
"""

from __future__ import annotations

import re
from itertools import product
from typing import get_args

import pytest

from bundlewalker.transactions.plan import (
    Phase,
    RawDestination,
    Refusal,
    Step,
    Tree,
    Trees,
    plan_legacy_recovery,
    plan_recovery,
    plan_swap,
)

PHASES: tuple[Phase, ...] = get_args(Phase)
ALL_TREES = [Trees(*trees) for trees in product(Tree, repeat=3)]

# "-" is a missing tree, "*" any state, and "|" separates alternatives.
REVIEWS = """
    phase          live       backup   prospective  raw          step
    accepted       base       -        new          free|stored  resume
    accepted       base       -        new          taken        reopen
    accepted       new        -        new          *            store-raw-source
    accepted       other      -        new          free         clean-up
    raw-persisted  base       -        new          *            resume
    swapping       base       -        new          *            resume
    swapping       -          base     *            *            put-base-back
    swapping       -          -        new          *            move-new-in
    swapping       base|new   base     *            *            clean-up
    swapping       new        -        -            *            clean-up
    new-live       -          base     *            *            put-base-back
    new-live       -          -        new          *            move-new-in
    new-live       base|new   base     *            *            clean-up
    new-live       base|new   -        *            *            clean-up
    new-live       other      -        *            *            clean-up
"""

# The first journal format. "lost" stands for a manifest that cannot be read.
LEGACY = """
    phase                                  live      backup  prospective  step
    lost|prepared|raw-persisted|swapping   -         base    *            put-base-back
    new-live                               -         base    *            put-base-back
    swapping|new-live                      -         -       new          move-new-in
    lost|prepared|raw-persisted|swapping   base|new  base|-  *            clean-up
    new-live                               base|new  base|-  *            clean-up
    new-live                               other     -       *            clean-up
"""


def _rows(table: str) -> list[dict[str, str]]:
    header, *rows = (line.split() for line in table.strip().splitlines())
    return [dict(zip(header, row, strict=True)) for row in rows]


def _names(cell: str, value: str) -> bool:
    return cell == "*" or value in cell.split("|")


def _expected(table: str, **state: str) -> str:
    """Return the step that the table gives for a state, or ``refused`` if it has no row."""
    steps = [
        row["step"]
        for row in _rows(table)
        if all(_names(row[column], value) for column, value in state.items())
    ]
    assert len(steps) <= 1, f"{state} matches {len(steps)} rows"
    return steps[0] if steps else "refused"


def _cell(tree: Tree) -> str:
    return "-" if tree is Tree.MISSING else tree.value


def _outcome(plan: Step | Refusal) -> str:
    return plan.value if isinstance(plan, Step) else "refused"


def test_the_table_covers_every_state_of_an_accepted_review() -> None:
    for phase, trees, raw in product(PHASES, ALL_TREES, RawDestination):
        expected = _expected(
            REVIEWS,
            phase=phase,
            live=_cell(trees.live),
            backup=_cell(trees.backup),
            prospective=_cell(trees.prospective),
            raw=raw.value,
        )
        assert _outcome(plan_recovery(phase, trees, raw)) == expected, (phase, trees, raw)


def test_the_table_covers_every_state_of_the_first_journal_format() -> None:
    for phase, trees in product((None, *PHASES), ALL_TREES):
        if phase == "accepted":
            continue  # The first format had no such phase.
        expected = _expected(
            LEGACY,
            phase=phase or "lost",
            live=_cell(trees.live),
            backup=_cell(trees.backup),
            prospective=_cell(trees.prospective),
        )
        assert _outcome(plan_legacy_recovery(phase, trees)) == expected, (phase, trees)


def _every_plan() -> list[tuple[object, Trees, Step]]:
    plans: list[tuple[object, Trees, Step | Refusal]] = [
        *(
            ((phase, raw), trees, plan_recovery(phase, trees, raw))
            for phase, trees, raw in product(PHASES, ALL_TREES, RawDestination)
        ),
        *(
            (("legacy", phase), trees, plan_legacy_recovery(phase, trees))
            for phase, trees in product((None, *PHASES), ALL_TREES)
        ),
    ]
    return [(state, trees, plan) for state, trees, plan in plans if isinstance(plan, Step)]


def test_no_step_replaces_a_wiki_that_is_neither_the_reviewed_nor_the_new_one() -> None:
    for state, trees, step in _every_plan():
        if trees.live is Tree.OTHER:
            assert step is Step.CLEAN_UP, (state, trees)


def test_no_step_deletes_a_moved_out_wiki_that_is_not_the_reviewed_one() -> None:
    # Every step but two removes the entry, with all that is in it. Those two come before
    # the swap, when there is no moved out wiki.
    for state, trees, _step in _every_plan():
        assert trees.backup in {Tree.MISSING, Tree.BASE}, (state, trees)


def test_every_step_ends_with_a_whole_wiki_in_place() -> None:
    for state, trees, step in _every_plan():
        match step:
            case Step.PUT_BASE_BACK:
                ready = trees.live is Tree.MISSING and trees.backup is Tree.BASE
            case Step.MOVE_NEW_IN:
                ready = trees.live is Tree.MISSING and trees.prospective is Tree.NEW
            case Step.RESUME | Step.REOPEN:
                ready = trees == Trees(Tree.BASE, Tree.MISSING, Tree.NEW)
            case Step.STORE_RAW_SOURCE:
                ready = trees.live is Tree.NEW
            case Step.CLEAN_UP:
                ready = trees.live is not Tree.MISSING
        assert ready, (state, trees, step)


@pytest.mark.parametrize(
    ("phase", "trees"),
    [
        ("accepted", Trees(Tree.BASE, Tree.MISSING, Tree.NEW)),
        ("raw-persisted", Trees(Tree.BASE, Tree.MISSING, Tree.NEW)),
        ("swapping", Trees(Tree.BASE, Tree.MISSING, Tree.NEW)),
        ("swapping", Trees(Tree.MISSING, Tree.BASE, Tree.NEW)),
        ("swapping", Trees(Tree.NEW, Tree.BASE, Tree.MISSING)),
        ("new-live", Trees(Tree.NEW, Tree.BASE, Tree.MISSING)),
    ],
)
def test_nothing_that_a_commit_itself_leaves_behind_is_refused(phase: Phase, trees: Trees) -> None:
    for raw in RawDestination:
        assert isinstance(plan_recovery(phase, trees, raw), Step)


def test_a_failed_commit_and_a_later_recovery_settle_a_swap_the_same_way() -> None:
    phases: tuple[Phase, ...] = ("swapping", "new-live")
    for phase, trees, raw in product(phases, ALL_TREES, RawDestination):
        assert plan_swap(phase, trees) == plan_recovery(phase, trees, raw)


@pytest.mark.parametrize(
    ("phase", "trees", "reason"),
    [
        (
            "swapping",
            Trees(Tree.OTHER, Tree.MISSING, Tree.NEW),
            "before it replaced the wiki, and the wiki has changed since",
        ),
        (
            "new-live",
            Trees(Tree.OTHER, Tree.BASE, Tree.MISSING),
            "after it had replaced the wiki, and the wiki has changed since",
        ),
        ("accepted", Trees(Tree.BASE, Tree.MISSING, Tree.MISSING), "staged wiki .* is missing"),
        ("accepted", Trees(Tree.BASE, Tree.MISSING, Tree.OTHER), "no longer matches"),
        ("accepted", Trees(Tree.BASE, Tree.BASE, Tree.NEW), "unexpectedly contains a backup"),
        ("raw-persisted", Trees(Tree.MISSING, Tree.MISSING, Tree.NEW), "directory is missing"),
        ("swapping", Trees(Tree.NEW, Tree.MISSING, Tree.NEW), "has the review applied already"),
        ("swapping", Trees(Tree.MISSING, Tree.OTHER, Tree.NEW), "does not match reviewed base"),
        ("new-live", Trees(Tree.MISSING, Tree.MISSING, Tree.OTHER), "no tree .* can replace it"),
    ],
)
def test_a_refusal_says_what_does_not_fit(phase: Phase, trees: Trees, reason: str) -> None:
    plan = plan_recovery(phase, trees, RawDestination.STORED)

    assert isinstance(plan, Refusal)
    assert re.search(reason, plan.reason), plan.reason
