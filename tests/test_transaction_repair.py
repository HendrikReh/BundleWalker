# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Explicit repair is the way out of state that automatic recovery refuses to touch.

Recovery fails closed when it cannot authenticate a journal entry. Repair never guesses
either: it moves such entries to quarantine storage unchanged, puts a displaced wiki back,
and deletes nothing.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bundlewalker.domain import Citation, CitedAnswer, OkfMetadata, ReviewStatus
from bundlewalker.errors import TransactionError
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.transactions import (
    PreparedTransaction,
    apply_pending_review,
    get_pending_review,
    recover_transactions,
    repair_transactions,
)
from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis
from bundlewalker.workspace import Workspace, initialize_workspace

NOW = datetime(2026, 7, 21, 10, 30, tzinfo=UTC)
STAMP = "20260721T103000Z"


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def _workspace(root: Path) -> Workspace:
    workspace = initialize_workspace(root, occurred_at=NOW)
    (workspace.wiki_dir / "topics" / "agents.md").write_text(
        render_document(
            OkfMetadata(
                type="Topic",
                title="Agents",
                description="Knowledge about agents.",
                timestamp=NOW,
            ),
            "# Agents\n\nAgents can use tools.\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)
    return workspace


def _prepare(workspace: Workspace, title: str = "Agent tools") -> PreparedTransaction:
    return prepare_synthesis(
        workspace,
        AnsweredQuestion(
            answer=CitedAnswer(
                title=title,
                body="# Answer\n\nAgents can use tools [1].\n",
                citations=[Citation(number=1, concept_id="topics/agents")],
            ),
            read_ids=frozenset({"topics/agents"}),
        ),
        occurred_at=NOW,
    )


def _set_phase(prepared: PreparedTransaction, phase: str) -> None:
    manifest_path = prepared.transaction_dir / "manifest.json"
    values = json.loads(manifest_path.read_text(encoding="utf-8"))
    values["phase"] = phase
    manifest_path.write_text(json.dumps(values, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _private(workspace: Workspace, name: str) -> Path:
    return workspace.root / ".bundlewalker" / name


def _half_deleted_entry(workspace: Workspace) -> PreparedTransaction:
    """Leave what an interrupted in-place deletion by an older BundleWalker left behind."""
    prepared = _prepare(workspace)
    (prepared.transaction_dir / "manifest.json").unlink()
    (prepared.transaction_dir / "identity.json").unlink()
    return prepared


def test_repair_changes_nothing_in_a_workspace_without_private_state(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    before = _tree_bytes(workspace.root)

    repair = repair_transactions(workspace, occurred_at=NOW)

    assert repair.quarantined == ()
    assert repair.restored_wiki_from is None
    assert _tree_bytes(workspace.root) == before
    assert not _private(workspace, "quarantine").exists()


def test_repair_leaves_a_valid_pending_review_alone(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    prepared = _prepare(workspace)
    before = _tree_bytes(workspace.root)

    repair = repair_transactions(workspace, occurred_at=NOW)

    assert repair.quarantined == ()
    assert _tree_bytes(workspace.root) == before
    assert not _private(workspace, "quarantine").exists()
    review = get_pending_review(workspace)
    assert review is not None
    assert review.review_id == prepared.transaction_id
    assert review.status is ReviewStatus.PENDING


def test_repair_sets_an_unrecoverable_entry_aside_without_changing_a_byte(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    live_wiki = _tree_bytes(workspace.wiki_dir)
    prepared = _half_deleted_entry(workspace)
    entry = _tree_bytes(prepared.transaction_dir)
    with pytest.raises(TransactionError, match="authentication state is unavailable"):
        recover_transactions(workspace)

    repair = repair_transactions(workspace, occurred_at=NOW)

    quarantined = _private(workspace, "quarantine") / f"{STAMP}-{prepared.transaction_id}"
    assert [(item.name, item.quarantine_path) for item in repair.quarantined] == [
        (prepared.transaction_id, quarantined)
    ]
    assert "authentication state is unavailable" in repair.quarantined[0].reason
    assert repair.restored_wiki_from is None
    assert _tree_bytes(quarantined) == entry
    assert not prepared.transaction_dir.exists()
    assert _tree_bytes(workspace.wiki_dir) == live_wiki

    recover_transactions(workspace)
    assert get_pending_review(workspace) is None
    apply_pending_review(workspace, _prepare(workspace).transaction_id)
    assert not has_errors(lint_bundle(workspace.wiki_dir, workspace))
    assert _tree_bytes(quarantined) == entry


def test_repair_is_idempotent_and_never_overwrites_earlier_quarantine(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    first = _half_deleted_entry(workspace)
    first_bytes = _tree_bytes(first.transaction_dir)
    repair_transactions(workspace, occurred_at=NOW)
    assert repair_transactions(workspace, occurred_at=NOW).quarantined == ()

    # The same entry name at the same instant must not replace what is already kept.
    shutil.copytree(
        _private(workspace, "quarantine") / f"{STAMP}-{first.transaction_id}",
        first.transaction_dir,
    )
    (first.transaction_dir / "prospective-wiki" / "log.md").write_text("other\n", encoding="utf-8")
    repair = repair_transactions(workspace, occurred_at=NOW)

    kept = _private(workspace, "quarantine")
    assert sorted(path.name for path in kept.iterdir()) == [
        f"{STAMP}-{first.transaction_id}",
        f"{STAMP}-{first.transaction_id}-2",
    ]
    assert repair.quarantined[0].quarantine_path == kept / f"{STAMP}-{first.transaction_id}-2"
    assert _tree_bytes(kept / f"{STAMP}-{first.transaction_id}") == first_bytes


def test_repair_sets_aside_files_that_are_not_transaction_entries(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    prepared = _prepare(workspace)
    stray = prepared.transaction_dir.parent / "notes.txt"
    stray.write_text("mine\n", encoding="utf-8")
    (prepared.transaction_dir.parent / ".DS_Store").write_bytes(b"Bud1")

    repair = repair_transactions(workspace, occurred_at=NOW)

    assert [item.name for item in repair.quarantined] == ["notes.txt"]
    kept = _private(workspace, "quarantine") / f"{STAMP}-notes.txt"
    assert kept.read_text(encoding="utf-8") == "mine\n"
    assert (prepared.transaction_dir.parent / ".DS_Store").is_file()
    review = get_pending_review(workspace)
    assert review is not None
    assert review.status is ReviewStatus.PENDING


def test_repair_sets_aside_every_pending_review_when_there_is_more_than_one(
    tmp_path: Path,
) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    first = _prepare(workspace)
    parked = tmp_path / "parked"
    first.transaction_dir.rename(parked)
    second = _prepare(workspace, "Agent tooling")
    parked.rename(first.transaction_dir)
    with pytest.raises(TransactionError, match="more than one pending review"):
        recover_transactions(workspace)

    repair = repair_transactions(workspace, occurred_at=NOW)

    assert sorted(item.name for item in repair.quarantined) == sorted(
        [first.transaction_id, second.transaction_id]
    )
    assert {item.reason for item in repair.quarantined} == {
        "workspace contains more than one pending review"
    }
    assert get_pending_review(workspace) is None


def test_repair_finishes_recoverable_transactions_instead_of_setting_them_aside(
    tmp_path: Path,
) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    prepared = _prepare(workspace)
    new_tree = _tree_bytes(prepared.prospective_wiki)
    _set_phase(prepared, "swapping")
    orphan_name = "0" * 32
    broken = prepared.transaction_dir.parent / orphan_name
    broken.mkdir()
    (broken / "raw-source").write_bytes(b"orphan\n")

    repair = repair_transactions(workspace, occurred_at=NOW)

    assert [item.name for item in repair.quarantined] == [orphan_name]
    assert _tree_bytes(workspace.wiki_dir) == new_tree
    assert not prepared.transaction_dir.exists()
    assert get_pending_review(workspace) is None


def test_repair_puts_back_a_wiki_that_an_interrupted_swap_moved_aside(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    prepared = _prepare(workspace)
    _set_phase(prepared, "swapping")
    edited = workspace.wiki_dir / "topics" / "agents.md"
    edited.write_text(edited.read_text(encoding="utf-8") + "\nA concurrent edit.\n")
    displaced = _tree_bytes(workspace.wiki_dir)
    workspace.wiki_dir.rename(prepared.backup_wiki)
    with pytest.raises(TransactionError, match="does not match reviewed base"):
        recover_transactions(workspace)

    repair = repair_transactions(workspace, occurred_at=NOW)

    assert repair.restored_wiki_from == prepared.transaction_id
    assert _tree_bytes(workspace.wiki_dir) == displaced
    assert [item.name for item in repair.quarantined] == [prepared.transaction_id]
    kept = repair.quarantined[0].quarantine_path
    assert (kept / "prospective-wiki").is_dir()
    assert not (kept / "backup-wiki").exists()
    recover_transactions(workspace)
    assert get_pending_review(workspace) is None


def test_repair_refuses_to_guess_when_the_wiki_is_missing_and_cannot_be_put_back(
    tmp_path: Path,
) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    prepared = _half_deleted_entry(workspace)
    shutil.rmtree(workspace.wiki_dir)
    before = _tree_bytes(workspace.root)

    with pytest.raises(TransactionError, match="repair refused"):
        repair_transactions(workspace, occurred_at=NOW)

    assert _tree_bytes(workspace.root) == before
    assert prepared.transaction_dir.is_dir()
    assert not _private(workspace, "quarantine").exists()


def test_repair_keeps_a_changed_retired_backup_and_frees_the_workspace(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    prepared = _prepare(workspace)
    new_tree = _tree_bytes(prepared.prospective_wiki)
    _set_phase(prepared, "new-live")
    workspace.wiki_dir.rename(prepared.backup_wiki)
    prepared.prospective_wiki.rename(workspace.wiki_dir)
    retired = prepared.transaction_dir / ".retired-backup-interrupted"
    prepared.backup_wiki.rename(retired)
    late_edit = retired / "topics" / "agents.md"
    late_edit.write_text(late_edit.read_text(encoding="utf-8") + "\nA late edit.\n")
    with pytest.raises(TransactionError, match=r"backup.*identity"):
        recover_transactions(workspace)

    repair = repair_transactions(workspace, occurred_at=NOW)

    kept = repair.quarantined[0].quarantine_path / ".retired-backup-interrupted"
    assert "A late edit." in (kept / "topics" / "agents.md").read_text(encoding="utf-8")
    assert repair.restored_wiki_from is None
    assert _tree_bytes(workspace.wiki_dir) == new_tree
    recover_transactions(workspace)
    assert get_pending_review(workspace) is None
