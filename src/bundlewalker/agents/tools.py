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
from bundlewalker.errors import OkfError, UsageError, WorkspaceBusyError
from bundlewalker.evidence import EvidenceView, ResolvedCitation
from bundlewalker.okf.documents import document_links
from bundlewalker.okf.graph import path_fields
from bundlewalker.okf.repository import ConceptSummary, directory_listing
from bundlewalker.okf.signals import document_signals
from bundlewalker.okf.snapshot import read_snapshot
from bundlewalker.originals import consistent_originals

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
    offset: int
    next_offset: int | None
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
        with (
            consistent_originals(),
            read_snapshot(ctx.deps.repository, ctx.deps.instant()) as snapshot,
        ):
            docs = snapshot.documents
            listing = directory_listing(docs.values(), path)
            concepts = listing.concepts
            if ctx.deps.current_only:
                view = EvidenceView(
                    snapshot.root,
                    docs,
                    snapshot.now,
                    ctx.deps.retriever.workspace,
                    inventory=snapshot.inventory(),
                )
                actuals = dict.fromkeys(view.current_match(s.concept_id) for s in concepts)
                concepts = tuple(ConceptSummary.from_document(docs[k]) for k in actuals if k)
    except (OkfError, WorkspaceBusyError) as exc:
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
            ctx.deps.retriever.search(
                query, type, bounded_limit, current_only=True, now=ctx.deps.instant()
            )
            if ctx.deps.current_only
            else ctx.deps.retriever.search(query, type, bounded_limit)
        )
    except (OkfError, UsageError, WorkspaceBusyError) as exc:
        return _tool_error(exc)
    return [_summary_entry(summary) for summary in summaries]


def read_concept(
    ctx: RunContext[AgentDependencies],
    concept_id: str,
    offset: int = 0,
    revision: str | None = None,
) -> ConceptReadResult:
    """Read one safe wiki concept, capped at 64,000 body characters.

    Binary values in permissive metadata extras become URL-safe Base64 text. Non-finite
    floats become stable strings, and unordered sets become canonically sorted arrays.

    Args:
        ctx: The current agent run context.
        concept_id: A wiki-relative concept ID without ``.md``, absolute paths, or traversal.
        offset: Zero-based character position. Follow next_offset until the whole page is read.
        revision: The first result's digest, required for continuations. Only complete reads
            may be cited.
    """
    try:
        now = ctx.deps.instant()
        support: frozenset[tuple[str, str]] = frozenset()
        resolutions: frozenset[ResolvedCitation] = frozenset()
        if ctx.deps.current_only:
            with consistent_originals(), read_snapshot(ctx.deps.repository, now) as snapshot:
                view = EvidenceView(
                    snapshot.root,
                    snapshot.documents,
                    now,
                    ctx.deps.retriever.workspace,
                    inventory=snapshot.inventory(),
                )
                actual, decision = view.resolve_current(concept_id)
                if actual is None:
                    return ToolError(error="no current concept")
                document = snapshot.documents[actual]
                support = decision.revisions
                resolutions = decision.resolutions
        else:
            document = ctx.deps.repository.get(concept_id)
    except (OkfError, WorkspaceBusyError) as exc:
        return _tool_error(exc)

    try:
        key = document.concept_id
        if type(offset) is not int or offset < 0 or (offset and offset >= len(document.body)):
            return ToolError(error="invalid read offset")
        if (revision is not None and revision != document.digest) or (
            offset and (key, revision) not in ctx.deps.read_revisions
        ):
            return ToolError(error="continuation requires the original read digest")
        body = document.body[offset : offset + _MAX_BODY_CHARACTERS]
        end = offset + len(body)
        signals = document_signals(document, now=now)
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
            truncated=len(document.body) > end,
            offset=offset,
            next_offset=end if end < len(document.body) else None,
        )
        json.dumps(result, ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return ToolError(error=f"concept could not be serialized: {concept_id}")

    ctx.deps.record(key, document.digest, offset, end, len(document.body))
    ctx.deps.supporting_revisions.update(support)
    ctx.deps.resolutions.update(resolutions)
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


def _tool_error(exc: OkfError | UsageError | WorkspaceBusyError) -> ToolError:
    if isinstance(exc, WorkspaceBusyError):
        return ToolError(error="Workspace changed. Retry the read.")
    return ToolError(error=str(exc))
