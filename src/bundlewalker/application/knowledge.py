# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Workspace knowledge queries, MCP paging and evidence presentation."""

import binascii
from base64 import b64decode, urlsafe_b64encode
from pathlib import PurePosixPath
from typing import NoReturn
from urllib.parse import quote

from bundlewalker.application import managed
from bundlewalker.application.contracts import (
    MAX_CONCEPT_PAGE_SIZE,
    MAX_SEARCH_CHARACTERS,
    ConceptContent,
    ConceptPage,
    ConceptSearchResult,
    ConceptSummaryResult,
    EvidenceItem,
    EvidenceResult,
    Relationship,
    RelationshipResult,
)
from bundlewalker.application.errors import (
    ApplicationError,
    ApplicationErrorCode,
    public_errors,
)
from bundlewalker.application.execution import WorkspaceContext
from bundlewalker.coordination import off_event_loop
from bundlewalker.domain import OkfDocument, is_concept_id
from bundlewalker.errors import ChangeSetError, WorkspaceBusyError
from bundlewalker.evidence import EvidenceView
from bundlewalker.okf.attribution import read_attribution
from bundlewalker.okf.bundle import read_bundle_info
from bundlewalker.okf.computations import computation_state
from bundlewalker.okf.current import current_target
from bundlewalker.okf.editing import authenticated_text
from bundlewalker.okf.graph import edges_for
from bundlewalker.okf.lint_evidence import verified_line_counts
from bundlewalker.okf.provenance import format_timestamp
from bundlewalker.okf.repository import ConceptSummary, OkfRepository, SkippedDocument
from bundlewalker.okf.snapshot import Snapshot
from bundlewalker.retrieval import search_documents, search_readable
from bundlewalker.transactions import recover_transactions
from bundlewalker.workspace import AgentPolicy

_INVALID_CONCEPT_ID_MESSAGE = "concept ID must be a normalized relative path"
_INVALID_CURSOR_MESSAGE = "concept cursor is invalid"


async def library(
    ctx: WorkspaceContext, selection: managed.Selection, limit: int, cursor: str | None
) -> ConceptPage:
    def read(snapshot: Snapshot) -> ConceptPage:
        items, token = managed.library(ctx.workspace, snapshot, selection, limit, cursor)
        return ConceptPage(items=tuple(concept_summary(doc) for doc in items), next_cursor=token)

    return await ctx.browse(
        read,
        unreadable="Cannot read Library.",
        point=not selection.model_dump(exclude_defaults=True),
    )


async def health(ctx: WorkspaceContext, cursor: str | None) -> managed.Health:
    def read() -> managed.Health:
        recover_transactions(ctx.workspace)
        return managed.health(ctx.workspace, ctx.dependencies.clock(), cursor)

    async with ctx.operation():
        return await ctx.run(read, unreadable="Cannot check workspace.")


async def neighborhood(
    ctx: WorkspaceContext, key: str, digest: str, view: managed.View
) -> managed.Neighborhood:
    validate_public_concept_id(key)
    return await ctx.browse(
        lambda snapshot: managed.neighborhood(snapshot, key, digest, view),
        unreadable="Cannot inspect linked pages.",
    )


async def list_concepts(
    ctx: WorkspaceContext,
    *,
    cursor: str | None = None,
    limit: int = MAX_CONCEPT_PAGE_SIZE,
) -> ConceptPage:
    if not 1 <= limit <= MAX_CONCEPT_PAGE_SIZE:
        raise ApplicationError(
            ApplicationErrorCode.INVALID_INPUT,
            f"concept page limit must be between 1 and {MAX_CONCEPT_PAGE_SIZE}",
        )

    def read(snapshot: Snapshot) -> ConceptPage:
        documents = snapshot.documents
        ordered_ids = sorted(documents)
        start = cursor_start(ordered_ids, cursor)
        selected = ordered_ids[start : start + limit]
        next_cursor = (
            encode_cursor(selected[-1]) if selected and start + limit < len(ordered_ids) else None
        )
        return ConceptPage(
            items=tuple(concept_summary(documents[concept_id]) for concept_id in selected),
            next_cursor=next_cursor,
        )

    return await ctx.browse(read)


