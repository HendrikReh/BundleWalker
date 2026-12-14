# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""The identity of a wiki tree: what it covers, and how much work finding it takes."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from bundlewalker import transactions
from bundlewalker.errors import TransactionError
from tests.other_programs import add_files_of_other_programs

# Digests of the tree that _build_tree() writes, computed while every entry of a tree was
# still part of its identity and before trees were hashed in place. A change here would make
# every review that was prepared earlier look stale.
PLAIN_TREE_DIGEST = "76c5c376de7779e8f9bb0dca9979c7ccd73f3f049a7e288a4f366f454ad76545"
LINKED_TREE_DIGEST = "d610df0b6b97291e3b3bef8a6a1b0a46aa29715c28695142cccd651059060f34"


def _tree_digest(root: Path) -> str:
    return transactions._tree_digest(root)  # pyright: ignore[reportPrivateUsage]


def _materialized_tree_digest(root: Path, transaction_dir: Path) -> str:
    return transactions._materialized_tree_digest(  # pyright: ignore[reportPrivateUsage]
        root,
        transaction_dir,
    )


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
    assert _tree_digest(tree) == PLAIN_TREE_DIGEST
    assert _materialized_tree_digest(tree, transaction_dir) == PLAIN_TREE_DIGEST

    _add_links(tree)

    assert _materialized_tree_digest(tree, transaction_dir) == LINKED_TREE_DIGEST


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
        hashed_in_place.setattr(transactions, "_copy_tree_materialized", unexpected_copy)
        assert _tree_digest(tree) == PLAIN_TREE_DIGEST
        assert _materialized_tree_digest(tree, transaction_dir) == PLAIN_TREE_DIGEST

    _add_links(tree)

    assert _materialized_tree_digest(tree, transaction_dir) == LINKED_TREE_DIGEST
    assert list(transaction_dir.iterdir()) == []


def test_a_changed_file_of_another_program_leaves_the_identity_as_it_is(tree: Path) -> None:
    add_files_of_other_programs(tree)
    before = _tree_digest(tree)

    (tree / ".obsidian" / "workspace.json").write_bytes(b"{}")
    (tree / "topics" / ".DS_Store").unlink()
    (tree / "a" / ".DS_Store").write_bytes(b"new")

    assert _tree_digest(tree) == before

    (tree / "a" / "y.md").write_bytes(b"three")

    assert _tree_digest(tree) != before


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

    transactions._sync_tree(tree)  # pyright: ignore[reportPrivateUsage]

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

    monkeypatch.setattr(transactions, "_copy_tree_materialized", unexpected_copy)
    monkeypatch.setattr(transactions.tempfile, "mkdtemp", unexpected_directory)

    assert _materialized_tree_digest(tree, transaction_dir) == PLAIN_TREE_DIGEST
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

    assert _materialized_tree_digest(tree, transaction_dir) == _tree_digest(copy)


def test_a_tree_with_links_is_hashed_as_if_the_links_were_their_targets(
    tree: Path,
    transaction_dir: Path,
    tmp_path: Path,
) -> None:
    _add_links(tree)
    copy = tmp_path / "copy"
    shutil.copytree(tree, copy, symlinks=False)

    assert _materialized_tree_digest(tree, transaction_dir) == _tree_digest(copy)
    assert list(transaction_dir.iterdir()) == []
    with pytest.raises(TransactionError, match="wiki tree contains a symlink"):
        _tree_digest(tree)


def test_a_link_that_leaves_the_tree_is_refused(
    tree: Path,
    transaction_dir: Path,
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("outside\n", encoding="utf-8")
    (tree / "topics" / "escape.md").symlink_to(outside)

    with pytest.raises(TransactionError, match="symlink escapes its tree"):
        _materialized_tree_digest(tree, transaction_dir)
    assert list(transaction_dir.iterdir()) == []


def test_a_link_to_nothing_is_refused(tree: Path, transaction_dir: Path) -> None:
    (tree / "topics" / "dangling.md").symlink_to(tree / "topics" / "missing.md")

    with pytest.raises(TransactionError):
        _materialized_tree_digest(tree, transaction_dir)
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
            _tree_digest(tree)
        with pytest.raises(TransactionError, match="could not hash wiki tree"):
            _materialized_tree_digest(tree, transaction_dir)
    finally:
        locked.chmod(0o755)

    assert _tree_digest(tree) != PLAIN_TREE_DIGEST


def test_a_special_file_is_refused(tree: Path, transaction_dir: Path) -> None:
    os.mkfifo(tree / "topics" / "pipe")

    with pytest.raises(TransactionError, match="wiki tree contains a special file"):
        _tree_digest(tree)
    with pytest.raises(TransactionError, match="wiki tree contains a special file"):
        _materialized_tree_digest(tree, transaction_dir)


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
        _tree_digest(root)
    with pytest.raises(TransactionError, match="is not a regular directory"):
        _materialized_tree_digest(root, transaction_dir)
