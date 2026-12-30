# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import stat
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType

from bundlewalker.cancellation import checkpoint
from bundlewalker.domain import OkfDocument
from bundlewalker.errors import OkfError, UsageError, WorkspaceBusyError
from bundlewalker.evidence import EvidenceView
from bundlewalker.okf.cache import DerivedCache, derived_limit
from bundlewalker.okf.current import current_target
from bundlewalker.okf.documents import parse_document
from bundlewalker.okf.repository import ConceptSummary, OkfRepository
from bundlewalker.okf.snapshot import Stamp, consistent_tree, read_snapshot
from bundlewalker.originals import consistent_originals
from bundlewalker.workspace import Workspace


@dataclass(frozen=True, slots=True)
class _Fields:
    key: str
    kind: str
    digest: str
    relative: str
    values: tuple[str, ...]

    @classmethod
    def of(cls, doc: OkfDocument) -> _Fields:
        values = (
            doc.metadata.title or "",
            doc.metadata.description or "",
            " ".join((*doc.metadata.tags, doc.concept_id)),
            doc.body,
        )
        return cls(
            doc.concept_id,
            doc.metadata.type,
            doc.digest,
            doc.concept_id + doc.path.suffix,
            tuple(" " + _normalize(text) + " " for text in values),
        )

    def cost(self) -> int:
        return 768 + sum(
            sys.getsizeof(text) for text in (*self.values, self.key, self.kind, self.relative)
        )


def _ranked(fields: Iterable[_Fields], query: str, kind: str | None) -> Iterator[_Fields]:
    tokens = query.split()
    word = f" {query} " if len(tokens) == 1 else None
    ranked: list[tuple[int, int, str, _Fields]] = []
    for index, item in enumerate(fields):
        if index % 64 == 0:
            checkpoint()
        if kind is not None and item.kind != kind:
            continue
        phrase = words = 0
        for weight, text in zip((16, 8, 4, 1), item.values, strict=True):
            if query in text:
                phrase += weight
                if word is not None and word in text:
                    words += weight
            # A whole-word hit requires a substring hit for a single token.
            if word is not None:
                continue
            if len(tokens) > 8:
                vocabulary = set(text.split())
                words += weight * sum(token in vocabulary for token in tokens)
            else:
                words += weight * sum(f" {token} " in text for token in tokens)
        if phrase or words:
            ranked.append((-phrase, -words, item.key, item))
    ranked.sort(key=lambda hit: hit[:3])
    for _, _, _, match in ranked:
        yield match


class LexicalRetriever:
    def __init__(self, repository: OkfRepository, workspace: Workspace | None = None) -> None:
        self.workspace = workspace
        self.repository = repository

    def search(
        self,
        query: str,
        concept_type: str | None,
        limit: int,
        *,
        current_only: bool = False,
        now: datetime | None = None,
    ) -> list[ConceptSummary]:
        _require_search_limit(limit)
        if not _normalize(query):
            return []
        with (
            consistent_originals(),
            read_snapshot(self.repository, now or datetime.now(UTC)) as snapshot,
        ):
            docs = snapshot.documents
            return search_documents(
                docs.values(),
                query,
                concept_type,
                limit,
                current_only=current_only,
                view=EvidenceView(
                    snapshot.root,
                    docs,
                    snapshot.now,
                    self.workspace,
                    inventory=snapshot.inventory(),
                )
                if current_only
                else None,
            )


def search_documents(
    documents: Iterable[OkfDocument],
    query: str,
    concept_type: str | None,
    limit: int,
    *,
    current_only: bool = False,
    view: EvidenceView | None = None,
    eligible: Callable[[str], bool] | None = None,
) -> list[ConceptSummary]:
    """Rank ``documents`` against ``query`` and return the best ``limit`` of them."""
    from itertools import islice

    _require_search_limit(limit)
    return [
        ConceptSummary.from_document(doc)
        for doc in islice(
            ranked_documents(
                documents,
                query,
                concept_type,
                current_only=current_only,
                view=view,
                eligible=eligible,
            ),
            limit,
        )
    ]


