# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Optimistic read boundaries for managed wikis. No lock or state file is created."""

import os
import stat
from collections import Counter
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import MappingProxyType

from bundlewalker.cancellation import checkpoint
from bundlewalker.domain import OkfDocument
from bundlewalker.errors import InvalidDocumentError, OkfError, WorkspaceBusyError
from bundlewalker.files import path_is_dir
from bundlewalker.okf.discovery import NonConcept
from bundlewalker.okf.documents import RESERVED_NAMES, document_type, parse_document, scan_reader
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.repository import OkfRepository, SkippedDocument
from bundlewalker.paths import belongs_to_another_program

type Stamp = tuple[int, int, int, int, int, int]
type Revisions = dict[str, Stamp | None]


def file_stamp(info: os.stat_result) -> Stamp:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _revisions(root: Path, max_entries: int | None) -> Revisions:
    """Cover renames, in-place changes, non-concept neighbours and directory swaps."""
    try:
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise OkfError("invalid bundle directory")
        result: Revisions = {"": file_stamp(info)}
        pending = [("", os.fspath(root))]
        while pending:
            checkpoint()
            prefix, directory = pending.pop()
            try:
                with os.scandir(directory) as entries:
                    for i, entry in enumerate(entries):
                        if i % 128 == 0:
                            checkpoint()
                        if belongs_to_another_program(entry.name):
                            continue
                        if max_entries is not None and len(result) > max_entries:
                            raise OkfError("too many visible bundle entries")
                        name = prefix + entry.name
                        item = entry.stat(follow_symlinks=False)
                        result[name] = file_stamp(item)
                        if stat.S_ISDIR(item.st_mode):
                            pending.append((name + "/", entry.path))
            except PermissionError:
                # The tolerant repository reports inaccessible subtrees as skipped.
                if not prefix:
                    raise
                result[prefix] = None
        return result
    except FileNotFoundError as exc:
        raise WorkspaceBusyError("workspace changed during read") from exc
    except OSError as exc:
        raise OkfError("cannot inspect bundle entries") from exc


@contextmanager
def consistent_tree(root: Path, *, max_entries: int | None = None) -> Generator[Revisions]:
    if not path_is_dir(root, follow_symlinks=False):
        raise OkfError("bundle root is not a directory")
    before = _revisions(root, max_entries)
    try:
        yield before
    finally:
        try:
            after = _revisions(root, max_entries)
        except OkfError as exc:
            raise WorkspaceBusyError("workspace changed during read") from exc
        if before != after:
            raise WorkspaceBusyError("workspace changed during read")


@contextmanager
def optional_tree(root: Path) -> Generator[Revisions]:
    """An absent originals folder has no root stamp, unlike a present empty one."""
    try:
        root.lstat()
    except FileNotFoundError:
        yield {}
        try:
            root.lstat()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise WorkspaceBusyError("workspace changed during read") from exc
        raise WorkspaceBusyError("workspace changed during read") from None
    except OSError as exc:
        raise OkfError("cannot inspect bundle entries") from exc
    else:
        with consistent_tree(root) as revisions:
            yield revisions


@dataclass(frozen=True, slots=True)
class Snapshot:
    root: Path
    now: datetime
    documents: Mapping[str, OkfDocument]
    skipped: tuple[SkippedDocument, ...]
    revisions: Mapping[str, Stamp | None]
    lookup: Callable[[str], OkfDocument | None] | None = None

    def count_types(self) -> tuple[dict[str, int], int]:
        """Stream validated types only when discovery has ruled out ambiguous paths."""
        if self.lookup is None:
            discovered = Counter(doc.metadata.type for doc in self.documents.values())
            return dict(sorted(discovered.items())), len(self.skipped)
        counts: Counter[str] = Counter()
        invalid = 0
        with scan_reader(self.root) as read:
            for index, (name, info) in enumerate(self.revisions.items()):
                if index % 64 == 0:
                    checkpoint()
                if not info or not stat.S_ISREG(info[2]):
                    continue
                relative = Path(name)
                if relative.suffix != ".md" or relative.name.casefold() in RESERVED_NAMES:
                    continue
                path = self.root / relative
                try:
                    counts[document_type(path, read(path, relative))] += 1
                except NonConcept:
                    continue
                except InvalidDocumentError:
                    invalid += 1
        return dict(sorted(counts.items())), invalid

    def inventory(self) -> Inventory:
        entries: dict[str, str] = {}
        for index, (name, info) in enumerate(self.revisions.items()):
            if index % 64 == 0:
                checkpoint()
            if info is None:
                continue
            if stat.S_ISDIR(info[2]):
                entries[name] = "directory"
            elif stat.S_ISREG(info[2]):
                entries[name] = "markdown" if name.endswith(".md") else "asset"
        for index, key in enumerate(self.documents):
            if index % 64 == 0:
                checkpoint()
            name = key + ".md"
            if name in entries:
                entries[name] = "concept"
        return Inventory(entries)


def _point_lookup(root: Path, revisions: Revisions) -> Callable[[str], OkfDocument | None] | None:
    """Parse only visited pages when all Markdown names are unambiguous and regular."""
    keys: set[str] = set()
    for index, (name, info) in enumerate(revisions.items()):
        if index % 64 == 0:
            checkpoint()
        if not info or stat.S_ISLNK(info[2]):
            return None
        if not name.casefold().endswith(".md") or not stat.S_ISREG(info[2]):
            continue
        if not name.endswith(".md") or name.casefold() in keys:
            return None  # Let the normal tolerant scan decide which spelling wins.
        keys.add(name.casefold())

    def lookup(key: str) -> OkfDocument | None:
        name = key + ".md"
        info = revisions.get(name)
        if (
            not info
            or not stat.S_ISREG(info[2])
            or name.rpartition("/")[2].casefold() in RESERVED_NAMES
        ):
            return None
        try:
            document = parse_document(root / name, root)
        except InvalidDocumentError:
            return None
        return document if document.concept_id == key else None

    return lookup


@contextmanager
def read_snapshot(
    repository: OkfRepository, now: datetime, *, readable: bool = False, point: bool = False
) -> Generator[Snapshot]:
    """Borrow one private document set. Re-read authoritative bytes on every invocation."""
    with consistent_tree(repository.root) as revisions:
        skipped: tuple[SkippedDocument, ...] = ()
        lookup = _point_lookup(repository.root, revisions) if readable and point else None
        if lookup is not None:
            documents: dict[str, OkfDocument] = {}
        elif readable:
            bundle = repository.scan_readable()
            documents, skipped = bundle.documents, bundle.skipped
        else:
            documents = repository.scan()
        yield Snapshot(
            repository.root,
            now,
            MappingProxyType(documents),
            skipped,
            MappingProxyType(revisions),
            lookup,
        )
