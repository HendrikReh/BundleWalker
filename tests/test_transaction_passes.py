# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""How often one operation goes over a whole wiki tree.

Every pass costs time in proportion to the size of the wiki. The numbers below are a budget:
a change that adds a pass has to raise a number here and say what the pass is for.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from bundlewalker import changes
from bundlewalker.changes import ChangeValidationContext
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    ConceptType,
    DraftConcept,
    LintFinding,
    ReviewKind,
    ReviewStatus,
)
from bundlewalker.errors import TransactionError
from bundlewalker.okf.lint import lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import (
    PreparedTransaction,
    apply_pending_review,
    commit,
    disk,
    get_pending_review,
    prepare,
    prepare_transaction,
)
from bundlewalker.workspace import (
    RawSource,
    Workspace,
    initialize_workspace,
    load_raw_source,
)

NOW = datetime(2026, 7, 18, 12, 0, tzinfo=UTC)


class _Passes:
    """Count the calls that read, copy, check or flush every file of a tree."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.counts: Counter[str] = Counter()
        self._monkeypatch = monkeypatch
        self._count(OkfRepository, "scan", "scan")
        self._count(disk, "tree_digest", "digest")
        self._count(disk, "copy_tree_materialized", "copy")
        self._count(disk, "sync_tree", "sync")
        self._count(commit, "lint_bundle", "lint")
        self._count(changes, "lint_bundle", "lint")
        self._count(changes, "regenerate_indexes", "index")
        self._count(prepare, "tree_diff", "diff")

    def _count(self, owner: object, name: str, label: str) -> None:
        original: Callable[..., Any] = getattr(owner, name)

        def counted(*args: Any, **kwargs: Any) -> Any:
            self.counts[label] += 1
            return original(*args, **kwargs)

        self._monkeypatch.setattr(owner, name, counted)

    def during(self, operation: Callable[[], object]) -> dict[str, int]:
        self.counts.clear()
        operation()
        return dict(sorted(self.counts.items()))


@dataclass(frozen=True, slots=True)
class _Proposal:
    workspace: Workspace
    source: RawSource
    change_set: ChangeSet
    context: ChangeValidationContext

    def prepare(self) -> PreparedTransaction:
        return prepare_transaction(
            self.workspace,
            self.change_set,
            self.context,
            self.source,
            NOW,
            kind=ReviewKind.INGESTION,
        )


def _proposal(root: Path) -> _Proposal:
    """A workspace and a proposal with two drafts for it, nothing prepared yet."""
    workspace = initialize_workspace(root, occurred_at=NOW)
    source_path = root.parent / "source.txt"
    source_path.write_bytes(b"first line\nsecond line\n")
    source = load_raw_source(source_path, workspace)
    citation = Citation(number=1, concept_id=source.concept_id, start_line=1, end_line=1)
    change_set = ChangeSet(
        summary="Integrated source notes.",
        source_sha256=source.sha256,
        drafts=[
            DraftConcept(
                operation=ChangeOperation.CREATE,
                path=source.concept_id,
                type=ConceptType.SOURCE,
                title="Source notes",
                description="Knowledge about source notes.",
                tags=["test"],
                body="# Source notes\n\nA grounded claim [1].\n",
                citations=[citation],
            ),
            DraftConcept(
                operation=ChangeOperation.CREATE,
                path="topics/grounding",
                type=ConceptType.TOPIC,
                title="Grounding",
                description="What the source says about grounding.",
                tags=["test"],
                body="# Grounding\n\nA second grounded claim [1].\n",
                citations=[citation],
            ),
        ],
    )
    context = ChangeValidationContext(
        mode="ingest",
        repository=OkfRepository(workspace.wiki_dir),
        readable_concepts=frozenset(),
        source=source,
    )
    return _Proposal(workspace, source, change_set, context)


def _prepare(root: Path) -> PreparedTransaction:
    return _proposal(root).prepare()


def _new_concepts(workspace: Workspace) -> list[str]:
    return [
        concept_id
        for concept_id in OkfRepository(workspace.wiki_dir).scan()
        if concept_id.startswith(("sources/", "topics/"))
    ]


def test_preparing_a_review_goes_over_the_wiki_a_fixed_number_of_times(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proposal = _proposal(tmp_path / "knowledge")
    passes = _Passes(monkeypatch)

    counts = passes.during(proposal.prepare)

    assert len(proposal.change_set.drafts) == 2
    assert counts == {
        # The live wiki and the raw sources, into a private snapshot to build and lint against.
        "copy": 2,
        "diff": 1,
        # The snapshot, which is the base of the review, and the proposed tree.
        "digest": 2,
        "index": 1,
        "lint": 1,
        # One to validate the proposal and render every draft, one to write the indexes.
        "scan": 2,
    }


def test_showing_a_review_goes_over_the_wiki_a_fixed_number_of_times(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = _prepare(tmp_path / "knowledge")
    passes = _Passes(monkeypatch)
    reviews: list[object] = []

    counts = passes.during(lambda: reviews.append(get_pending_review(prepared.workspace)))

    assert counts == {
        # The proposed tree and the live wiki, each against its reviewed identity.
        "digest": 2,
        # The live concepts that the drafts replace or must not collide with.
        "scan": 1,
    }
    assert getattr(reviews[0], "status", None) is ReviewStatus.PENDING


def test_applying_a_review_checks_it_once_before_accepting_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = _prepare(tmp_path / "knowledge")
    passes = _Passes(monkeypatch)

    counts = passes.during(
        lambda: apply_pending_review(prepared.workspace, prepared.transaction_id)
    )

    assert counts == {
        # Proposed tree: staleness, before the swap, after the swap.
        # Reviewed base: staleness, right before the swap, after it, in quarantine.
        "digest": 7,
        # The proposed tree with the raw sources as they are now, before it is accepted.
        "lint": 1,
        "scan": 1,
        "sync": 7,
    }
    assert "topics/grounding" in _new_concepts(prepared.workspace)


def test_an_edit_made_after_the_review_was_found_pending_is_still_caught(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = _prepare(tmp_path / "knowledge")
    edited = prepared.workspace.wiki_dir / "topics" / "edited-meanwhile.md"

    def edit_then_lint(
        wiki_root: Path,
        workspace: Workspace | None = None,
        *,
        staged_raw: Mapping[str, Path],
    ) -> list[LintFinding]:
        # Everything that the status of the review is worked out from has been read by now,
        # so only the comparison right before the swap can notice this edit.
        edited.write_text(
            "---\n"
            "type: Topic\n"
            "title: Edited meanwhile\n"
            "description: Written by an editor while the review was being applied.\n"
            "tags: []\n"
            "---\n\n"
            "# Edited meanwhile\n",
            encoding="utf-8",
        )
        return lint_bundle(wiki_root, workspace, staged_raw=staged_raw)

    monkeypatch.setattr(commit, "lint_bundle", edit_then_lint)

    with pytest.raises(TransactionError, match="live wiki changed during swap"):
        apply_pending_review(prepared.workspace, prepared.transaction_id)

    assert edited.is_file()
    assert _new_concepts(prepared.workspace) == ["topics/edited-meanwhile"]
    assert get_pending_review(prepared.workspace) is None


def test_restricted_review_shares_one_scan_for_drafts_and_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bundlewalker.domain import CitedAnswer
    from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis

    initial = _prepare(tmp_path / "knowledge")
    ws = initial.workspace
    apply_pending_review(ws, initial.transaction_id)
    key = "topics/grounding"
    prepared = prepare_synthesis(
        ws,
        AnsweredQuestion(
            CitedAnswer(
                title="Summary",
                body="A claim [1].",
                citations=[Citation(number=1, concept_id=key)],
            ),
            frozenset({key}),
            current_only=True,
        ),
        occurred_at=NOW,
    )
    passes = _Passes(monkeypatch)
    review = get_pending_review(ws, clock=lambda: NOW)
    assert review and review.status is ReviewStatus.PENDING
    assert passes.counts["scan"] == 1
    counts = passes.during(
        lambda: apply_pending_review(ws, prepared.transaction_id, clock=lambda: NOW)
    )
    # A fresh check after lint closes the interval before the irreversible decision.
    assert counts["scan"] == 2
