# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Storing the raw source of a review on volumes and in directories that make it hard.

The raw source is the first thing that an accepted review writes. When it cannot be written,
nothing has happened yet: the review has to stay, and so does access to the workspace.
"""

from __future__ import annotations

import errno
import json
import os
import stat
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
from bundlewalker.errors import ReviewStaleError, TransactionError
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import (
    PreparedTransaction,
    apply_pending_review,
    discard_pending_review,
    get_pending_review,
    prepare_transaction,
    recover_transactions,
)
from bundlewalker.workspace import RawSource, Workspace, initialize_workspace, load_raw_source

NOW = datetime(2026, 7, 21, 9, 0, tzinfo=UTC)
# What the systems answer when a volume has no hard links: exFAT on macOS, FAT and exFAT on
# Linux, some file systems in user space.
NO_HARD_LINKS = [errno.ENOTSUP, errno.EPERM, errno.ENOSYS]


class _SimulatedCrash(BaseException):
    """Stands in for a process death; deliberately not an Exception."""


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _prepare(tmp_path: Path) -> tuple[PreparedTransaction, RawSource]:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    note = tmp_path / "notes.txt"
    note.write_bytes(b"first line\nsecond line\n")
    source = load_raw_source(note, workspace)
    draft = DraftConcept(
        operation=ChangeOperation.CREATE,
        path=source.concept_id,
        type=ConceptType.SOURCE,
        title="Notes",
        description="Knowledge about the notes.",
        body="# Notes\n\nA grounded claim [1].\n",
        citations=[Citation(number=1, concept_id=source.concept_id, start_line=1, end_line=2)],
    )
    prepared = prepare_transaction(
        workspace,
        ChangeSet(summary="Integrated notes.", source_sha256=source.sha256, drafts=[draft]),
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
    return prepared, source


def _refuse_hard_links(monkeypatch: pytest.MonkeyPatch, error_number: int) -> None:
    def refuse(*_arguments: Any, **_options: Any) -> None:
        raise OSError(error_number, os.strerror(error_number))

    monkeypatch.setattr(os, "link", refuse)


def _raw_files(workspace: Workspace) -> dict[str, bytes]:
    return _tree_bytes(workspace.raw_dir)


def _phase(prepared: PreparedTransaction) -> str:
    manifest = json.loads((prepared.transaction_dir / "manifest.json").read_text(encoding="utf-8"))
    return manifest["phase"]


@pytest.mark.parametrize("error_number", NO_HARD_LINKS, ids=errno.errorcode.__getitem__)
def test_a_raw_source_is_stored_on_a_volume_without_hard_links(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error_number: int,
) -> None:
    prepared, source = _prepare(tmp_path)
    workspace = prepared.workspace
    new_wiki = _tree_bytes(prepared.prospective_wiki)
    _refuse_hard_links(monkeypatch, error_number)

    apply_pending_review(workspace, prepared.transaction_id)

    assert _raw_files(workspace) == {source.stored_relative_path.name: source.content}
    assert _tree_bytes(workspace.wiki_dir) == new_wiki
    assert not has_errors(lint_bundle(workspace.wiki_dir, workspace))
    assert get_pending_review(workspace) is None
    assert not prepared.transaction_dir.exists()


@pytest.mark.parametrize(
    "error_number", [errno.EINVAL, errno.ENOTSUP], ids=errno.errorcode.__getitem__
)
def test_a_review_is_applied_on_a_volume_that_cannot_flush_a_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error_number: int,
) -> None:
    """As some network shares answer. There, the change is as lasting as the share makes it."""
    real_fsync = os.fsync

    def fsync(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError(error_number, os.strerror(error_number))
        real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", fsync)
    prepared, source = _prepare(tmp_path)
    workspace = prepared.workspace
    new_wiki = _tree_bytes(prepared.prospective_wiki)

    apply_pending_review(workspace, prepared.transaction_id)

    assert _raw_files(workspace) == {source.stored_relative_path.name: source.content}
    assert _tree_bytes(workspace.wiki_dir) == new_wiki
    assert not prepared.transaction_dir.exists()


def test_an_interruption_never_leaves_a_part_of_a_copied_raw_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Die at each call that the copy consists of, then let the next command recover."""
    steps = ("open", "fsync", "rename")
    for step in steps:
        prepared, source = _prepare(tmp_path / step)
        workspace = prepared.workspace
        new_wiki = _tree_bytes(prepared.prospective_wiki)
        original = getattr(os, step)

        def die_once_links_are_refused(
            *arguments: Any,
            _original: Any = original,
            **options: Any,
        ) -> Any:
            raise _SimulatedCrash

        def refuse_links_and_arm(
            *_arguments: Any,
            _step: str = step,
            _die: Any = die_once_links_are_refused,
            **_options: Any,
        ) -> None:
            monkeypatch.setattr(os, _step, _die)
            raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))

        with monkeypatch.context() as context:
            context.setattr(os, "link", refuse_links_and_arm)
            with pytest.raises(_SimulatedCrash):
                apply_pending_review(workspace, prepared.transaction_id)
            monkeypatch.setattr(os, step, original)
        assert _raw_files(workspace) == {}, step

        _refuse_hard_links(monkeypatch, errno.ENOTSUP)
        recover_transactions(workspace)
        monkeypatch.undo()

        assert _raw_files(workspace) == {source.stored_relative_path.name: source.content}, step
        assert _tree_bytes(workspace.wiki_dir) == new_wiki, step
        assert not prepared.transaction_dir.exists(), step


