# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What other programs keep in a wiki is theirs.

A review does not depend on it: such files may come, change and go while a review waits.
An apply does not lose it: the new wiki gets every such entry as it is when the apply runs.
"""

from __future__ import annotations

import os
import shutil
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from bundlewalker import paths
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
from bundlewalker.okf import lint as okf_lint
from bundlewalker.okf import repository as okf_repository
from bundlewalker.okf import tree as okf_tree
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.paths import belongs_to_another_program
from bundlewalker.transactions import (
    PreparedTransaction,
    apply_pending_review,
    discard_pending_review,
    disk,
    get_pending_review,
    other_programs,
    prepare_transaction,
)
from bundlewalker.workspace import Workspace, initialize_workspace, load_raw_source
from tests.other_programs import add_files_of_other_programs

NOW = datetime(2026, 7, 21, 12, 0, tzinfo=UTC)


def _workspace(tmp_path: Path) -> Workspace:
    return initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)


def _prepare(workspace: Workspace, title: str = "Source notes") -> PreparedTransaction:
    input_path = workspace.root.parent / f"{title}.txt"
    input_path.write_bytes(f"first line of {title}\nsecond line\n".encode())
    source = load_raw_source(input_path, workspace)
    draft = DraftConcept(
        operation=ChangeOperation.CREATE,
        path=source.concept_id,
        type=ConceptType.SOURCE,
        title=title,
        description=f"Knowledge about {title}.",
        tags=["test"],
        body=f"# {title}\n\nA grounded claim [1].\n",
        citations=[Citation(number=1, concept_id=source.concept_id, start_line=1, end_line=1)],
    )
    change_set = ChangeSet(
        summary=f"Integrated {title}.",
        source_sha256=source.sha256,
        drafts=[draft],
    )
    context = ChangeValidationContext(
        mode="ingest",
        repository=OkfRepository(workspace.wiki_dir),
        readable_concepts=frozenset(),
        source=source,
    )
    return prepare_transaction(
        workspace,
        change_set,
        context,
        source,
        NOW,
        kind=ReviewKind.INGESTION,
    )


def _kept_by_other_programs(wiki: Path) -> dict[str, bytes | str]:
    """Everything below a wiki that is not part of it: a file's bytes, a link's target."""
    kept: dict[str, bytes | str] = {}
    for path in sorted(wiki.rglob("*")):
        relative = path.relative_to(wiki)
        if not any(belongs_to_another_program(part) for part in relative.parts):
            continue
        if path.is_symlink():
            kept[relative.as_posix()] = f"-> {os.readlink(path)}"
        elif path.is_dir():
            kept[f"{relative.as_posix()}/"] = ""
        elif path.is_file():
            kept[relative.as_posix()] = path.read_bytes()
    return kept


def _documents(wiki: Path) -> dict[str, bytes]:
    return {
        path.relative_to(wiki).as_posix(): path.read_bytes()
        for path in sorted(wiki.rglob("*.md"))
        if not any(belongs_to_another_program(part) for part in path.relative_to(wiki).parts)
    }


def _status(workspace: Workspace) -> ReviewStatus | None:
    review = get_pending_review(workspace)
    return None if review is None else review.status


def test_a_review_stays_pending_while_other_programs_come_and_go(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    prepared = _prepare(workspace)

    add_files_of_other_programs(workspace.wiki_dir)
    assert _status(workspace) is ReviewStatus.PENDING
    (workspace.wiki_dir / ".obsidian" / "workspace.json").write_bytes(b'{"active": "log.md"}\n')
    (workspace.wiki_dir / "topics" / ".agents.md.swp").unlink()
    assert _status(workspace) is ReviewStatus.PENDING

    apply_pending_review(workspace, prepared.transaction_id)

    assert _status(workspace) is None
    assert not has_errors(lint_bundle(workspace.wiki_dir, workspace))


def test_a_changed_document_still_makes_a_review_stale(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    add_files_of_other_programs(workspace.wiki_dir)
    prepared = _prepare(workspace)

    (workspace.wiki_dir / "topics" / "written-by-hand.md").write_text(
        "---\ntype: Topic\ntitle: By hand\ndescription: An edit.\ntags: []\n---\n\n# By hand\n",
        encoding="utf-8",
    )

    assert _status(workspace) is ReviewStatus.STALE
    with pytest.raises(ReviewStaleError):
        apply_pending_review(workspace, prepared.transaction_id)


def test_a_prepared_review_holds_nothing_of_other_programs(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    add_files_of_other_programs(workspace.wiki_dir)

    prepared = _prepare(workspace)

    assert _kept_by_other_programs(prepared.prospective_wiki) == {}
    review = get_pending_review(workspace)
    assert review is not None
    for name in (".obsidian", ".trash", ".DS_Store", "Thumbs.db", "._agents"):
        assert name not in review.diff
    assert "sources/" in review.diff


def test_an_apply_gives_the_new_wiki_what_other_programs_keep_at_that_moment(
    tmp_path: Path,
) -> None:
    workspace = _workspace(tmp_path)
    wiki = workspace.wiki_dir
    add_files_of_other_programs(wiki)
    prepared = _prepare(workspace)
    # Between the review and its apply, the other programs go on with their own work.
    layout = wiki / ".obsidian" / "workspace.json"
    layout.write_bytes(b'{"active": "log.md", "panes": 2}\n')
    layout.chmod(0o600)
    os.utime(layout, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    (wiki / ".obsidian" / "app.json").unlink()
    (wiki / ".obsidian" / "snippets").mkdir()
    (wiki / ".obsidian" / "snippets" / "wide.css").write_bytes(b"body { max-width: none; }\n")
    (wiki / "topics" / ".agents.md.swp").unlink()
    (wiki / "sources" / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1 sources")
    expected = _kept_by_other_programs(wiki)
    assert expected["topics/.#agents.md"] == "-> someone@host.1234:1700000000"

    apply_pending_review(workspace, prepared.transaction_id)

    assert _kept_by_other_programs(wiki) == expected
    carried = (wiki / ".obsidian" / "workspace.json").stat()
    assert stat.S_IMODE(carried.st_mode) == 0o600
    assert carried.st_mtime_ns == 1_700_000_000_000_000_000
    assert len(list((wiki / "sources").glob("*source-notes.md"))) == 1
    assert not has_errors(lint_bundle(wiki, workspace))
    assert sorted(path.relative_to(wiki).as_posix() for path in wiki.rglob("index.md")) == [
        "entities/index.md",
        "index.md",
        "sources/index.md",
        "syntheses/index.md",
        "topics/index.md",
    ]
    assert not prepared.transaction_dir.exists()


def test_an_editor_that_holds_a_document_open_does_not_stop_a_review(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    lock = workspace.wiki_dir / "topics" / ".#agents.md"
    lock.symlink_to("someone@host.1234:1700000000")

    prepared = _prepare(workspace)
    apply_pending_review(workspace, prepared.transaction_id)

    assert lock.is_symlink()
    assert os.readlink(lock) == "someone@host.1234:1700000000"
    assert _status(workspace) is None


def test_what_cannot_be_copied_is_left_behind(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    add_files_of_other_programs(workspace.wiki_dir)
    pipe = workspace.wiki_dir / ".obsidian" / "requests.pipe"
    os.mkfifo(pipe)
    prepared = _prepare(workspace)
    expected = _kept_by_other_programs(workspace.wiki_dir)

    apply_pending_review(workspace, prepared.transaction_id)

    assert not pipe.exists()
    assert _kept_by_other_programs(workspace.wiki_dir) == expected


@pytest.mark.skipif(os.geteuid() == 0, reason="the superuser can read every file")
def test_a_file_that_cannot_be_read_leaves_the_review_pending(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    add_files_of_other_programs(workspace.wiki_dir)
    prepared = _prepare(workspace)
    documents = _documents(workspace.wiki_dir)
    unreadable = workspace.wiki_dir / ".obsidian" / "app.json"
    unreadable.chmod(0)

    try:
        with pytest.raises(TransactionError, match="could not carry over") as raised:
            apply_pending_review(workspace, prepared.transaction_id)
    finally:
        unreadable.chmod(0o644)

    assert ".obsidian/app.json" in str(raised.value)
    assert _status(workspace) is ReviewStatus.PENDING
    assert _documents(workspace.wiki_dir) == documents

    apply_pending_review(workspace, prepared.transaction_id)

    assert _status(workspace) is None
    assert unreadable.read_bytes() == b'{"alwaysUpdateLinks": true}\n'


def _write_during_every_copy(
    monkeypatch: pytest.MonkeyPatch,
    target: Path,
    *,
    times: int | None,
) -> list[bytes]:
    """Have another program rewrite one of its files while its files are being copied."""
    written: list[bytes] = []
    original = other_programs.replace_entries

    def copy_while_another_program_writes(live: Path, prospective: Path) -> None:
        original(live, prospective)
        if times is None or len(written) < times:
            content = b"saved again " * (len(written) + 1)
            target.write_bytes(content)
            written.append(content)

    monkeypatch.setattr(
        other_programs,
        "replace_entries",
        copy_while_another_program_writes,
    )
    return written


def test_a_file_that_changes_while_it_is_carried_over_is_carried_over_again(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = _workspace(tmp_path)
    add_files_of_other_programs(workspace.wiki_dir)
    prepared = _prepare(workspace)
    layout = workspace.wiki_dir / ".obsidian" / "workspace.json"
    written = _write_during_every_copy(monkeypatch, layout, times=2)

    apply_pending_review(workspace, prepared.transaction_id)

    assert len(written) == 2
    assert layout.read_bytes() == written[-1]
    assert _status(workspace) is None


@pytest.mark.parametrize("gone", [".obsidian/workspace.json", ".obsidian/plugins"])
def test_what_is_removed_while_it_is_copied_leaves_no_part_of_itself(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gone: str,
) -> None:
    workspace = _workspace(tmp_path)
    add_files_of_other_programs(workspace.wiki_dir)
    prepared = _prepare(workspace)
    entry = workspace.wiki_dir / gone
    copy_file, make_directory = shutil.copy2, Path.mkdir

    def copy_a_file_that_is_gone(source: Path, *arguments: Any, **options: Any) -> Any:
        if source == entry:
            source.unlink(missing_ok=True)
        return copy_file(source, *arguments, **options)

    def make_the_copy_of_a_directory_that_is_gone(
        self: Path, *arguments: Any, **options: Any
    ) -> None:
        make_directory(self, *arguments, **options)
        if self.name == entry.name and entry.is_dir():
            shutil.rmtree(entry)

    with monkeypatch.context() as while_it_is_removed:
        while_it_is_removed.setattr(shutil, "copy2", copy_a_file_that_is_gone)
        while_it_is_removed.setattr(Path, "mkdir", make_the_copy_of_a_directory_that_is_gone)
        apply_pending_review(workspace, prepared.transaction_id)

    kept = _kept_by_other_programs(workspace.wiki_dir)
    assert not any(path.startswith(gone) for path in kept)
    assert ".obsidian/app.json" in kept
    assert _status(workspace) is None


def test_an_apply_gives_up_while_another_program_never_stops_writing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = _workspace(tmp_path)
    add_files_of_other_programs(workspace.wiki_dir)
    prepared = _prepare(workspace)
    documents = _documents(workspace.wiki_dir)
    layout = workspace.wiki_dir / ".obsidian" / "workspace.json"

    with monkeypatch.context() as while_it_writes:
        written = _write_during_every_copy(while_it_writes, layout, times=None)
        with pytest.raises(TransactionError, match="kept changing"):
            apply_pending_review(workspace, prepared.transaction_id)

    assert layout.read_bytes() == written[-1]
    assert _status(workspace) is ReviewStatus.PENDING
    assert _documents(workspace.wiki_dir) == documents

    apply_pending_review(workspace, prepared.transaction_id)

    assert layout.read_bytes() == written[-1]
    assert _status(workspace) is None


def test_a_review_from_a_version_that_took_those_files_for_the_wiki_is_stale(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = _workspace(tmp_path)
    wiki = workspace.wiki_dir
    (wiki / ".obsidian").mkdir()
    (wiki / ".obsidian" / "app.json").write_bytes(b"{}\n")
    (wiki / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")

    def everything_is_part_of_the_wiki(_name: str) -> bool:
        return False

    with monkeypatch.context() as earlier_version:
        for module in (paths, disk, other_programs, okf_tree, okf_repository, okf_lint):
            earlier_version.setattr(
                module,
                "belongs_to_another_program",
                everything_is_part_of_the_wiki,
            )
        prepared = _prepare(workspace)
        assert (prepared.prospective_wiki / ".obsidian" / "index.md").is_file()
        assert _status(workspace) is ReviewStatus.PENDING

    assert _status(workspace) is ReviewStatus.STALE
    with pytest.raises(ReviewStaleError):
        apply_pending_review(workspace, prepared.transaction_id)
    discard_pending_review(workspace, prepared.transaction_id)

    again = _prepare(workspace)
    apply_pending_review(workspace, again.transaction_id)

    assert _status(workspace) is None
    assert (wiki / ".obsidian" / "app.json").read_bytes() == b"{}\n"
    assert not (wiki / ".obsidian" / "index.md").exists()
    assert ".obsidian" not in (wiki / "index.md").read_text(encoding="utf-8")