async def relationships(ctx: WorkspaceContext, concept_id: str) -> RelationshipResult:
    validate_public_concept_id(concept_id)

    def read(snapshot: Snapshot) -> RelationshipResult:
        root = ctx.workspace.wiki_dir
        docs = snapshot.documents
        doc = docs.get(concept_id)
        if doc is None:
            raise ApplicationError(ApplicationErrorCode.CONCEPT_NOT_FOUND, "concept unavailable")
        bundle = read_bundle_info(root)
        inventory = snapshot.inventory()
        edges = edges_for(doc, bundle=bundle, inventory=inventory)
        attribution = read_attribution(doc)
        bindings = attribution.bindings if not attribution.issues else ()
        targets = {edge.target for edge in edges if edge.field == "sources.resource"}
        counts = (
            verified_line_counts(root, ctx.workspace, [docs[k] for k in targets])
            if any(b.end for b in bindings)
            else {}
        )
        result: dict[Relationship, None] = {}
        for edge in edges:
            if not is_concept_id(edge.target):
                continue
            target = docs[edge.target]
            matched = (
                [b for b in bindings if b.resource == edge.href]
                if edge.field == "sources.resource"
                else []
            )
            for item in matched or [None]:
                valid = item and item.end and counts.get(edge.target, 0) >= item.end
                result[
                    Relationship(
                        target=edge.target,
                        title=(target.metadata.title or edge.target)[:512],
                        field=edge.field,
                        href=edge.href if edge.field == "body" else None,
                        fragment=edge.fragment,
                        label=item.label if item else None,
                        start=item.start if item and valid else None,
                        end=item.end if item and valid else None,
                    )
                ] = None
                if len(result) >= 1000:
                    return RelationshipResult(digest=doc.digest, items=tuple(result))
        return RelationshipResult(digest=doc.digest, items=tuple(result))

    return await ctx.browse(read, unreadable="cannot inspect relationships")


def describe_evidence(view: EvidenceView, concept_ids: tuple[str, ...]) -> EvidenceResult:
    """Describe the exact documents and instant of a guarded read."""
    docs, now, bundle, inventory = view.docs, view.now, view.bundle, view.inventory
    result: list[EvidenceItem] = []
    for key in dict.fromkeys(concept_ids):
        doc = docs.get(key)
        if doc is None:
            raise ApplicationError(ApplicationErrorCode.CONCEPT_NOT_FOUND, "concept unavailable")
        signals = view.signals_for(key)
        current = view.check(key)
        trusted = view.check(key, AgentPolicy())
        binding = view.check(key, bind=True)
        successor = current_target(key, documents=docs, bundle=bundle, inventory=inventory)
        computation = computation_state(doc, bundle=bundle, inventory=inventory)
        result.append(
            EvidenceItem(
                support=binding.support,
                current_reason=current.reason,
                trusted_reason=trusted.reason,
                failure_path=current.failure_path or trusted.failure_path,
                warnings=current.warnings,
                expires=format_timestamp(current.expires) if current.expires else None,
                concept_id=key,
                digest=doc.digest,
                as_of=format_timestamp(now),
                trust=signals.trust,
                freshness=signals.freshness,
                status=signals.status,
                raw_status=signals.raw_status[:128] if signals.raw_status else None,
                current=signals.current,
                historical=signals.historical,
                computation=computation.state,
                successor=successor
                if successor != key and successor and is_concept_id(successor)
                else None,
            )
        )
    return EvidenceResult(items=tuple(result))


async def evidence(ctx: WorkspaceContext, concept_ids: tuple[str, ...]) -> EvidenceResult:
    if not 1 <= len(concept_ids) <= 100:
        raise ApplicationError(ApplicationErrorCode.INVALID_INPUT, "request 1 to 100 concepts")
    for key in concept_ids:
        validate_public_concept_id(key)

    def read(snapshot: Snapshot) -> EvidenceResult:
        now = snapshot.now
        root = ctx.workspace.wiki_dir
        docs = snapshot.documents
        bundle = read_bundle_info(root)
        inventory = snapshot.inventory()
        view = EvidenceView(root, docs, now, ctx.workspace, bundle=bundle, inventory=inventory)
        return describe_evidence(view, concept_ids)

    return await ctx.browse(read, unreadable="cannot inspect evidence")


