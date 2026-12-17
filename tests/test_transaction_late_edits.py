# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Recovery must not delete what somebody wrote into the wiki after an interrupted apply.

An apply that is interrupted after it has replaced the wiki leaves the new wiki in place, and
nothing tells the user that the apply is not finished. They go on working. The next command,
even one that only reads, then recovers the transaction.
"""

from __future__ import annotations

import os
import shutil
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
)
from bundlewalker.errors import TransactionError
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import (
    PreparedTransaction,
    apply_pending_review,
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
        ChangeSet(summary=f"Integrated {name}.", source_sha256=source.sha256, drafts=[draft]),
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


def _crash_right_after_the_swap(monkeypatch: pytest.MonkeyPatch) -> None:
    write_manifest = journal.write_manifest

    def crash_before_recording_it(transaction_dir: Path, manifest: Any) -> None:
        if manifest.phase == "new-live":
            raise _SimulatedCrash
        write_manifest(transaction_dir, manifest)

    monkeypatch.setattr(journal, "write_manifest", crash_before_recording_it)


def _crash_after_recording(phase: str, monkeypatch: pytest.MonkeyPatch) -> None:
    write_manifest = journal.write_manifest

    def record_then_crash(transaction_dir: Path, manifest: Any) -> None:
        write_manifest(transaction_dir, manifest)
        if manifest.phase == phase:
            raise _SimulatedCrash

    monkeypatch.setattr(journal, "write_manifest", record_then_crash)


def _crash_after_recording_the_swap(monkeypatch: pytest.MonkeyPatch) -> None:
    _crash_after_recording("new-live", monkeypatch)


def _crash_before_the_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(*_arguments: object) -> None:
        raise _SimulatedCrash

    monkeypatch.setattr(storage, "cleanup_transaction", crash)


def _edit_the_new_page(workspace: Workspace) -> None:
    (page,) = (workspace.wiki_dir / "sources").glob("*-notes.md")
    page.write_text(page.read_text(encoding="utf-8") + "\nMy own remark.\n", encoding="utf-8")


def _add_a_page(workspace: Workspace) -> None:
    (workspace.wiki_dir / "topics" / "my-own.md").write_text(
        "---\ntype: Topic\ntitle: My own\n---\n\n# My own\n\nMy own remark.\n",
        encoding="utf-8",
    )


def _remove_the_new_page(workspace: Workspace) -> None:
    (page,) = (workspace.wiki_dir / "sources").glob("*-notes.md")
    page.unlink()


@pytest.mark.parametrize(
    "edit",
    [_edit_the_new_page, _add_a_page, _remove_the_new_page],
    ids=lambda edit: edit.__name__.removeprefix("_"),
)
@pytest.mark.parametrize(
    "interrupt",
    [_crash_right_after_the_swap, _crash_after_recording_the_swap, _crash_before_the_cleanup],
    ids=lambda interrupt: interrupt.__name__.removeprefix("_crash_"),
)
def test_an_edit_made_after_an_interrupted_apply_is_kept(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupt: Callable[[pytest.MonkeyPatch], None],
    edit: Callable[[Workspace], None],
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    old_wiki = _tree_bytes(workspace.wiki_dir)
    prepared = _prepare(workspace, "notes")
    with monkeypatch.context() as crash:
        interrupt(crash)
        with pytest.raises(_SimulatedCrash):
            apply_pending_review(workspace, prepared.transaction_id)
    edit(workspace)
    edited_wiki = _tree_bytes(workspace.wiki_dir)

    # Whether the difference is an edit or damage cannot be told, so nothing is decided.
    for _attempt in range(2):
        with pytest.raises(TransactionError, match="the wiki has changed since"):
            recover_transactions(workspace)
        assert _tree_bytes(workspace.wiki_dir) == edited_wiki

    repair = repair_transactions(workspace, occurred_at=NOW)

    assert [item.name for item in repair.quarantined] == [prepared.transaction_id]
    assert repair.restored_wiki_from is None
    assert _tree_bytes(workspace.wiki_dir) == edited_wiki
    # The wiki from before the apply is kept as well.
    (old,) = [
        path
        for path in repair.quarantined[0].quarantine_path.iterdir()
        if path.name.startswith("backup-wiki")
        or path.name.startswith(storage.RETIRED_BACKUP_PREFIX)
    ]
    assert _tree_bytes(old) == old_wiki
    assert get_pending_review(workspace) is None


@pytest.mark.parametrize("recorded", ["raw-persisted", "swapping"])
def test_an_edit_made_after_an_apply_that_had_not_replaced_the_wiki_is_kept(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    recorded: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    prepared = _prepare(workspace, "notes")
    new_wiki = _tree_bytes(prepared.prospective_wiki)
    with monkeypatch.context() as crash:
        _crash_after_recording(recorded, crash)
        with pytest.raises(_SimulatedCrash):
            apply_pending_review(workspace, prepared.transaction_id)
    _add_a_page(workspace)
    edited_wiki = _tree_bytes(workspace.wiki_dir)

    with pytest.raises(
        TransactionError,
        match="before it replaced the wiki, and the wiki has changed since",
    ):
        recover_transactions(workspace)
    repair = repair_transactions(workspace, occurred_at=NOW)

    assert _tree_bytes(workspace.wiki_dir) == edited_wiki
    (entry,) = repair.quarantined
    assert _tree_bytes(entry.quarantine_path / "prospective-wiki") == new_wiki
    assert get_pending_review(workspace) is None


def test_an_interrupted_rollback_of_a_concurrent_edit_is_completed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The edited old wiki is back in place, and the journal entry holds no wiki any more."""
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    prepared = _prepare(workspace, "notes")
    rename = os.rename

    def edit_the_wiki_that_was_moved_out(
        source: Any,
        target: Any,
        *arguments: Any,
        **options: Any,
    ) -> None:
        rename(source, target, *arguments, **options)
        if os.fspath(target) == "backup-wiki":
            (prepared.backup_wiki / "topics" / "late.md").write_text(
                "---\ntype: Topic\ntitle: Late\n---\n\n# Late\n",
                encoding="utf-8",
            )

    with monkeypatch.context() as crash:
        crash.setattr(os, "rename", edit_the_wiki_that_was_moved_out)
        _crash_before_the_cleanup(crash)
        with pytest.raises(_SimulatedCrash):
            apply_pending_review(workspace, prepared.transaction_id)
    edited_wiki = _tree_bytes(workspace.wiki_dir)
    assert "topics/late.md" in edited_wiki
    assert not prepared.backup_wiki.exists()

    recover_transactions(workspace)

    assert _tree_bytes(workspace.wiki_dir) == edited_wiki
    assert not prepared.transaction_dir.exists()


