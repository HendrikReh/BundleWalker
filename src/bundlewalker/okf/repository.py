# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import logging
import os
import stat
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path, PurePosixPath

from bundlewalker.cancellation import checkpoint
from bundlewalker.domain import OkfDocument
from bundlewalker.errors import InvalidDocumentError, OkfError
from bundlewalker.files import path_is_dir, path_is_file, path_is_symlink
from bundlewalker.okf.discovery import NonConcept
from bundlewalker.okf.documents import (
    RESERVED_NAMES,
    concept_path,
    parse_document,
    parse_document_bytes,
    scan_reader,
)
from bundlewalker.okf.tree import bundle_entries
from bundlewalker.paths import belongs_to_another_program, can_name_a_file, relative_parts

_LOGGER = logging.getLogger(__name__)
_UNLISTED = "cannot list directory"


@dataclass(frozen=True, slots=True)
class ConceptSummary:
    concept_id: str
    type: str
    title: str | None
    description: str | None
    tags: tuple[str, ...]

    @classmethod
    def from_document(cls, document: OkfDocument) -> ConceptSummary:
        return cls(
            concept_id=document.concept_id,
            type=document.metadata.type,
            title=document.metadata.title,
            description=document.metadata.description,
            tags=tuple(document.metadata.tags),
        )


@dataclass(frozen=True, slots=True)
class SkippedDocument:
    """A file that looks like a concept but cannot be used as one.

    It stands for a directory, too, that cannot be listed and so may hold any number of them.
    """

    path: str
    """Where the file is, as a POSIX path relative to the bundle root."""

    reason: str

    @property
    def concept_id(self) -> str:
        """The concept ID the file would have if it were valid."""
        return PurePosixPath(self.path).with_suffix("").as_posix()


@dataclass(frozen=True, slots=True)
class ReadableBundle:
    """The valid documents of a bundle, and the files that had to be left out."""

    documents: dict[str, OkfDocument]
    skipped: tuple[SkippedDocument, ...]


@dataclass(frozen=True, slots=True)
class DirectoryListing:
    """What lies directly below one directory of a bundle."""

    directories: tuple[str, ...]
    concepts: tuple[ConceptSummary, ...]


class _Lookup(Enum):
    NEEDS_SCAN = auto()
    """The names alone do not tell: some differ only by case, or a directory is not readable."""


