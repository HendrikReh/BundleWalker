# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What to do about a commit that was interrupted: the decision, without carrying it out.

A commit records its phase before each step and moves whole directory trees. All there is to
know about an interruption is therefore the phase that was recorded last, which tree stands
at which of three places, and whether the raw source is stored. The functions here take just
that, read nothing and change nothing, so every case there can be is listed and tested.

This is what a commit leaves behind, step by step:

    phase          live     backup   prospective
    accepted       base     -        new            the raw source may be stored already
    raw-persisted  base     -        new
    swapping       base     -        new            nothing has moved yet
    swapping       -        base     new            between the two renames
    swapping       new      base     -
    new-live       new      base     -              the entry is about to be removed

Anything else is somebody's work, or damage, and the two cannot be told apart. Recovery never
deletes a wiki that is neither the reviewed one nor the new one, and never puts another in
its place. Where it cannot go on without that it refuses, and ``repair_transactions`` is the
way out.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Literal

Phase = Literal["prepared", "accepted", "raw-persisted", "swapping", "new-live"]


class Tree(Enum):
    """What stands at a place for a wiki tree, measured against the two that a review knows."""

    MISSING = "missing"
    BASE = "base"
    """The wiki as it was when the review was prepared."""
    NEW = "new"
    """That wiki with the review applied."""
    OTHER = "other"
    """Neither of them: edited since, damaged, or unreadable."""


@dataclass(frozen=True, slots=True)
class Trees:
    """Which tree stands at each of the three places that a commit moves trees between."""

    live: Tree
    """The wiki directory of the workspace."""
    backup: Tree
    """Where the commit moves the old wiki to."""
    prospective: Tree
    """Where the new wiki is staged."""


class RawDestination(Enum):
    """What stands at the path that the raw source of a review is stored at."""

    FREE = "free"
    """Nothing yet, or the review has no raw source."""
    STORED = "stored"
    """The raw source of the review, byte for byte."""
    TAKEN = "taken"
    """Something else, or the path cannot be used."""


class Step(Enum):
    """What settles an interrupted commit. Each step ends with a whole wiki in place."""

    RESUME = "resume"
    """Nothing has moved yet: carry the commit out from the recorded phase."""
    REOPEN = "reopen"
    """The raw source cannot be stored: make the review pending again, where it is stale."""
    STORE_RAW_SOURCE = "store-raw-source"
    """The new wiki is in place, and only the raw source may be missing."""
    PUT_BASE_BACK = "put-base-back"
    """The old wiki was moved out and the new one did not follow: undo it."""
    MOVE_NEW_IN = "move-new-in"
    """The new wiki is the only one that is left: put it in place."""
    CLEAN_UP = "clean-up"
    """The wiki in place is the one to keep, and only the journal entry is left over."""


@dataclass(frozen=True, slots=True)
class Refusal:
    """The state on disk is one that no step of BundleWalker leaves behind."""

    reason: str


def plan_recovery(phase: Phase, trees: Trees, raw: RawDestination) -> Step | Refusal:
    """Decide how to settle the interrupted commit of an accepted review."""
    match phase, trees.live, trees.backup, trees.prospective:
        case "accepted", Tree.BASE, Tree.MISSING, Tree.NEW:
            return Step.REOPEN if raw is RawDestination.TAKEN else Step.RESUME
        case "accepted", Tree.NEW, Tree.MISSING, Tree.NEW:
            return Step.STORE_RAW_SOURCE
        case "accepted", Tree.OTHER, Tree.MISSING, Tree.NEW if raw is RawDestination.FREE:
            # Nothing was written for the review, and it does not fit the wiki any more.
            return Step.CLEAN_UP
        case "raw-persisted", Tree.BASE, Tree.MISSING, Tree.NEW:
            return Step.RESUME
        case "swapping" | "new-live", _, _, _:
            return plan_swap(phase, trees)
        case _:
            return Refusal(_why_not_before_the_swap(trees))


def plan_swap(phase: Phase, trees: Trees) -> Step | Refusal:
    """Decide how to settle a swap that may have moved the old wiki, the new one, or both."""
    match phase, trees.live, trees.backup, trees.prospective:
        case "new-live", _, _, Tree.BASE | Tree.OTHER:
            # An interrupted rollback can put a second editor's work back in staging.
            return Refusal("the displaced wiki changed during rollback")
        case "swapping", Tree.BASE, Tree.MISSING, Tree.NEW:
            return Step.RESUME
        case "swapping", Tree.NEW, Tree.MISSING, Tree.MISSING:
            return Step.CLEAN_UP
        case "swapping", Tree.BASE | Tree.NEW | Tree.OTHER, Tree.MISSING, _:
            return Refusal(_why_not_before_the_swap(trees))
        case _:
            return plan_legacy_recovery(phase, trees)


def plan_legacy_recovery(phase: Phase | None, trees: Trees) -> Step | Refusal:
    """Decide how to settle an entry in the first journal format, which knew no reviews.

    Nobody had accepted anything that outlives the process, so no commit is resumed: one that
    had not moved the wiki is dropped. The phase is ``None`` if the manifest is lost. Once the
    trees have begun to move, the two formats are alike.
    """
    match phase, trees.live, trees.backup, trees.prospective:
        case _, Tree.MISSING, Tree.BASE, _:
            return Step.PUT_BASE_BACK
        case "swapping" | "new-live", Tree.MISSING, Tree.MISSING, Tree.NEW:
            return Step.MOVE_NEW_IN
        case _, Tree.BASE | Tree.NEW, Tree.BASE | Tree.MISSING, _:
            return Step.CLEAN_UP
        case "new-live", Tree.OTHER, Tree.MISSING, _:
            # The old wiki leaves the entry only on its way back to the live path, when it
            # was edited during the swap. The review is not applied then.
            return Step.CLEAN_UP
        case _:
            return Refusal(_why_not_after_the_swap(trees))


def _why_not_before_the_swap(trees: Trees) -> str:
    if trees.prospective is Tree.MISSING:
        return "the staged wiki of an accepted review is missing"
    if trees.prospective is not Tree.NEW:
        return "the staged wiki of an accepted review no longer matches the reviewed tree"
    if trees.backup is not Tree.MISSING:
        return "an accepted review unexpectedly contains a backup wiki"
    if trees.live is Tree.MISSING:
        return "the wiki directory is missing, and the interrupted apply had not moved it"
    if trees.live is Tree.OTHER:
        return (
            "an apply was interrupted before it replaced the wiki, and the wiki has changed since"
        )
    return "the wiki has the review applied already, but its transaction does not say so"


def _why_not_after_the_swap(trees: Trees) -> str:
    if trees.backup in {Tree.NEW, Tree.OTHER}:
        return "transaction backup wiki identity does not match reviewed base"
    if trees.live is Tree.MISSING:
        return "the wiki directory is missing, and no tree of the transaction can replace it"
    when = "before it" if trees.backup is Tree.MISSING else "after it had"
    return f"an apply was interrupted {when} replaced the wiki, and the wiki has changed since"