async def read_concept(ctx: WorkspaceContext, concept_id: str) -> ConceptContent:
    validate_public_concept_id(concept_id)

    def read() -> ConceptContent:
        recover_transactions(ctx.workspace)
        document = OkfRepository(ctx.workspace.wiki_dir).find_readable(concept_id)
        if document is None:
            raise ApplicationError(
                ApplicationErrorCode.CONCEPT_NOT_FOUND,
                f"concept does not exist: {concept_id}",
            )
        if isinstance(document, SkippedDocument):
            raise ApplicationError(
                ApplicationErrorCode.OKF_ERROR,
                "concept is not a valid OKF document; run lint for the reason",
                detail=f"{document.reason}: {ctx.workspace.wiki_dir.joinpath(document.path)}",
            )
        summary = concept_summary(document)
        try:
            markdown = authenticated_text(document).replace("\r\n", "\n").replace("\r", "\n")
        except (ChangeSetError, FileNotFoundError) as exc:
            raise WorkspaceBusyError("concept changed during read") from exc
        return ConceptContent(
            **summary.model_dump(),
            markdown=markdown,
            digest=document.digest,
        )

    with public_errors("concept could not be read"):
        return await off_event_loop(ctx.workspace, read, single_page=True)


async def search_concepts(
    ctx: WorkspaceContext,
    query: str,
    *,
    concept_type: str | None = None,
    limit: int = 10,
    current_only: bool = False,
) -> ConceptSearchResult:
    if not query.strip() or len(query) > MAX_SEARCH_CHARACTERS:
        raise ApplicationError(
            ApplicationErrorCode.INVALID_INPUT,
            "search query must be non-empty and within the supported limit",
        )

    if not current_only:

        def unrestricted() -> ConceptSearchResult:
            recover_transactions(ctx.workspace)
            matches = search_readable(
                OkfRepository(ctx.workspace.wiki_dir), query, concept_type, limit
            )
            return ConceptSearchResult(
                items=tuple(_concept_summary_result(item) for item in matches)
            )

        return await ctx.run(unrestricted)

    def search(snapshot: Snapshot) -> ConceptSearchResult:
        matches = search_documents(
            snapshot.documents.values(),
            query,
            concept_type,
            limit,
            current_only=current_only,
            view=EvidenceView(
                ctx.workspace.wiki_dir,
                snapshot.documents,
                snapshot.now,
                ctx.workspace,
                inventory=snapshot.inventory(),
            ),
        )
        return ConceptSearchResult(items=tuple(_concept_summary_result(item) for item in matches))

    return await ctx.browse(search)


def concept_summary(document: OkfDocument) -> ConceptSummaryResult:
    return _concept_summary_result(ConceptSummary.from_document(document))


def _concept_summary_result(summary: ConceptSummary) -> ConceptSummaryResult:
    return ConceptSummaryResult(
        concept_id=summary.concept_id,
        type=summary.type,
        title=summary.title or PurePosixPath(summary.concept_id).name,
        description=summary.description or "",
        tags=summary.tags,
        resource_uri=f"bundlewalker://concept/{quote(summary.concept_id, safe='/')}",
    )


def encode_cursor(concept_id: str) -> str:
    return urlsafe_b64encode(concept_id.encode("utf-8")).decode("ascii").rstrip("=")


def cursor_start(ordered_ids: list[str], cursor: str | None) -> int:
    if cursor is None:
        return 0
    if not cursor:
        _raise_invalid_cursor()
    try:
        padding = "=" * (-len(cursor) % 4)
        concept_id = b64decode(cursor + padding, altchars=b"-_", validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError, binascii.Error):
        _raise_invalid_cursor()
    if encode_cursor(concept_id) != cursor:
        _raise_invalid_cursor()
    try:
        validate_public_concept_id(concept_id)
    except ApplicationError:
        _raise_invalid_cursor()
    for index, candidate in enumerate(ordered_ids):
        if candidate > concept_id:
            return index
    return len(ordered_ids)


def validate_public_concept_id(concept_id: str) -> None:
    if not is_concept_id(concept_id):
        raise ApplicationError(ApplicationErrorCode.INVALID_INPUT, _INVALID_CONCEPT_ID_MESSAGE)


def _raise_invalid_cursor() -> NoReturn:
    raise ApplicationError(ApplicationErrorCode.INVALID_INPUT, _INVALID_CURSOR_MESSAGE)
