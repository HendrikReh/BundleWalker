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

# Digests of the tree that _build_tree() writes, computed before trees were hashed in place.
# A change here would make every review that was prepared earlier look stale.
PLAIN_TREE_DIGEST = "4b81935b21c789f5874acfdc5e21292b41f86208abfb7fb4a884235b7c14414c"
LINKED_TREE_DIGEST = "33b715cccb6432b6e640252baf82afd7f8439c34542917f3256174e212fcaaf1"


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
    (root / ".hidden").write_bytes(b"")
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
