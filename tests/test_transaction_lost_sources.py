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

from bundlewalker.changes import ChangeValidationContext
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    ConceptType,
    DraftConcept,
    ReviewKind,
    ReviewStatus,
)
from bundlewalker.errors import ReviewLintError, TransactionError
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import (
    PreparedTransaction,
    apply_pending_review,
    discard_pending_review,
    get_pending_review,
    journal,
    prepare_transaction,
    recover_transactions,
    repair_transactions,
    storage,
)
from bundlewalker.workspace import Workspace, initialize_workspace, load_raw_source

NOW = datetime(2026, 7, 20, 9, 0, tzinfo=UTC)


class _SimulatedCrash(BaseException):
    """Stands in for a process death; deliberately not an Exception."""


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _prepare(workspace: Workspace, name: str) -> PreparedTransaction:
    source_path = workspace.root.parent / f"{name}.txt"
    source_path.write_bytes(f"{name} first line\n{name} second line\n".encode())
    source = load_raw_source(source_path, workspace)
    draft = DraftConcept(
        operation=ChangeOperation.CREATE,
        path=source.concept_id,
        type=ConceptType.SOURCE,
        title=f"Source {name}",
        description=f"Knowledge about {name}.",
        body=f"# Source {name}\n\nA grounded claim [1].\n",
        citations=[Citation(number=1, concept_id=source.concept_id, start_line=1, end_line=2)],
    )
    return prepare_transaction(
        workspace,
        ChangeSet(
            summary=f"Integrated {name}.",
            source_sha256=source.sha256,
            drafts=[draft],
        ),
        ChangeValidationContext(
            mode="ingest",
            repository=OkfRepository(workspace.wiki_dir),
            readable_concepts=frozenset(),
            source=source,
        ),
        source,
        NOW,
        kind=ReviewKind.INGESTION,
    )


def _pending_after_an_earlier_review(root: Path) -> tuple[PreparedTransaction, Path]:
    """One applied ingestion and one pending; also return the raw source of the applied one."""
    workspace = initialize_workspace(root, occurred_at=NOW)
    apply_pending_review(workspace, _prepare(workspace, "earlier").transaction_id)
    (earlier_raw,) = workspace.raw_dir.iterdir()
    return _prepare(workspace, "later"), earlier_raw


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
    live = _tree_bytes(workspace.wiki_dir)
    raw = _tree_bytes(workspace.raw_dir)

    with pytest.raises(ReviewLintError, match="SOURCE001"):
        apply_pending_review(workspace, prepared.transaction_id)

    assert _tree_bytes(workspace.wiki_dir) == live
    assert _tree_bytes(workspace.raw_dir) == raw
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
            raise _SimulatedCrash

    monkeypatch.setattr(journal, "write_manifest", write_then_crash)


def _crash_before_the_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(*_arguments: object) -> None:
        raise _SimulatedCrash

    monkeypatch.setattr(storage, "cleanup_transaction", crash)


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
    proposal = _tree_bytes(prepared.prospective_wiki)
    with monkeypatch.context() as crash:
        if interrupted_at == "cleanup":
            _crash_before_the_cleanup(crash)
        else:
            _crash_after_writing(interrupted_at, crash)
        with pytest.raises(_SimulatedCrash):
            apply_pending_review(workspace, prepared.transaction_id)
    lose(earlier_raw)

    recover_transactions(workspace)

    assert get_pending_review(workspace) is None
    assert not prepared.transaction_dir.exists()
    assert _tree_bytes(workspace.wiki_dir) == proposal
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
    prepared = _prepare(workspace, "notes")
    with monkeypatch.context() as crash:
        _crash_after_writing(phase, crash)
        with pytest.raises(_SimulatedCrash):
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
    live = _tree_bytes(workspace.wiki_dir)
    proposal = _tree_bytes(prepared.prospective_wiki)
    lose(own_raw)
    raw = _tree_bytes(workspace.raw_dir)

    with pytest.raises(TransactionError, match=r"raw (destination|payload)"):
        recover_transactions(workspace)
    assert _tree_bytes(workspace.wiki_dir) == live
    assert _tree_bytes(workspace.raw_dir) == raw

    (entry,) = repair_transactions(workspace, occurred_at=NOW).quarantined
    assert _tree_bytes(workspace.wiki_dir) == live
    assert _tree_bytes(workspace.raw_dir) == raw
    assert _tree_bytes(entry.quarantine_path / "prospective-wiki") == proposal

    # Nothing is in the way of the same source any more, once its edited copy is gone.
    own_raw.unlink(missing_ok=True)
    apply_pending_review(workspace, _prepare(workspace, "notes").transaction_id)
    assert _tree_bytes(workspace.wiki_dir) == proposal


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
    live = _tree_bytes(workspace.wiki_dir)
    lose(own_raw)

    recover_transactions(workspace)

    assert _tree_bytes(workspace.wiki_dir) == live
    assert not prepared.transaction_dir.exists()
    assert "SOURCE001" in {finding.code for finding in lint_bundle(workspace.wiki_dir, workspace)}
