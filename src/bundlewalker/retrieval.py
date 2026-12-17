# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from bundlewalker.domain import OkfDocument
from bundlewalker.errors import UsageError
from bundlewalker.okf.bundle import BundleInfo, read_bundle_info
from bundlewalker.okf.current import current_target
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.repository import ConceptSummary, OkfRepository

_FIELD_WEIGHTS = {
    "title": 16,
    "description": 8,
    "tags_path": 4,
    "body": 1,
}


@dataclass(frozen=True, slots=True)
class _Score:
    phrase: int
    tokens: int


class LexicalRetriever:
    def __init__(self, repository: OkfRepository) -> None:
        self.repository = repository

    def search(
        self,
        query: str,
        concept_type: str | None,
        limit: int,
        *,
        current_only: bool = False,
    ) -> list[ConceptSummary]:
        _require_search_limit(limit)
        if not _normalize(query):
            return []
        docs = self.repository.scan()
        return search_documents(
            docs.values(),
            query,
            concept_type,
            limit,
            current_only=current_only,
            inventory=Inventory.for_concepts(self.repository.root, docs) if current_only else None,
            bundle=read_bundle_info(self.repository.root) if current_only else None,
        )


def search_documents(
    documents: Iterable[OkfDocument],
    query: str,
    concept_type: str | None,
    limit: int,
    *,
    current_only: bool = False,
    bundle: BundleInfo | None = None,
    inventory: Inventory | None = None,
) -> list[ConceptSummary]:
    """Rank ``documents`` against ``query`` and return the best ``limit`` of them."""
    _require_search_limit(limit)
    normalized_query = _normalize(query)
    if not normalized_query:
        return []
    query_tokens = normalized_query.split()

    docs: dict[str, OkfDocument] = {}
    ranked: list[tuple[_Score, str, ConceptSummary]] = []
    for document in documents:
        if current_only:
            docs[document.concept_id] = document
        elif concept_type is not None and document.metadata.type != concept_type:
            continue
        score = _score_document(document, normalized_query, query_tokens)
        if score.phrase == 0 and score.tokens == 0:
            continue
        ranked.append((score, document.concept_id, ConceptSummary.from_document(document)))

    ranked.sort(key=lambda item: (-item[0].phrase, -item[0].tokens, item[1]))
    if not current_only:
        return [summary for _, _, summary in ranked[:limit]]
    if inventory is None:
        raise UsageError("current search requires the bundle inventory")
    results: dict[str, ConceptSummary] = {}
    for _, key, _ in ranked:
        actual = current_target(
            key, documents=docs, bundle=bundle or BundleInfo(), inventory=inventory
        )
        if actual and (concept_type is None or docs[actual].metadata.type == concept_type):
            results[actual] = ConceptSummary.from_document(docs[actual])
            if len(results) == limit:
                break
    return list(results.values())


def _require_search_limit(limit: int) -> None:
    if not 1 <= limit <= 10:
        raise UsageError("search limit must be between 1 and 10")


def _score_document(
    document: OkfDocument,
    query: str,
    query_tokens: list[str],
) -> _Score:
    fields = {
        "title": _normalize(document.metadata.title or ""),
        "description": _normalize(document.metadata.description or ""),
        "tags_path": _normalize(" ".join((*document.metadata.tags, document.concept_id))),
        "body": _normalize(document.body),
    }
    phrase_score = 0
    token_score = 0
    for field_name, text in fields.items():
        weight = _FIELD_WEIGHTS[field_name]
        if query in text:
            phrase_score += weight
        field_tokens = set(text.split())
        token_score += weight * sum(token in field_tokens for token in query_tokens)
    return _Score(phrase=phrase_score, tokens=token_score)


def _normalize(value: str) -> str:
    return " ".join(value.casefold().split())
