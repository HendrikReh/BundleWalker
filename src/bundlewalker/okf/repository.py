# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from bundlewalker.domain import OkfDocument
from bundlewalker.errors import InvalidDocumentError, OkfError
from bundlewalker.okf.documents import RESERVED_NAMES, concept_path, parse_document

_LOGGER = logging.getLogger(__name__)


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
    """A file that looks like a concept but cannot be used as one."""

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


class OkfRepository:
    def __init__(self, root: Path) -> None:
        self.root = root

    def scan(self) -> dict[str, OkfDocument]:
        """Return every document, or fail on the first file that is not a valid one.

        Anything that writes, links or cites needs the whole bundle and uses this.
        """
        documents: list[OkfDocument] = []
        folded_paths: dict[str, str] = {}
        for path in self._document_paths():
            document = parse_document(path, self.root)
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
        for path in sorted(self._document_paths()):
            relative = path.relative_to(self.root).as_posix()
            try:
                document = parse_document(path, self.root)
            except InvalidDocumentError as error:
                skipped.append(SkippedDocument(relative, error.problem))
                continue
            folded = document.concept_id.casefold()
            if previous := folded_paths.get(folded):
                skipped.append(
                    SkippedDocument(relative, f"concept path differs only by case from {previous}")
                )
                continue
            folded_paths[folded] = document.concept_id
            documents[document.concept_id] = document
        for entry in skipped:
            _LOGGER.debug("left out %s: %s", entry.path, entry.reason)
        return ReadableBundle(dict(sorted(documents.items())), tuple(skipped))

    def _document_paths(self) -> Iterator[Path]:
        if not self.root.is_dir():
            raise OkfError(f"bundle root is not a directory: {self.root}")
        for path in self.root.rglob("*"):
            if (
                path.is_file()
                and path.suffix.casefold() == ".md"
                and path.name.casefold() not in RESERVED_NAMES
            ):
                yield path

    def get(self, concept_id: str) -> OkfDocument:
        concept_path(self.root, concept_id)
        try:
            return self.scan()[concept_id]
        except KeyError as exc:
            raise OkfError(f"concept not found: {concept_id}") from exc

    def list(self, directory: str = "") -> list[ConceptSummary]:
        parent = _concept_directory(directory)
        return [
            ConceptSummary.from_document(document)
            for document in self.scan().values()
            if PurePosixPath(document.concept_id).parent == parent
        ]


def _concept_directory(directory: str) -> PurePosixPath:
    if directory in {"", "."}:
        return PurePosixPath(".")
    path = PurePosixPath(directory)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != directory:
        raise OkfError(f"unsafe concept directory: {directory}")
    return path
