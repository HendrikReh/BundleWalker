# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""The identity of a wiki tree: what it covers, and how much work finding it takes."""

from __future__ import annotations

import os
import shutil
import tempfile
import tracemalloc
from pathlib import Path

import pytest

from bundlewalker.errors import TransactionError
from bundlewalker.transactions import disk
from tests.other_programs import add_files_of_other_programs

# Digests of the tree that _build_tree() writes, computed while every entry of a tree was
# still part of its identity and before trees were hashed in place. A change here would make
# every review that was prepared earlier look stale.
PLAIN_TREE_DIGEST = "76c5c376de7779e8f9bb0dca9979c7ccd73f3f049a7e288a4f366f454ad76545"
LINKED_TREE_DIGEST = "d610df0b6b97291e3b3bef8a6a1b0a46aa29715c28695142cccd651059060f34"


def _build_tree(root: Path) -> Path:
    (root / "topics" / "nested").mkdir(parents=True)
    (root / "a-b").mkdir()
    (root / "a").mkdir()
    (root / "empty").mkdir()
    (root / "topics" / "agents.md").write_bytes(b"---\ntype: Topic\n---\n\n# Agents\n")
    (root / "topics" / "nested" / "tools.md").write_bytes(b"---\ntype: Entity\n---\n\n# Tools\r\n")
    (root / "a-b" / "x.md").write_bytes(b"one")
    (root / "a" / "x.md").write_bytes(b"two")
    (root / "index.md").write_bytes(b"# Index\n")
    return root


def _add_links(root: Path) -> None:
    (root / "topics" / "alias.md").symlink_to(root / "topics" / "agents.md")
    (root / "linked").symlink_to(root / "topics", target_is_directory=True)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return _build_tree(tmp_path / "wiki")


@pytest.fixture
def transaction_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "transaction"
    directory.mkdir()
    return directory


def test_the_digest_of_a_tree_has_not_changed(tree: Path, transaction_dir: Path) -> None:
    assert disk.tree_digest(tree) == PLAIN_TREE_DIGEST
    assert disk.materialized_tree_digest(tree, transaction_dir) == PLAIN_TREE_DIGEST

    _add_links(tree)

    assert disk.materialized_tree_digest(tree, transaction_dir) == LINKED_TREE_DIGEST