def test_a_review_whose_raw_source_cannot_be_stored_stays_pending(tmp_path: Path) -> None:
    prepared, source = _prepare(tmp_path)
    workspace = prepared.workspace
    live_wiki = _tree_bytes(workspace.wiki_dir)
    new_wiki = _tree_bytes(prepared.prospective_wiki)
    workspace.raw_dir.chmod(0o500)
    try:
        for _attempt in range(2):
            with pytest.raises(TransactionError, match=r"raw source.*still pending") as raised:
                apply_pending_review(workspace, prepared.transaction_id)
            assert not isinstance(raised.value, ReviewStaleError)
            assert "Permission denied" in str(raised.value)

            # Nothing was written, and no later command is held up.
            recover_transactions(workspace)
            review = get_pending_review(workspace)
            assert review is not None
            assert review.status is ReviewStatus.PENDING
            assert _tree_bytes(workspace.wiki_dir) == live_wiki
            assert _raw_files(workspace) == {}
    finally:
        workspace.raw_dir.chmod(0o700)

    apply_pending_review(workspace, prepared.transaction_id)

    assert _tree_bytes(workspace.wiki_dir) == new_wiki
    assert _raw_files(workspace) == {source.stored_relative_path.name: source.content}


@pytest.mark.parametrize("error_number", [errno.ENOSPC, errno.EIO, errno.EROFS])
def test_a_full_or_failing_disk_leaves_the_review_to_be_discarded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error_number: int,
) -> None:
    prepared, _source = _prepare(tmp_path)
    workspace = prepared.workspace
    live_wiki = _tree_bytes(workspace.wiki_dir)
    _refuse_hard_links(monkeypatch, error_number)

    with pytest.raises(TransactionError, match=os.strerror(error_number)):
        apply_pending_review(workspace, prepared.transaction_id)
    discard_pending_review(workspace, prepared.transaction_id)

    assert get_pending_review(workspace) is None
    assert _tree_bytes(workspace.wiki_dir) == live_wiki


def test_recovery_gives_back_a_review_whose_raw_source_cannot_be_stored(tmp_path: Path) -> None:
    """An apply was killed right after the review was accepted, and the next command only reads."""
    prepared, _source = _prepare(tmp_path)
    workspace = prepared.workspace
    live_wiki = _tree_bytes(workspace.wiki_dir)
    manifest_path = prepared.transaction_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["phase"] = "accepted"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    workspace.raw_dir.chmod(0o500)
    try:
        recover_transactions(workspace)
        review = get_pending_review(workspace)
    finally:
        workspace.raw_dir.chmod(0o700)

    assert _phase(prepared) == "prepared"
    assert review is not None
    assert review.status is ReviewStatus.PENDING
    assert _tree_bytes(workspace.wiki_dir) == live_wiki