class OkfRepository:
    def __init__(self, root: Path) -> None:
        self.root = root

    def scan(self) -> dict[str, OkfDocument]:
        """Return every document, or fail on the first file that is not a valid one.

        Anything that writes, links or cites needs the whole bundle and uses this. It fails as
        well on a directory that it cannot list, instead of returning the rest as the whole.
        """
        documents: list[OkfDocument] = []
        folded_paths: dict[str, str] = {}
        with scan_reader(self.root) as read:
            paths = self._document_paths(unlisted=_refuse_unlisted)
            for i, (path, linked) in enumerate(paths):
                if i % 64 == 0:
                    checkpoint()
                relative = path.relative_to(self.root)
                try:
                    document = (
                        parse_document(path, self.root)
                        if linked
                        else parse_document_bytes(path, relative, read(path, relative))
                    )
                except NonConcept:
                    continue
                folded = document.concept_id.casefold()
                if previous := folded_paths.get(folded):
                    raise OkfError(
                        f"case-folded concept path collision: {previous} and {document.concept_id}"
                    )
                folded_paths[folded] = document.concept_id
                documents.append(document)

        return {
            document.concept_id: document
            for document in sorted(documents, key=lambda item: item.concept_id)
        }

    def scan_readable(self) -> ReadableBundle:
        """Return every valid document and name the files that had to be left out.

        For looking at a bundle: one damaged file must not hide all the others. Of two files
        whose concept paths differ only by case, the first in path order is kept.
        """
        documents: dict[str, OkfDocument] = {}
        skipped: list[SkippedDocument] = []
        folded_paths: dict[str, str] = {}

        def skip_directory(directory: Path) -> None:
            relative = directory.relative_to(self.root).as_posix()
            skipped.append(SkippedDocument(relative, _UNLISTED))

        with scan_reader(self.root) as read:
            paths = sorted(self._document_paths(unlisted=skip_directory))
            for i, (path, linked) in enumerate(paths):
                if i % 64 == 0:
                    checkpoint()
                relative = path.relative_to(self.root)
                try:
                    document = (
                        parse_document(path, self.root)
                        if linked
                        else parse_document_bytes(path, relative, read(path, relative))
                    )
                except NonConcept:
                    continue
                except InvalidDocumentError as error:
                    skipped.append(SkippedDocument(relative.as_posix(), error.problem))
                    continue
                folded = document.concept_id.casefold()
                if previous := folded_paths.get(folded):
                    skipped.append(
                        SkippedDocument(
                            relative.as_posix(),
                            f"concept path differs only by case from {previous}",
                        )
                    )
                    continue
                folded_paths[folded] = document.concept_id
                documents[document.concept_id] = document
        skipped.sort(key=lambda entry: PurePosixPath(entry.path))
        for entry in skipped:
            _LOGGER.debug("left out %s: %s", entry.path, entry.reason)
        return ReadableBundle(dict(sorted(documents.items())), tuple(skipped))

    def _document_paths(self, *, unlisted: Callable[[Path], None]) -> Iterator[tuple[Path, bool]]:
        if not path_is_dir(self.root):
            raise OkfError(f"bundle root is not a directory: {self.root}")

        def report(directory: Path) -> None:
            if directory == self.root:
                raise OkfError(f"bundle root cannot be listed: {self.root}")
            unlisted(directory)

        for path in bundle_entries(self.root, unlisted=report):
            if _concept_name(path.name) is None:
                continue
            try:
                mode = path.lstat().st_mode
            except OSError:
                # A path we cannot inspect must still be reported by the reader.
                yield path, False
            else:
                if stat.S_ISREG(mode):
                    yield path, False
                elif stat.S_ISLNK(mode) and _may_be_a_file(path):
                    yield path, True

    def get(self, concept_id: str) -> OkfDocument:
        """Return one document, or fail if it does not exist or is not valid.

        Only that document is read. The rest of the bundle is looked at only when names
        differ only by case or cannot be listed, where a scan is what refuses the bundle.
        """
        concept_path(self.root, concept_id)
        located = self._locate(concept_id)
        if located is _Lookup.NEEDS_SCAN:
            document = self.scan().get(concept_id)
        else:
            document = None if located is None else parse_document(located, self.root)
        if document is None or document.concept_id != concept_id:
            raise OkfError(f"concept not found: {concept_id}")
        return document

    def find_readable(self, concept_id: str) -> OkfDocument | SkippedDocument | None:
        """Return what `scan_readable` says about one concept, reading only its own file.

        The result is the document, the reason its file was left out, or None if no file
        holds a concept with this ID.
        """
        concept_path(self.root, concept_id)
        located = self._locate(concept_id)
        if located is None:
            return None
        if located is _Lookup.NEEDS_SCAN:
            bundle = self.scan_readable()
            return bundle.documents.get(concept_id) or next(
                (entry for entry in bundle.skipped if entry.concept_id == concept_id),
                None,
            )
        try:
            document = parse_document(located, self.root)
        except NonConcept:
            return None
        except InvalidDocumentError as error:
            return SkippedDocument(located.relative_to(self.root).as_posix(), error.problem)
        return document if document.concept_id == concept_id else None

    def _locate(self, concept_id: str) -> Path | _Lookup | None:
        """Find the file that a scan reads for a concept ID, without scanning.

        A scan takes concept IDs from the names that directories list, so a name is matched
        exactly as it is listed, never as the file system would resolve it: an ID in another
        case or another Unicode form is a different ID. Like a scan, this does not look below
        a directory that is a symbolic link, nor at what another program keeps in the bundle.
        """
        if not path_is_dir(self.root):
            raise OkfError(f"bundle root is not a directory: {self.root}")
        parts = relative_parts(concept_id)
        if parts is None or any(belongs_to_another_program(part) for part in parts):
            return None
        try:
            return self._locate_by_listing(parts)
        except OSError:
            return _Lookup.NEEDS_SCAN

    def _locate_by_listing(self, parts: tuple[str, ...]) -> Path | _Lookup | None:
        directory = self.root
        for part in parts[:-1]:
            names = os.listdir(directory)
            if part not in names:
                return None
            if _differs_only_by_case(part, names):
                return _Lookup.NEEDS_SCAN
            directory = directory / part
            if path_is_symlink(directory) or not path_is_dir(directory):
                return None

        concepts = {
            name: concept
            for name in os.listdir(directory)
            if (concept := _concept_name(name)) is not None
        }
        files = [name for name, concept in concepts.items() if concept == parts[-1]]
        if not files:
            return None
        if len(files) > 1 or _differs_only_by_case(parts[-1], concepts.values()):
            return _Lookup.NEEDS_SCAN
        path = directory / files[0]
        return path if path_is_file(path) else None

    def list(self, directory: str = "") -> list[ConceptSummary]:
        return list(self.children(directory).concepts)

    def children(self, directory: str = "") -> DirectoryListing:
        """List the directories and the concepts directly below a directory, from one scan."""
        return directory_listing(self.scan().values(), directory)


def directory_listing(documents: Iterable[OkfDocument], directory: str) -> DirectoryListing:
    """List children from the very same documents used for eligibility checks."""
    parent = _concept_directory(directory)
    directories: set[str] = set()
    concepts: list[ConceptSummary] = []
    for document in documents:
        document_parent = PurePosixPath(document.concept_id).parent
        if document_parent == parent:
            concepts.append(ConceptSummary.from_document(document))
        elif document_parent.is_relative_to(parent):
            next_level = document_parent.relative_to(parent).parts[0]
            directories.add((parent / next_level).as_posix())
    return DirectoryListing(tuple(sorted(directories)), tuple(concepts))


def _refuse_unlisted(directory: Path) -> None:
    raise InvalidDocumentError(_UNLISTED, directory)


def _may_be_a_file(path: Path) -> bool:
    """Return whether to read a path as a document.

    A path that may not even be looked at counts, so that reading it says what is wrong.
    """
    try:
        return path_is_file(path)
    except OSError:
        return True


def _concept_name(file_name: str) -> str | None:
    """Return the last part of the concept ID that a file name stands for, if it is a concept."""
    name = PurePosixPath(file_name)
    if name.suffix.casefold() != ".md" or file_name.casefold() in RESERVED_NAMES:
        return None
    return name.with_suffix("").name


def _differs_only_by_case(name: str, names: Iterable[str]) -> bool:
    folded = name.casefold()
    return any(other != name and other.casefold() == folded for other in names)


def _concept_directory(directory: str) -> PurePosixPath:
    if directory in {"", "."}:
        return PurePosixPath(".")
    if not can_name_a_file(directory):
        raise OkfError(f"unsafe concept directory: {directory!r}")
    if relative_parts(directory) is None:
        raise OkfError(f"unsafe concept directory: {directory}")
    return PurePosixPath(directory)
