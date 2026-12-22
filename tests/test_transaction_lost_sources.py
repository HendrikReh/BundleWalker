# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""A raw source that was deleted or edited by hand must not lock the workspace.

Lint checks every Source document against its raw source. The raw sources of earlier reviews
are no part of the review that is being applied, so their loss may keep that review from
being applied, but only as long as nothing has been changed for it.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from bundlewalker.domain import (
    ReviewStatus,
)
from bundlewalker.errors import ReviewLintError, TransactionError
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.transactions import (
    PreparedTransaction,
    apply_pending_review,
    discard_pending_review,
    get_pending_review,
    journal,
    recover_transactions,
    repair_transactions,
)
from bundlewalker.workspace import initialize_workspace
from tests.interruptions import SimulatedCrash, crash_before_the_cleanup
from tests.reviews import prepare_ingestion
from tests.trees import tree_bytes

NOW = datetime(2026, 7, 20, 9, 0, tzinfo=UTC)


def _pending_after_an_earlier_review(root: Path) -> tuple[PreparedTransaction, Path]:
    """One applied ingestion and one pending; also return the raw source of the applied one."""
    workspace = initialize_workspace(root, occurred_at=NOW)
    apply_pending_review(workspace, prepare_ingestion(workspace, "earlier").transaction_id)
    (earlier_raw,) = workspace.raw_dir.iterdir()
    return prepare_ingestion(workspace, "later"), earlier_raw


def _edit(raw_source: Path) -> None:
    raw_source.write_bytes(b"somebody edited this file\nearlier second line\n")


_LOSSES: dict[str, Callable[[Path], None]] = {"deleted": Path.unlink, "edited": _edit}


@pytest.mark.parametrize("lose", _LOSSES.values(), ids=_LOSSES.keys())
def test_a_review_that_cannot_pass_lint_stays_pending_and_changes_nothing(
    tmp_path: Path,
    lose: Callable[[Path], None],
) -> None:
    prepared, earlier_raw = _pending_after_an_earlier_review(tmp_path / "knowledge")
    workspace = prepared.workspace
    content = earlier_raw.read_bytes()
    lose(earlier_raw)
    live = tree_bytes(workspace.wiki_dir)
    raw = tree_bytes(workspace.raw_dir)

    with pytest.raises(ReviewLintError, match="SOURCE001"):
        apply_pending_review(workspace, prepared.transaction_id)

    assert tree_bytes(workspace.wiki_dir) == live
    assert tree_bytes(workspace.raw_dir) == raw
    recover_transactions(workspace)
    review = get_pending_review(workspace)
    assert review is not None
    assert review.status is ReviewStatus.PENDING

    earlier_raw.write_bytes(content)
    apply_pending_review(workspace, prepared.transaction_id)
    assert not has_errors(lint_bundle(workspace.wiki_dir, workspace))


@pytest.mark.parametrize("lose", _LOSSES.values(), ids=_LOSSES.keys())
def test_a_review_that_cannot_pass_lint_can_be_discarded(
    tmp_path: Path,
    lose: Callable[[Path], None],
) -> None:
    prepared, earlier_raw = _pending_after_an_earlier_review(tmp_path / "knowledge")
    lose(earlier_raw)
    with pytest.raises(ReviewLintError):
        apply_pending_review(prepared.workspace, prepared.transaction_id)

    discard_pending_review(prepared.workspace, prepared.transaction_id)

    assert get_pending_review(prepared.workspace) is None


def _crash_after_writing(phase: str, monkeypatch: pytest.MonkeyPatch) -> None:
    write_manifest = journal.write_manifest

    def write_then_crash(transaction_dir: Path, manifest: Any) -> None:
        write_manifest(transaction_dir, manifest)
        if manifest.phase == phase:
            raise SimulatedCrash

    monkeypatch.setattr(journal, "write_manifest", write_then_crash)


