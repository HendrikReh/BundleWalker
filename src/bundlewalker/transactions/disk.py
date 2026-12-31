# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Files and wiki trees on disk: their identity, copies of them, and flushing them."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple

from bundlewalker import files
from bundlewalker.errors import TransactionError
from bundlewalker.files import path_exists, path_is_dir, path_is_symlink
from bundlewalker.paths import belongs_to_another_program, names_of_other_programs

_CHUNK_BYTES = 256 * 1024


class _TreeContainsSymlinkError(TransactionError):
    """A tree that was to be hashed where it is holds a symbolic link."""


class Link(NamedTuple):
    path: str
    target_digest: str


def link_state(root: Path, name: str) -> Link:
    """Bind the literal target without putting private filesystem paths in a review."""
    target = os.fsencode(os.readlink(root / name))
    return Link(name, hashlib.sha256(target).hexdigest())


def copy_tree_materialized(source: Path, destination: Path) -> tuple[Link, ...]:
    """Copy a tree with every symbolic link replaced by what it points to.

    What another program keeps in the tree is not copied.
    """
    if path_is_symlink(source) or not path_is_dir(source):
        raise TransactionError(f"workspace tree is not a regular directory: {source}")
    resolved_source = source.resolve(strict=False)
    links: list[Link] = []
    try:
        for relative, entry in _tree_entries(source):
            if entry.is_symlink():
                links.append(link_state(source, relative))
                target = Path(entry.path).resolve(strict=True)
                if not target.is_relative_to(resolved_source):
                    raise TransactionError(f"workspace symlink escapes its tree: {entry.path}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, destination, symlinks=False, ignore=names_of_other_programs)
        return tuple(links)
    except (OSError, RuntimeError) as exc:
        raise TransactionError(f"could not stage workspace tree: {source}") from exc


def tree_digest(root: Path) -> str:
    """Return the identity of a wiki tree: every relative path in it and every file's bytes."""
    if path_is_symlink(root) or not path_is_dir(root):
        raise TransactionError(f"wiki tree is not a regular directory: {root}")
    digest = hashlib.sha256()
    try:
        for relative, entry in _tree_entries(root):
            name = relative.encode("utf-8", "surrogateescape")
            if entry.is_symlink():
                raise _TreeContainsSymlinkError(f"wiki tree contains a symlink: {entry.path}")
            if entry.is_dir(follow_symlinks=False):
                digest.update(b"D")
                digest.update(len(name).to_bytes(8, "big"))
                digest.update(name)
            elif entry.is_file(follow_symlinks=False):
                digest.update(b"F")
                digest.update(len(name).to_bytes(8, "big"))
                digest.update(name)
                with open(entry.path, "rb", buffering=0) as file:
                    size = os.fstat(file.fileno()).st_size
                    digest.update(size.to_bytes(8, "big"))
                    while chunk := file.read(_CHUNK_BYTES):
                        digest.update(chunk)
                    if file.tell() != size:
                        raise OSError(f"file changed while it was read: {entry.path}")
            else:
                raise TransactionError(f"wiki tree contains a special file: {entry.path}")
    except OSError as exc:
        raise TransactionError(f"could not hash wiki tree: {root}") from exc
    return digest.hexdigest()


def _tree_entries(root: Path) -> list[tuple[str, os.DirEntry[str]]]:
    """List what a wiki tree consists of, by relative POSIX path and ordered by that path.

    What another program keeps in the tree is no part of it and is left out, with all that
    is below it. Such files neither make a tree a different one nor are they BundleWalker's
    to flush to disk or to follow.

    A glob passes over a directory that it cannot read. This fails instead, so that what
    such a directory holds is never left out of a digest without anyone noticing.
    """
    found: list[tuple[str, os.DirEntry[str]]] = []
    pending = [("", os.fspath(root))]
    while pending:
        prefix, directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                if belongs_to_another_program(entry.name):
                    continue
                relative = f"{prefix}{entry.name}"
                found.append((relative, entry))
                if entry.is_dir(follow_symlinks=False):
                    pending.append((f"{relative}/", entry.path))
    found.sort(key=lambda item: item[0])
    return found


def materialized_tree_digest(source: Path, transaction_dir: Path) -> str:
    return materialized_tree_state(source, transaction_dir)[0]


def materialized_tree_state(source: Path, transaction_dir: Path) -> tuple[str, tuple[Link, ...]]:
    """Return the materialized digest and the paths of the links it flattens.

    A tree without links is its own materialized form and is hashed where it is. Only a tree
    that holds a link is copied first, with the links followed.
    """
    try:
        return tree_digest(source), ()
    except _TreeContainsSymlinkError:
        pass
    scratch_parent = transaction_dir if path_is_dir(transaction_dir) else transaction_dir.parent
    try:
        scratch = Path(
            tempfile.mkdtemp(
                prefix=".tree-check-",
                dir=scratch_parent,
            )
        )
    except OSError as exc:
        raise TransactionError("could not create tree identity staging") from exc
    try:
        materialized = scratch / "tree"
        links = copy_tree_materialized(source, materialized)
        return tree_digest(materialized), links
    finally:
        _remove_tree_if_safe(scratch)


def sync_tree(root: Path) -> None:
    if path_is_symlink(root) or not path_is_dir(root):
        raise TransactionError(f"cannot sync non-directory tree: {root}")
    resolved_root = root.resolve(strict=False)
    directories = [root]
    try:
        for _, entry in _tree_entries(root):
            path = Path(entry.path)
            if entry.is_symlink():
                target = path.resolve(strict=True)
                if not target.is_relative_to(resolved_root):
                    raise TransactionError(f"tree symlink escapes during sync: {path}")
                continue
            if entry.is_dir(follow_symlinks=False):
                directories.append(path)
                continue
            if not entry.is_file(follow_symlinks=False):
                raise TransactionError(f"tree contains a special file during sync: {path}")
            sync_file(path)
        for directory in sorted(
            directories,
            key=lambda path: len(path.relative_to(root).parts),
            reverse=True,
        ):
            sync_directory(directory)
    except OSError as exc:
        raise TransactionError(f"could not recursively sync tree: {root}") from exc


def sync_file(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def file_digest(path: Path) -> str:
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest()
    except OSError as exc:
        raise TransactionError(f"could not verify file digest: {path}") from exc


def directory_exists(path: Path, label: str) -> bool:
    if path_is_symlink(path) or (path_exists(path) and not path_is_dir(path)):
        raise TransactionError(f"{label} is not a regular directory")
    return path_is_dir(path)


def remove_tree(path: Path) -> None:
    if path_is_symlink(path) or (path_exists(path) and not path_is_dir(path)):
        raise TransactionError(f"refusing to remove non-directory transaction path: {path}")
    if not path_exists(path):
        return
    try:
        files.remove_tree(path)
    except OSError as exc:
        raise TransactionError(f"could not remove transaction path: {path}") from exc


def _remove_tree_if_safe(path: Path) -> None:
    if path_is_dir(path) and not path_is_symlink(path):
        with suppress(OSError):
            files.remove_tree(path)


def sync_directory(path: Path) -> None:
    try:
        files.flush_directory(path)
    except OSError as exc:
        raise TransactionError(f"could not sync directory: {path}") from exc


def sync_drive(directory: Path) -> None:
    """Flush a directory, and have its drive write down all that it was handed before."""
    try:
        files.flush_drive(directory)
    except OSError as exc:
        raise TransactionError(f"could not flush the drive of directory: {directory}") from exc
