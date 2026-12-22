# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Lint rules for what is not a page: the entries of a bundle, its indexes and its logs."""

import re
import stat
from collections.abc import Iterator, Sequence
from datetime import date
from itertools import pairwise
from pathlib import Path

import yaml

from bundlewalker.domain import LintFinding, OkfDocument, Severity
from bundlewalker.files import path_is_file, path_is_symlink
from bundlewalker.okf.derived import (
    index_kind,
    index_listings,
    split_bundle_metadata,
    with_bundle_metadata,
)
from bundlewalker.okf.findings import finding
from bundlewalker.okf.frontmatter import load_frontmatter
from bundlewalker.okf.tree import BundleEntry, BundleTree

_LOG_HEADING = re.compile(r"^## (?P<date>.+)$")


def lint_entries(tree: BundleTree) -> Iterator[LintFinding]:
    """Report links, special files and what cannot be inspected. No link is followed.

    What another program keeps in the bundle is not reported: it is not part of the bundle.
    """
    if tree.root in tree.unlisted:
        yield finding(Severity.ERROR, "PATH001", "cannot inspect bundle directory")
    for entry in tree.entries:
        problem = _entry_problem(entry)
        if problem is None and entry.path in tree.unlisted:
            problem = "cannot inspect bundle directory"
        if problem is not None:
            yield finding(Severity.ERROR, "PATH001", problem, entry.relative)


def _entry_problem(entry: BundleEntry) -> str | None:
    if entry.mode is None:
        return "cannot inspect bundle entry"
    if stat.S_ISLNK(entry.mode):
        return "symbolic link entries are not allowed in an OKF bundle"
    if not stat.S_ISDIR(entry.mode) and not stat.S_ISREG(entry.mode):
        return "bundle entry is not a regular file or directory"
    return None


def lint_indexes(
    tree: BundleTree, documents: Sequence[OkfDocument], *, workspace_checks: bool
) -> Iterator[LintFinding]:
    root = tree.root
    try:
        directories = {root, *(entry.path for entry in tree.entries if entry.is_directory)}
    except OSError:
        yield finding(Severity.ERROR, "INDEX001", "cannot scan bundle directories")
        return
    managed = _is_managed(root / "index.md")
    named_index = {entry.path for entry in tree.entries if entry.path.name == "index.md"}
    for directory, expected in index_listings(root, directories, documents):
        path = directory / "index.md"
        if not workspace_checks and directory not in tree.unlisted and path not in named_index:
            continue  # On a volume that ignores case, another name could pass for the index.
        for problem in _index_problems(
            path,
            expected,
            listed=directory not in tree.unlisted,
            is_root=directory == root,
            workspace_checks=workspace_checks,
            managed=managed,
        ):
            yield finding(
                Severity.WARNING if problem == "custom index retained" else Severity.ERROR,
                "INDEX001",
                problem,
                path.relative_to(root).as_posix(),
            )


def _is_managed(main: Path) -> bool:
    """Return whether BundleWalker keeps the indexes, by what the one of the root looks like."""
    try:
        return (
            not path_is_symlink(main)
            and path_is_file(main)
            and index_kind(main.read_text(encoding="utf-8"), "# Knowledge Index") == "managed"
        )
    except (OSError, UnicodeError):
        return False


def _index_problems(
    path: Path, listing: str, *, listed: bool, is_root: bool, workspace_checks: bool, managed: bool
) -> Iterator[str]:
    """Compare an index with its listing, which may follow bundle metadata in the root."""
    if not workspace_checks and not listed:
        yield "generated index is not readable UTF-8"
        return
    try:
        if not path_is_file(path) or path_is_symlink(path):
            if workspace_checks and managed:
                yield "missing generated index"
            return
        actual = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        yield "generated index is not readable UTF-8"
        return
    bundle_metadata = split_bundle_metadata(actual)[0] if is_root else ""
    if bundle_metadata and not _is_yaml_mapping(bundle_metadata):
        yield "bundle metadata frontmatter must be a YAML mapping"
    if actual.splitlines()[:1] == ["---"] and not bundle_metadata:
        yield "stale generated index" if not is_root else "unclosed root metadata"
    elif workspace_checks and actual != with_bundle_metadata(bundle_metadata, listing):
        if (
            index_kind(actual, listing.splitlines()[0]) == "custom"
            and len(split_bundle_metadata(actual)[1].strip().splitlines()) > 1
        ):
            yield "custom index retained"
        else:
            yield "stale generated index"


def _is_yaml_mapping(frontmatter_block: str) -> bool:
    lines = frontmatter_block.splitlines()
    try:
        parsed = load_frontmatter("\n".join(lines[1:-1]))
    except (yaml.YAMLError, ValueError, OverflowError, RecursionError):
        # As for a document: PyYAML does not fail with its own errors only.
        return False
    return isinstance(parsed, dict)


def lint_logs(tree: BundleTree, *, exact: bool = False) -> Iterator[LintFinding]:
    try:
        logs = [
            entry
            for entry in tree.entries
            if (entry.path.name if exact else entry.path.name.casefold()) == "log.md"
            and entry.is_file
        ]
    except OSError:
        yield finding(Severity.ERROR, "LOG001", "cannot scan bundle logs")
        return
    for entry in logs:
        for problem in _log_problems(tree.root, entry.path):
            yield finding(Severity.ERROR, "LOG001", problem, entry.relative)


def _log_problems(root: Path, path: Path) -> Iterator[str]:
    if path_is_symlink(path) or not path.resolve(strict=False).is_relative_to(
        root.resolve(strict=False)
    ):
        yield "log path escapes bundle"
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        yield "log is not readable UTF-8"
        return
    if lines[:1] == ["---"]:
        yield "log must not contain frontmatter"
    dates: list[date] = []
    for heading in filter(None, map(_LOG_HEADING.fullmatch, lines)):
        value = heading.group("date")
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            parsed = None
        if parsed is None or parsed.isoformat() != value:
            yield f"invalid log date: {value}"
        else:
            dates.append(parsed)
    if any(later > earlier for earlier, later in pairwise(dates)):
        yield "log date headings must be newest-first"