@pytest.mark.parametrize("lose", _LOSSES.values(), ids=_LOSSES.keys())
@pytest.mark.parametrize(
    "interrupted_at",
    ["accepted", "raw-persisted", "swapping", "new-live", "cleanup"],
)
def test_an_accepted_review_is_completed_although_a_raw_source_was_lost_since(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupted_at: str,
    lose: Callable[[Path], None],
) -> None:
    prepared, earlier_raw = _pending_after_an_earlier_review(tmp_path / "knowledge")
    workspace = prepared.workspace
    proposal = tree_bytes(prepared.prospective_wiki)
    with monkeypatch.context() as crash:
        if interrupted_at == "cleanup":
            crash_before_the_cleanup(crash)
        else:
            _crash_after_writing(interrupted_at, crash)
        with pytest.raises(SimulatedCrash):
            apply_pending_review(workspace, prepared.transaction_id)
    lose(earlier_raw)

    recover_transactions(workspace)

    assert get_pending_review(workspace) is None
    assert not prepared.transaction_dir.exists()
    assert tree_bytes(workspace.wiki_dir) == proposal
    # What was lost is for lint to report, as it is at any other time.
    errors = [
        finding for finding in lint_bundle(workspace.wiki_dir, workspace) if has_errors([finding])
    ]
    assert errors
    assert {finding.path for finding in errors} == {f"sources/{earlier_raw.stem}.md"}


def _interrupted_after_storing_its_raw_source(
    root: Path,
    phase: str,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[PreparedTransaction, Path]:
    """An apply that ended after a phase was recorded; also return the raw source it stored."""
    workspace = initialize_workspace(root, occurred_at=NOW)
    prepared = prepare_ingestion(workspace, "notes")
    with monkeypatch.context() as crash:
        _crash_after_writing(phase, crash)
        with pytest.raises(SimulatedCrash):
            apply_pending_review(workspace, prepared.transaction_id)
    (own_raw,) = workspace.raw_dir.iterdir()
    return prepared, own_raw


@pytest.mark.parametrize("lose", _LOSSES.values(), ids=_LOSSES.keys())
@pytest.mark.parametrize("interrupted_at", ["raw-persisted", "swapping"])
def test_recovery_refuses_an_apply_that_lost_its_own_raw_source_before_the_swap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupted_at: str,
    lose: Callable[[Path], None],
) -> None:
    """Damage and somebody's work look the same there. A repair leaves both where they are."""
    prepared, own_raw = _interrupted_after_storing_its_raw_source(
        tmp_path / "knowledge", interrupted_at, monkeypatch
    )
    workspace = prepared.workspace
    live = tree_bytes(workspace.wiki_dir)
    proposal = tree_bytes(prepared.prospective_wiki)
    lose(own_raw)
    raw = tree_bytes(workspace.raw_dir)

    with pytest.raises(TransactionError, match=r"raw (destination|payload)"):
        recover_transactions(workspace)
    assert tree_bytes(workspace.wiki_dir) == live
    assert tree_bytes(workspace.raw_dir) == raw

    (entry,) = repair_transactions(workspace, occurred_at=NOW).quarantined
    assert tree_bytes(workspace.wiki_dir) == live
    assert tree_bytes(workspace.raw_dir) == raw
    assert tree_bytes(entry.quarantine_path / "prospective-wiki") == proposal

    # Nothing is in the way of the same source any more, once its edited copy is gone.
    own_raw.unlink(missing_ok=True)
    apply_pending_review(workspace, prepare_ingestion(workspace, "notes").transaction_id)
    assert tree_bytes(workspace.wiki_dir) == proposal


@pytest.mark.parametrize("lose", _LOSSES.values(), ids=_LOSSES.keys())
def test_an_apply_that_lost_its_own_raw_source_after_the_swap_is_completed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    lose: Callable[[Path], None],
) -> None:
    prepared, own_raw = _interrupted_after_storing_its_raw_source(
        tmp_path / "knowledge", "new-live", monkeypatch
    )
    workspace = prepared.workspace
    live = tree_bytes(workspace.wiki_dir)
    lose(own_raw)

    recover_transactions(workspace)

    assert tree_bytes(workspace.wiki_dir) == live
    assert not prepared.transaction_dir.exists()
    assert "SOURCE001" in {finding.code for finding in lint_bundle(workspace.wiki_dir, workspace)}
