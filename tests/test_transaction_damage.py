# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Damage to a pending proposal must not block a workspace.

A pending review is inert until it is accepted, so nothing that happens to its staged files
may stop reading, recovery, or its own discard.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bundlewalker.changes import ChangeValidationContext
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    CitedAnswer,
    ConceptType,
    DraftConcept,
    OkfMetadata,
    ReviewKind,
    ReviewStatus,
)
from bundlewalker.errors import ReviewPendingError, ReviewStaleError, TransactionError
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import (
    PreparedTransaction,
    apply_pending_review,
    discard_pending_review,
    get_pending_review,
    prepare_transaction,
    recover_transactions,
    repair_transactions,
)
from bundlewalker.workflows.ask import (
    AnsweredQuestion,
    AnsweredSynthesisRefresh,
    prepare_synthesis,
    prepare_synthesis_refresh,
)
from bundlewalker.workspace import Workspace, initialize_workspace, load_raw_source

NOW = datetime(2026, 7, 20, 9, 0, tzinfo=UTC)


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


def _prepare_ingestion(workspace: Workspace, name: str = "notes") -> PreparedTransaction:
    source_path = workspace.root.parent / f"{workspace.root.name}-{name}.txt"
    source_path.write_bytes(f"{name} first line\n{name} second line\n".encode())
    source = load_raw_source(source_path, workspace)
    draft = DraftConcept(
        operation=ChangeOperation.CREATE,
        path=source.concept_id,
        type=ConceptType.SOURCE,
        title=f"Source {name}",
        description=f"Knowledge about {name}.",
        tags=["test"],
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


def _answer(body: str) -> CitedAnswer:
    return CitedAnswer(
        title="Agent tools",
        body=body,
        citations=[Citation(number=1, concept_id="topics/agents")],
    )


def _prepare_synthesis(workspace: Workspace) -> PreparedTransaction:
    return prepare_synthesis(
        workspace,
        AnsweredQuestion(
            answer=_answer("# Answer\n\nAgents can use tools [1].\n"),
            read_ids=frozenset({"topics/agents"}),
        ),
        occurred_at=NOW,
    )


def _prepare_refresh(workspace: Workspace) -> PreparedTransaction:
    apply_pending_review(workspace, _prepare_synthesis(workspace).transaction_id)
    target = OkfRepository(workspace.wiki_dir).get("syntheses/agent-tools")
    prepared = prepare_synthesis_refresh(
        workspace,
        AnsweredSynthesisRefresh(
            answer=_answer("# Answer\n\nAgents can also call tools [1].\n"),
            read_ids=frozenset({"topics/agents"}),
            target=target,
        ),
        occurred_at=NOW,
    )
    assert isinstance(prepared, PreparedTransaction)
    return prepared


def _edit_staged_page(prepared: PreparedTransaction) -> None:
    page = prepared.prospective_wiki / "log.md"
    page.write_text(page.read_text(encoding="utf-8") + "\ntampered\n", encoding="utf-8")


def _remove_staged_tree(prepared: PreparedTransaction) -> None:
    shutil.rmtree(prepared.prospective_wiki)


def _edit_staged_raw_payload(prepared: PreparedTransaction) -> None:
    (prepared.transaction_dir / "raw-source").write_bytes(b"different bytes\n")


def _remove_staged_raw_payload(prepared: PreparedTransaction) -> None:
    (prepared.transaction_dir / "raw-source").unlink()


def _remove_identity(prepared: PreparedTransaction) -> None:
    (prepared.transaction_dir / "identity.json").unlink()


def _truncate_identity(prepared: PreparedTransaction) -> None:
    (prepared.transaction_dir / "identity.json").write_bytes(b"")


def _nest_identity_deeply(prepared: PreparedTransaction) -> None:
    (prepared.transaction_dir / "identity.json").write_bytes(b"[" * 100_000)


def _put_a_long_integer_into_the_identity(prepared: PreparedTransaction) -> None:
    (prepared.transaction_dir / "identity.json").write_bytes(b'{"x": ' + b"9" * 5_000 + b"}")


def _remove_review_record(prepared: PreparedTransaction) -> None:
    (prepared.transaction_dir / "review.json").unlink()


def _forge_review_record(prepared: PreparedTransaction) -> None:
    review_path = prepared.transaction_dir / "review.json"
    values = json.loads(review_path.read_text(encoding="utf-8"))
    values["diff"] = "forged diff\n"
    review_path.write_text(json.dumps(values, indent=2, sort_keys=True) + "\n", encoding="utf-8")


_STAGED_CONTENT_DAMAGE: list[Callable[[PreparedTransaction], None]] = [
    _edit_staged_page,
    _remove_staged_tree,
    _edit_staged_raw_payload,
    _remove_staged_raw_payload,
]
_REVIEW_RECORD_DAMAGE: list[Callable[[PreparedTransaction], None]] = [
    _remove_identity,
    _truncate_identity,
    _nest_identity_deeply,
    _put_a_long_integer_into_the_identity,
    _remove_review_record,
    _forge_review_record,
]


@pytest.mark.parametrize(
    "damage",
    _STAGED_CONTENT_DAMAGE + _REVIEW_RECORD_DAMAGE,
    ids=lambda damage: damage.__name__.removeprefix("_"),
)
def test_a_damaged_proposal_is_stale_blocks_nothing_and_can_be_discarded(
    tmp_path: Path,
    damage: Callable[[PreparedTransaction], None],
) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    live_wiki = _tree_bytes(workspace.wiki_dir)
    prepared = _prepare_ingestion(workspace)
    proposed = get_pending_review(workspace)
    assert proposed is not None
    damage(prepared)

    # Recovery runs before every operation, reads included, and must not be stopped.
    recover_transactions(workspace)
    review = get_pending_review(workspace)

    assert review is not None
    assert review.review_id == prepared.transaction_id
    assert review.status is ReviewStatus.STALE
    assert review.kind is ReviewKind.INGESTION
    assert review.summary == "Integrated notes."
    assert review.changed_paths == proposed.changed_paths
    with pytest.raises(ReviewStaleError):
        apply_pending_review(workspace, prepared.transaction_id)
    with pytest.raises(ReviewPendingError) as pending:
        _prepare_ingestion(workspace, "other")
    assert pending.value.review_id == prepared.transaction_id
    assert _tree_bytes(workspace.wiki_dir) == live_wiki
    assert not any(workspace.raw_dir.iterdir())

    discard_pending_review(workspace, prepared.transaction_id)

    assert get_pending_review(workspace) is None
    assert not prepared.transaction_dir.exists()
    assert _tree_bytes(workspace.wiki_dir) == live_wiki
    follow_up = _prepare_ingestion(workspace, "other")
    apply_pending_review(workspace, follow_up.transaction_id)
    assert get_pending_review(workspace) is None


@pytest.mark.parametrize(
    "damage",
    _REVIEW_RECORD_DAMAGE,
    ids=lambda damage: damage.__name__.removeprefix("_"),
)
def test_a_review_with_damaged_records_shows_none_of_their_content(
    tmp_path: Path,
    damage: Callable[[PreparedTransaction], None],
) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    prepared = _prepare_ingestion(workspace)
    damage(prepared)

    review = get_pending_review(workspace)

    assert review is not None
    assert "damaged" in review.diff
    assert "forged" not in review.diff
    assert prepared.diff not in review.diff
    assert review.created_at.tzinfo is not None


@pytest.mark.parametrize(
    ("prepare", "kind"),
    [
        (_prepare_ingestion, ReviewKind.INGESTION),
        (_prepare_synthesis, ReviewKind.SYNTHESIS),
        (_prepare_refresh, ReviewKind.REFRESH),
    ],
    ids=["ingestion", "synthesis", "refresh"],
)
def test_a_review_with_damaged_records_keeps_its_kind(
    tmp_path: Path,
    prepare: Callable[[Workspace], PreparedTransaction],
    kind: ReviewKind,
) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    prepared = prepare(workspace)
    intact = get_pending_review(workspace)
    assert intact is not None
    assert intact.kind is kind
    _remove_review_record(prepared)

    damaged = get_pending_review(workspace)

    assert damaged is not None
    assert damaged.kind is kind
    assert damaged.summary == intact.summary
    assert damaged.changed_paths == intact.changed_paths
    assert damaged.status is ReviewStatus.STALE


def test_a_pending_entry_that_holds_a_displaced_wiki_still_fails_closed(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path / "knowledge")
    prepared = _prepare_ingestion(workspace)
    prepared.backup_wiki.mkdir()

    with pytest.raises(TransactionError, match="backup"):
        recover_transactions(workspace)
    with pytest.raises(TransactionError, match="backup"):
        discard_pending_review(workspace, prepared.transaction_id)

    assert prepared.backup_wiki.is_dir()


def _edit_manifest(
    prepared: PreparedTransaction, edit: Callable[[dict[str, object]], None]
) -> None:
    manifest_path = prepared.transaction_dir / "manifest.json"
    values = json.loads(manifest_path.read_text(encoding="utf-8"))
    edit(values)
    manifest_path.write_text(json.dumps(values, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _set_draft_path(values: dict[str, object], path: str) -> None:
    drafts = values["drafts"]
    assert isinstance(drafts, list)
    drafts[0]["path"] = path


def _drop_the_operation_of_a_draft(content: bytes) -> bytes:
    values = json.loads(content)
    del values["drafts"][0]["operation"]
    return json.dumps(values).encode()


_NO_READER_TAKES: dict[str, Callable[[bytes], bytes]] = {
    "nested too deeply": lambda _content: b"[" * 100_000,
    "with an integer of 5,000 digits": lambda content: content.replace(
        b'"schema_version": 2', b'"schema_version": ' + b"9" * 5_000
    ),
    "with a draft that lacks a field": _drop_the_operation_of_a_draft,
}


@pytest.mark.parametrize("damage", _NO_READER_TAKES.values(), ids=_NO_READER_TAKES.keys())
def test_a_manifest_that_no_reader_takes_is_refused_and_can_be_set_aside(
    tmp_path: Path,
    damage: Callable[[bytes], bytes],
) -> None:
    """Each of these ended every command in an unexpected error, repair included."""
    workspace = _workspace(tmp_path / "knowledge")
    live_wiki = _tree_bytes(workspace.wiki_dir)
    prepared = _prepare_ingestion(workspace)
    manifest_path = prepared.transaction_dir / "manifest.json"
    manifest_path.write_bytes(damage(manifest_path.read_bytes()))

    with pytest.raises(TransactionError):
        recover_transactions(workspace)
    with pytest.raises(TransactionError):
        get_pending_review(workspace)

    repair = repair_transactions(workspace, occurred_at=NOW)

    assert [item.name for item in repair.quarantined] == [prepared.transaction_id]
    assert get_pending_review(workspace) is None
    assert _tree_bytes(workspace.wiki_dir) == live_wiki


_NO_FILE_SYSTEM_TAKES: dict[str, Callable[[dict[str, object]], None]] = {
    "a NUL character in the staged path": lambda values: values.update(
        prospective_path=f"{values['prospective_path']}\x00"
    ),
    "a NUL character in the backup path": lambda values: values.update(
        backup_path=f"{values['backup_path']}\x00"
    ),
    "a NUL character in the raw path": lambda values: values.update(raw_path="raw/no\x00tes.txt"),
    "a NUL character in a draft path": lambda values: _set_draft_path(values, "sources/no\x00tes"),
    "a surrogate in the staged path": lambda values: values.update(
        prospective_path=f"\ud800/{values['prospective_path']}"
    ),
    "a surrogate in the raw path": lambda values: values.update(raw_path="raw/\udfff.txt"),
    "a surrogate in a draft path": lambda values: _set_draft_path(values, "sources/\ud800"),
}


@pytest.mark.parametrize("edit", _NO_FILE_SYSTEM_TAKES.values(), ids=_NO_FILE_SYSTEM_TAKES.keys())
def test_a_manifest_path_that_no_file_system_takes_is_refused_and_can_be_set_aside(
    tmp_path: Path,
    edit: Callable[[dict[str, object]], None],
) -> None:
    """Such a path ended every command, repair included, in an error of the operating system.

    The error is no ``OSError``, so nothing caught it: the workspace was locked out until the
    entry was removed by hand.
    """
    workspace = _workspace(tmp_path / "knowledge")
    live_wiki = _tree_bytes(workspace.wiki_dir)
    prepared = _prepare_ingestion(workspace)
    _edit_manifest(prepared, edit)

    with pytest.raises(TransactionError):
        recover_transactions(workspace)
    with pytest.raises(TransactionError):
        get_pending_review(workspace)

    repair = repair_transactions(workspace, occurred_at=NOW)

    assert [item.name for item in repair.quarantined] == [prepared.transaction_id]
    recover_transactions(workspace)
    assert get_pending_review(workspace) is None
    assert _tree_bytes(workspace.wiki_dir) == live_wiki
    apply_pending_review(workspace, _prepare_ingestion(workspace, "other").transaction_id)
