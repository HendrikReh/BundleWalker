# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""The tools of an agent: what a model may read in the wiki. It can write nothing.

The model library reads the signature of a tool, so this module imports it. Import this module
where an agent is built, not where a command starts: see ``bundlewalker.agents.runtime``.
"""

from __future__ import annotations

import json
from typing import Any, Literal, TypedDict

from pydantic_ai import RunContext

from bundlewalker.agents.common import AgentDependencies, metadata_for_agent
from bundlewalker.errors import OkfError, UsageError
from bundlewalker.okf.bundle import read_bundle_info
from bundlewalker.okf.current import current_target
from bundlewalker.okf.documents import document_links
from bundlewalker.okf.fields import normalize_fields
from bundlewalker.okf.graph import path_fields
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.repository import ConceptSummary
from bundlewalker.okf.signals import evaluate

_MAX_LIST_ENTRIES = 50
_MAX_SEARCH_RESULTS = 10
_MAX_BODY_CHARACTERS = 64_000


class DirectoryEntry(TypedDict):
    kind: Literal["directory"]
    path: str


class ConceptEntry(TypedDict):
    kind: Literal["concept"]
    concept_id: str
    type: str
    title: str | None
    description: str | None
    tags: list[str]


class ToolError(TypedDict):
    error: str


class ReadResult(TypedDict):
    concept_id: str
    metadata: dict[str, Any]
    body: str
    links: list[str]
    digest: str
    truncated: bool
    structured_references: list[tuple[str, str]]
    signals: dict[str, str]


type ListResult = list[DirectoryEntry | ConceptEntry] | ToolError
type SearchResult = list[ConceptEntry] | ToolError
type ConceptReadResult = ReadResult | ToolError


def list_concepts(
    ctx: RunContext[AgentDependencies],
    path: str = "",
) -> ListResult:
    """List at most 50 immediate wiki entries below a safe relative directory.

    Args:
        ctx: The current agent run context.
        path: A wiki-relative directory without an absolute path or ``..`` traversal.
    """
    try:
        listing = ctx.deps.repository.children(path)
        concepts = listing.concepts
        if ctx.deps.current_only:
            docs = ctx.deps.repository.scan()
            bundle = read_bundle_info(ctx.deps.repository.root)
            inventory = Inventory.for_concepts(ctx.deps.repository.root, docs)
            actuals = dict.fromkeys(
                current_target(s.concept_id, documents=docs, bundle=bundle, inventory=inventory)
                for s in concepts
            )
            concepts = tuple(ConceptSummary.from_document(docs[k]) for k in actuals if k)
    except OkfError as exc:
        return _tool_error(exc)

    entries: list[DirectoryEntry | ConceptEntry] = [
        DirectoryEntry(kind="directory", path=directory) for directory in listing.directories
    ]
    entries.extend(_summary_entry(summary) for summary in concepts)
    return entries[:_MAX_LIST_ENTRIES]


def search_concepts(
    ctx: RunContext[AgentDependencies],
    query: str,
    type: str | None = None,
    limit: int = _MAX_SEARCH_RESULTS,
) -> SearchResult:
    """Search wiki metadata and return at most ten ranked concept summaries.

    Args:
        ctx: The current agent run context.
        query: Text to match against concept metadata and bodies.
        type: An optional exact OKF concept type filter.
        limit: Requested result count; values above ten are capped at ten.
    """
    if limit < 1:
        return ToolError(error="search limit must be at least 1")
    bounded_limit = min(limit, _MAX_SEARCH_RESULTS)
    try:
        summaries = (
            ctx.deps.retriever.search(query, type, bounded_limit, current_only=True)
            if ctx.deps.current_only
            else ctx.deps.retriever.search(query, type, bounded_limit)
        )
    except (OkfError, UsageError) as exc:
        return _tool_error(exc)
    return [_summary_entry(summary) for summary in summaries]


def read_concept(
    ctx: RunContext[AgentDependencies],
    concept_id: str,
) -> ConceptReadResult:
    """Read one safe wiki concept, capped at 64,000 body characters.

    Binary values in permissive metadata extras become URL-safe Base64 text. Non-finite
    floats become stable strings, and unordered sets become canonically sorted arrays.

    Args:
        ctx: The current agent run context.
        concept_id: A wiki-relative concept ID without ``.md``, absolute paths, or traversal.
    """
    try:
        document = ctx.deps.repository.get(concept_id)
        if ctx.deps.current_only:
            docs = ctx.deps.repository.scan()
            actual = current_target(
                concept_id,
                documents=docs,
                bundle=read_bundle_info(ctx.deps.repository.root),
                inventory=Inventory.for_concepts(ctx.deps.repository.root, docs),
            )
            if not actual:
                return ToolError(error="no current concept")
            document = docs[actual]
    except OkfError as exc:
        return _tool_error(exc)

    try:
        body = document.body[:_MAX_BODY_CHARACTERS]
        signals = evaluate(
            normalize_fields(document.metadata.model_extra or {}), now=ctx.deps.as_of
        )
        result = ReadResult(
            structured_references=[
                (field, path[:4096]) for field, path in list(path_fields(document))[:100]
            ],
            signals={
                "trust": signals.trust,
                "status": signals.status,
                "freshness": signals.freshness,
            },
            concept_id=document.concept_id,
            metadata=metadata_for_agent(document.metadata),
            body=body,
            links=list(document_links(document)),
            digest=document.digest,
            truncated=len(document.body) > len(body),
        )
        json.dumps(result, ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return ToolError(error=f"concept could not be serialized: {concept_id}")

    ctx.deps.read_ids.add(document.concept_id)
    return result


read_tools = (list_concepts, search_concepts, read_concept)


def _summary_entry(summary: ConceptSummary) -> ConceptEntry:
    return ConceptEntry(
        kind="concept",
        concept_id=summary.concept_id,
        type=summary.type,
        title=summary.title,
        description=summary.description,
        tags=list(summary.tags),
    )


def _tool_error(exc: OkfError | UsageError) -> ToolError:
    return ToolError(error=str(exc))