def ranked_documents(
    documents: Iterable[OkfDocument],
    query: str,
    concept_type: str | None,
    *,
    current_only: bool = False,
    view: EvidenceView | None = None,
    eligible: Callable[[str], bool] | None = None,
) -> Iterator[OkfDocument]:
    """Yield distinct eligible destinations in lexical order before any caller's cap."""
    normalized_query = _normalize(query)
    if not normalized_query:
        return

    if current_only and view is None:
        raise UsageError("current search requires the bundle inventory")
    by_key = {doc.concept_id: doc for doc in documents}
    fields = (_Fields.of(doc) for doc in by_key.values())
    # Order the original matches first. A deprecated match passes its rank to its
    # successor. Check each distinct destination at most once, even when denied.
    seen: set[str] = set()
    matches = _ranked(fields, normalized_query, None if current_only else concept_type)
    for index, match in enumerate(matches):
        if index % 64 == 0:
            checkpoint()
        key = match.key
        document = by_key[key]
        if current_only and view is not None:
            actual = current_target(
                key, documents=view.docs, bundle=view.bundle, inventory=view.inventory
            )
            if actual is None:
                continue
            document = view.docs[actual]
        key = document.concept_id
        if key in seen:
            continue
        seen.add(key)
        if concept_type is not None and document.metadata.type != concept_type:
            continue
        if eligible and not eligible(key):
            continue
        if current_only and view is not None and view.check(key).reason:
            continue
        yield document


def _require_search_limit(limit: int) -> None:
    if not 1 <= limit <= 10:
        raise UsageError("search limit must be between 1 and 10")


def _normalize(value: str) -> str:
    return " ".join(value.casefold().split())


@dataclass(frozen=True, slots=True)
class _Index:
    revisions: Mapping[str, Stamp | None]
    fields: Mapping[str, _Fields]

    def cost(self) -> int:
        return (
            1024
            + sum(512 + sys.getsizeof(name) for name in self.revisions)
            + sum(item.cost() for item in self.fields.values())
        )

    def reconcile(self, root: Path, revisions: dict[str, Stamp | None]) -> _Index | None:
        if self.revisions == revisions:
            return self
        # A membership change or directory replacement can change which spelling
        # wins a collision. Re-run discovery instead of trying to infer the winner.
        if self.revisions.keys() != revisions.keys():
            return None
        updated = dict(self.fields)
        for name, info in revisions.items():
            if self.revisions[name] == info:
                continue
            if name not in updated or not info or not stat.S_ISREG(info[2]):
                return None
            checkpoint()
            updated[name] = _Fields.of(parse_document(root / name, root))
        return _Index(MappingProxyType(revisions), MappingProxyType(updated))


_INDEXES = DerivedCache[Path, _Index]()


def _reconcile(root: Path, revisions: dict[str, Stamp | None]) -> tuple[_Index | None, bool]:
    try:
        index = _INDEXES.get(root)
        if isinstance(index, _Index):
            current = index.reconcile(root, revisions)
            return current, current is not index
    except (MemoryError, OkfError, OSError, ValueError):
        return None, False
    return None, True


def _fits(revisions: Mapping[str, Stamp | None]) -> bool:
    # Avoid constructing a second copy of oversized bodies or following links
    # whose targets could change without changing this directory's inventory.
    remaining = derived_limit()
    for name, info in revisions.items():
        if info is None or stat.S_ISLNK(info[2]):
            return False
        remaining -= 512
        if name.casefold().endswith(".md"):
            remaining -= info[3]
        if remaining < 0:
            return False
    return True


def search_readable(
    repository: OkfRepository, query: str, concept_type: str | None, limit: int
) -> list[ConceptSummary]:
    """Accelerate only unrestricted discovery. Never cache returned or authorized pages."""
    _require_search_limit(limit)
    normalized = _normalize(query)
    if not normalized:
        return []
    root = repository.root
    with consistent_tree(root) as revisions:
        index, publish = _reconcile(root, revisions)
        if index is None:
            bundle = repository.scan_readable()
            documents = bundle.documents.values()
            if not publish or bundle.skipped or not _fits(revisions):
                return search_documents(documents, query, concept_type, limit)
            fields: dict[str, _Fields] = {}
            for doc in documents:
                checkpoint()
                item = _Fields.of(doc)
                fields[item.relative] = item
            index = _Index(MappingProxyType(revisions), MappingProxyType(fields))

        results: list[ConceptSummary] = []
        for hit in _ranked(index.fields.values(), normalized, concept_type):
            # File stamps select candidates only. A matching hit must still come
            # from the exact contained revision and be readable by this process.
            try:
                doc = parse_document(root / hit.relative, root)
            except OkfError as exc:
                raise WorkspaceBusyError("workspace changed during search") from exc
            if doc.digest != hit.digest or doc.concept_id != hit.key:
                raise WorkspaceBusyError("workspace changed during search")
            results.append(ConceptSummary.from_document(doc))
            if len(results) == limit:
                break

    if publish:
        # Publish only complete projections after the closing revision check.
        checkpoint()
        with suppress(MemoryError, OSError, ValueError):
            _INDEXES.put(root, index, index.cost())
    return results