def test_what_other_programs_keep_in_a_tree_is_not_part_of_its_identity(
    tree: Path,
    transaction_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_files_of_other_programs(tree)
    (tree / ".hidden").write_bytes(b"")
    os.mkfifo(tree / ".obsidian" / "requests.pipe")
    (tree / ".obsidian" / "elsewhere").symlink_to(tree.parent)

    def unexpected_copy(source: Path, _destination: Path) -> None:
        raise AssertionError(f"a link of another program is no reason to copy: {source}")

    with monkeypatch.context() as hashed_in_place:
        hashed_in_place.setattr(disk, "copy_tree_materialized", unexpected_copy)
        assert disk.tree_digest(tree) == PLAIN_TREE_DIGEST
        assert disk.materialized_tree_digest(tree, transaction_dir) == PLAIN_TREE_DIGEST

    _add_links(tree)

    assert disk.materialized_tree_digest(tree, transaction_dir) == LINKED_TREE_DIGEST
    assert list(transaction_dir.iterdir()) == []


def test_a_changed_file_of_another_program_leaves_the_identity_as_it_is(tree: Path) -> None:
    add_files_of_other_programs(tree)
    before = disk.tree_digest(tree)

    (tree / ".obsidian" / "workspace.json").write_bytes(b"{}")
    (tree / "topics" / ".DS_Store").unlink()
    (tree / "a" / ".DS_Store").write_bytes(b"new")

    assert disk.tree_digest(tree) == before

    (tree / "a" / "y.md").write_bytes(b"three")

    assert disk.tree_digest(tree) != before


def test_a_tree_is_synced_without_what_other_programs_keep_in_it(
    tree: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_files_of_other_programs(tree)
    os.mkfifo(tree / ".obsidian" / "requests.pipe")
    (tree / ".obsidian" / "elsewhere").symlink_to(tree.parent)
    opened: list[str] = []
    original_open = os.open

    def recording_open(path: str | os.PathLike[str], flags: int, *args: int, **kwargs: int) -> int:
        opened.append(Path(path).relative_to(tree).as_posix())
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", recording_open)

    disk.sync_tree(tree)

    assert sorted(opened) == [
        ".",
        "a",
        "a-b",
        "a-b/x.md",
        "a/x.md",
        "empty",
        "index.md",
        "topics",
        "topics/agents.md",
        "topics/nested",
        "topics/nested/tools.md",
    ]


def test_a_tree_without_links_is_hashed_where_it_is(
    tree: Path,
    transaction_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_copy(source: Path, _destination: Path) -> None:
        raise AssertionError(f"a tree without links must not be copied: {source}")

    def unexpected_directory(*_args: object, **_kwargs: object) -> str:
        raise AssertionError("a tree without links needs no staging directory")

    monkeypatch.setattr(disk, "copy_tree_materialized", unexpected_copy)
    monkeypatch.setattr(tempfile, "mkdtemp", unexpected_directory)

    assert disk.materialized_tree_digest(tree, transaction_dir) == PLAIN_TREE_DIGEST
    assert list(transaction_dir.iterdir()) == []


def test_hashing_in_place_agrees_with_hashing_a_copy(
    tree: Path,
    transaction_dir: Path,
    tmp_path: Path,
) -> None:
    (tree / "topics" / "café.md").write_bytes("# Café\n".encode())
    (tree / "topics" / "nested" / "deeper" / "deepest").mkdir(parents=True)
    copy = tmp_path / "copy"
    shutil.copytree(tree, copy, symlinks=False)

    assert disk.materialized_tree_digest(tree, transaction_dir) == disk.tree_digest(copy)


def test_a_tree_with_links_is_hashed_as_if_the_links_were_their_targets(
    tree: Path,
    transaction_dir: Path,
    tmp_path: Path,
) -> None:
    _add_links(tree)
    copy = tmp_path / "copy"
    shutil.copytree(tree, copy, symlinks=False)

    assert disk.materialized_tree_digest(tree, transaction_dir) == disk.tree_digest(copy)
    assert list(transaction_dir.iterdir()) == []
    with pytest.raises(TransactionError, match="wiki tree contains a symlink"):
        disk.tree_digest(tree)


def test_a_link_that_leaves_the_tree_is_refused(
    tree: Path,
    transaction_dir: Path,
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("outside\n", encoding="utf-8")
    (tree / "topics" / "escape.md").symlink_to(outside)

    with pytest.raises(TransactionError, match="symlink escapes its tree"):
        disk.materialized_tree_digest(tree, transaction_dir)
    assert list(transaction_dir.iterdir()) == []


def test_a_link_to_nothing_is_refused(tree: Path, transaction_dir: Path) -> None:
    (tree / "topics" / "dangling.md").symlink_to(tree / "topics" / "missing.md")

    with pytest.raises(TransactionError):
        disk.materialized_tree_digest(tree, transaction_dir)
    assert list(transaction_dir.iterdir()) == []


@pytest.mark.skipif(os.geteuid() == 0, reason="the superuser can list every directory")
def test_a_directory_that_cannot_be_listed_is_an_error_and_not_an_empty_directory(
    tree: Path,
    transaction_dir: Path,
) -> None:
    locked = tree / "empty"
    (locked / "unseen.md").write_bytes(b"content the digest must not skip")
    locked.chmod(0o000)
    try:
        with pytest.raises(TransactionError, match="could not hash wiki tree"):
            disk.tree_digest(tree)
        with pytest.raises(TransactionError, match="could not hash wiki tree"):
            disk.materialized_tree_digest(tree, transaction_dir)
    finally:
        locked.chmod(0o755)

    assert disk.tree_digest(tree) != PLAIN_TREE_DIGEST


def test_a_special_file_is_refused(tree: Path, transaction_dir: Path) -> None:
    os.mkfifo(tree / "topics" / "pipe")

    with pytest.raises(TransactionError, match="wiki tree contains a special file"):
        disk.tree_digest(tree)
    with pytest.raises(TransactionError, match="wiki tree contains a special file"):
        disk.materialized_tree_digest(tree, transaction_dir)


@pytest.mark.parametrize("kind", ["missing", "file", "link"])
def test_the_root_must_be_a_real_directory(
    tree: Path,
    transaction_dir: Path,
    tmp_path: Path,
    kind: str,
) -> None:
    root = tmp_path / "root"
    if kind == "file":
        root.write_bytes(b"not a directory")
    elif kind == "link":
        root.symlink_to(tree, target_is_directory=True)

    with pytest.raises(TransactionError, match="is not a regular directory"):
        disk.tree_digest(root)
    with pytest.raises(TransactionError, match="is not a regular directory"):
        disk.materialized_tree_digest(root, transaction_dir)


def test_a_large_file_is_hashed_without_holding_it_in_memory(tmp_path: Path) -> None:
    """A wiki may hold attachments, and each was read as a whole several times for a review."""
    tree = tmp_path / "wiki"
    tree.mkdir()
    attachment = tree / "recording.bin"
    with attachment.open("wb") as file:
        file.truncate(32 * 1024 * 1024)

    tracemalloc.start()
    try:
        disk.tree_digest(tree)
        disk.file_digest(attachment)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < 2 * 1024 * 1024


def test_a_file_that_grows_while_it_is_hashed_gives_no_digest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its size is a part of the digest, so one of the two would be wrong."""
    tree = tmp_path / "wiki"
    tree.mkdir()
    page = tree / "page.md"
    page.write_text("First line.\n", encoding="utf-8")
    fstat = os.fstat

    def write_after_the_size_is_known(descriptor: int) -> os.stat_result:
        result = fstat(descriptor)
        with page.open("a", encoding="utf-8") as file:
            file.write("Second line.\n")
        return result

    monkeypatch.setattr(disk.os, "fstat", write_after_the_size_is_known)

    with pytest.raises(TransactionError, match="could not hash wiki tree") as raised:
        disk.tree_digest(tree)

    assert "changed while it was read" in str(raised.value.__cause__)