def test_an_apply_that_somebody_completed_by_hand_only_lacks_its_raw_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whoever finds the new wiki in the journal may have put it in place themselves."""
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    prepared = _prepare(workspace, "notes")
    with monkeypatch.context() as crash:
        _crash_after_recording("accepted", crash)
        with pytest.raises(_SimulatedCrash):
            apply_pending_review(workspace, prepared.transaction_id)
    new_wiki = _tree_bytes(prepared.prospective_wiki)
    shutil.rmtree(workspace.wiki_dir)
    shutil.copytree(prepared.prospective_wiki, workspace.wiki_dir)
    assert _tree_bytes(workspace.raw_dir) == {}

    recover_transactions(workspace)

    assert _tree_bytes(workspace.wiki_dir) == new_wiki
    (raw_source,) = _tree_bytes(workspace.raw_dir).values()
    assert raw_source == b"notes first line\nnotes second line\n"
    assert not prepared.transaction_dir.exists()


def test_the_new_wiki_takes_the_place_of_an_old_one_that_is_gone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    prepared = _prepare(workspace, "notes")
    new_wiki = _tree_bytes(prepared.prospective_wiki)
    with monkeypatch.context() as crash:
        _crash_after_recording("swapping", crash)
        with pytest.raises(_SimulatedCrash):
            apply_pending_review(workspace, prepared.transaction_id)
    shutil.rmtree(workspace.wiki_dir)

    recover_transactions(workspace)

    assert _tree_bytes(workspace.wiki_dir) == new_wiki
    assert not prepared.transaction_dir.exists()
