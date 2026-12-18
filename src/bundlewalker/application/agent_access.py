# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Offline agent reads, evaluated against a single set of documents per request."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from bundlewalker.application.contracts import ConceptPage, ConceptSummaryResult
from bundlewalker.application.errors import ApplicationError, ApplicationErrorCode, translate_error
from bundlewalker.application.explorer import original
from bundlewalker.application.facade import (
    WorkspaceApplication,
    concept_summary,
    cursor_start,
    encode_cursor,
    validate_public_concept_id,
)
from bundlewalker.coordination import off_event_loop
from bundlewalker.domain import OkfDocument
from bundlewalker.errors import BundleWalkerError
from bundlewalker.okf.attribution import Binding, read_attribution
from bundlewalker.okf.bundle import read_bundle_info
from bundlewalker.okf.citations import parse_references, read_citations
from bundlewalker.okf.editing import authenticated_text
from bundlewalker.okf.provenance import format_timestamp
from bundlewalker.okf.references import Inventory, resolve_reference
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.signals import Signals, document_signals
from bundlewalker.retrieval import search_documents
from bundlewalker.transactions import TransactionDiagnosticStatus, inspect_transaction_state
from bundlewalker.workflows.context import validate_repository_path
from bundlewalker.workspace import AgentPolicy, Workspace

_MAX_DEPTH = 16
_MAX_EDGES = 64


class EvidencePath(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: tuple[str, ...]
    revisions: tuple[str, ...]
    source_sha256: str
    start_line: int | None
    end_line: int | None


class AgentHit(ConceptSummaryResult):
    digest: str
    status: str
    trust: str
    bound: bool
    freshness: str


class AgentResult(BaseModel):
    """No rejected page text, names, private paths or raw bytes leave the reader."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["ok", "insufficient_evidence"]
    as_of: str
    policy: AgentPolicy
    items: tuple[AgentHit, ...]
    reasons: tuple[str, ...]
    markdown: str | None = None
    evidence: tuple[EvidencePath, ...] = ()


def _rejection(signals: Signals, policy: AgentPolicy) -> str | None:
    if signals.status != "stable" and not (policy.allow_drafts and signals.status == "draft"):
        return "not_stable"
    if not policy.allow_unverified and not signals.bound:
        return "unverified" if signals.trust == "unverified" else "unbound_verification"
    if policy.require_human_verification and signals.trust != "human-reviewed":
        return "human_verification_required"
    if policy.require_freshness and signals.freshness != "fresh":
        return "stale" if signals.freshness == "stale" else "missing_or_invalid_deadline"
    return None


def _citations(doc: OkfDocument) -> tuple[tuple[Binding, str], ...] | None:
    """Only citations attached to claims can confer evidence. Never follow arbitrary links."""
    attribution = read_attribution(doc)
    if attribution.issues or attribution.style == "mixed":
        return None
    if attribution.style == "footnote":
        return tuple((b, "sources.resource") for b in dict.fromkeys(attribution.bindings))
    layout = read_citations(doc.body)
    references, errors = parse_references(layout.references)
    numbers = {ref.number for ref in references}
    markers = layout.claim_markers(numbers)
    if (
        errors
        or markers.problem
        or len(numbers) != len(references)
        or set(markers.numbers) != numbers
    ):
        return None
    return tuple(
        (Binding(str(r.number), r.target, r.start_line, r.end_line), "citation") for r in references
    )


@dataclass(frozen=True)
class _Decision:
    reason: str | None = None
    evidence: tuple[EvidencePath, ...] = ()


class _Snapshot:
    """Check all branches of a bounded citation tree without redirecting superseded evidence."""

    def __init__(self, workspace: Workspace, policy: AgentPolicy, now: datetime):
        self.workspace = workspace
        self.policy = policy
        self.now = now
        root = workspace.wiki_dir
        self.docs = OkfRepository(root).scan_readable().documents
        self.bundle = read_bundle_info(root)
        self.inventory = Inventory.for_concepts(root, self.docs)
        self.signals: dict[str, Signals] = {}
        self.originals: dict[str, tuple[str, int] | None] = {}

    def _source(
        self,
        doc: OkfDocument,
        path: tuple[str, ...],
        span: Binding | None,
        paths: list[EvidencePath],
    ) -> str | None:
        name = doc.concept_id
        if name not in self.originals:
            try:
                content, checksum = original(self.workspace, name, doc.digest)
                self.originals[name] = (checksum, len(content.splitlines()))
            except ApplicationError:
                self.originals[name] = None
        original_info = self.originals[name]
        if original_info is None:
            return "source_integrity"
        digest, count = original_info
        if span and span.end is not None and span.end > count:
            return "invalid_span"
        paths.append(
            EvidencePath(
                path=path,
                revisions=tuple(self.docs[k].digest for k in path),
                source_sha256=digest,
                start_line=span.start if span else None,
                end_line=span.end if span else None,
            )
        )
        return None

    def check(self, key: str, *, trace: bool = False) -> _Decision:
        paths: list[EvidencePath] = []
        budget = _MAX_EDGES

        def visit(name: str, seen: tuple[str, ...], span: Binding | None = None) -> str | None:
            nonlocal budget
            budget -= 1
            if name in seen or len(seen) >= _MAX_DEPTH or budget < 0:
                return "cycle_or_limit"
            doc = self.docs.get(name)
            if doc is None:
                return "unavailable"
            if name not in self.signals:
                self.signals[name] = document_signals(doc, now=self.now)
            if reason := _rejection(self.signals[name], self.policy):
                return reason
            if not (trace or self.policy.require_source_evidence):
                return None
            path = (*seen, name)
            if doc.metadata.type == "Source":
                return self._source(doc, path, span, paths)
            if span and span.start is not None:
                return "invalid_span"
            citations = _citations(doc)
            if not citations:
                return "no_source_evidence" if citations == () else "invalid_citations"
            for link, field in citations:
                target = resolve_reference(
                    link.resource,
                    owner=name + ".md",
                    field=field,
                    bundle=self.bundle,
                    inventory=self.inventory,
                )
                if target.kind != "concept" or target.target is None:
                    return "unresolved_citation"
                if reason := visit(target.target.removesuffix(".md"), path, link):
                    return reason
            return None

        reason = visit(key, ())
        if reason and trace and not self.policy.require_source_evidence and key in self.signals:
            paths.clear()
            reason = _rejection(self.signals[key], self.policy)
        return _Decision(reason, tuple(paths) if not reason else ())

    def result(
        self, keys: list[str], *, read: bool = False, reasons: set[str] | None = None
    ) -> AgentResult:
        hits: list[AgentHit] = []
        denied = set(reasons or ())
        evidence: tuple[EvidencePath, ...] = ()
        markdown = None
        for key in keys:
            decision = self.check(key, trace=read)
            if decision.reason:
                denied.add(decision.reason)
                continue
            doc = self.docs[key]
            signals = self.signals[key]
            hits.append(
                AgentHit(
                    **concept_summary(doc).model_dump(),
                    digest=doc.digest,
                    status=signals.status,
                    trust=signals.trust,
                    bound=signals.bound,
                    freshness=signals.freshness,
                )
            )
            if read:
                evidence = decision.evidence
                markdown = authenticated_text(doc)
        return AgentResult(
            status="ok" if hits else "insufficient_evidence",
            policy=self.policy,
            as_of=format_timestamp(self.now),
            items=tuple(hits),
            evidence=evidence,
            markdown=markdown,
            reasons=tuple(sorted(denied)) if hits or denied else ("no_match",),
        )

    def search(self, query: str, kind: str | None, limit: int) -> AgentResult:
        # Filter before the result cap so higher-scoring rejected hits cannot hide eligible ones.
        allowed: list[OkfDocument] = []
        reasons: set[str] = set()
        for key, doc in self.docs.items():
            if not search_documents([doc], query, kind, 1):
                continue
            decision = self.check(key)
            if decision.reason is None:
                allowed.append(doc)
            else:
                reasons.add(decision.reason)
        hits = search_documents(allowed, query, kind, limit)
        return self.result([hit.concept_id for hit in hits], reasons=reasons if not hits else None)

    def page(self, cursor: str | None) -> ConceptPage:
        keys = sorted(self.docs)
        selected: list[ConceptSummaryResult] = []
        for key in keys[cursor_start(keys, cursor) :]:
            if self.check(key).reason is None:
                if len(selected) == 100:
                    return ConceptPage(
                        items=tuple(selected), next_cursor=encode_cursor(selected[-1].concept_id)
                    )
                selected.append(concept_summary(self.docs[key]))
        return ConceptPage(items=tuple(selected), next_cursor=None)


class AgentReader:
    """A policy can only be strengthened by an individual read request."""

    def __init__(self, app: WorkspaceApplication, policy: AgentPolicy):
        self.app = app
        self.policy = policy

    async def _read[T](
        self,
        read: Callable[[_Snapshot], T],
        *,
        verified_only: bool = False,
        current_only: bool = False,
    ) -> T:
        policy = self.policy
        if verified_only:
            policy = replace(policy, allow_unverified=False, require_human_verification=True)
        if current_only:
            policy = replace(policy, allow_drafts=False)
        workspace = self.app.workspace

        def checked() -> T:
            def identity() -> tuple[int, int]:
                if inspect_transaction_state(workspace) not in (
                    TransactionDiagnosticStatus.CLEAN,
                    TransactionDiagnosticStatus.PENDING,
                ):
                    raise ApplicationError(
                        ApplicationErrorCode.WORKSPACE_ERROR, "Workspace busy or recovery required."
                    )
                validate_repository_path(workspace)
                stat = workspace.wiki_dir.stat()
                return stat.st_dev, stat.st_ino

            # A reader never creates a lock file, writes journals or runs recovery.
            # Applying a review swaps the entire wiki. Reject an overlapping swap.
            before = identity()
            result = read(_Snapshot(workspace, policy, self.app.dependencies.clock()))
            if identity() != before:
                raise ApplicationError(
                    ApplicationErrorCode.WORKSPACE_ERROR, "Workspace changed during read."
                )
            return result

        try:
            return await off_event_loop(workspace, checked)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc
        except (OSError, ValueError, RecursionError) as exc:
            raise ApplicationError(
                ApplicationErrorCode.OKF_ERROR, "Cannot inspect agent evidence."
            ) from exc

    async def page(self, cursor: str | None) -> ConceptPage:
        return await self._read(lambda s: s.page(cursor))

    async def search(
        self, query: str, kind: str | None, limit: int, *, current_only: bool, verified_only: bool
    ) -> AgentResult:
        if not query.strip():
            raise ApplicationError(ApplicationErrorCode.INVALID_INPUT, "Empty query.")
        return await self._read(
            lambda s: s.search(query, kind, limit),
            current_only=current_only,
            verified_only=verified_only,
        )

    async def evidence(self, keys: list[str]) -> AgentResult:
        for key in keys:
            validate_public_concept_id(key)
        return await self._read(lambda s: s.result(list(dict.fromkeys(keys))))

    async def read(self, key: str) -> AgentResult:
        validate_public_concept_id(key)
        return await self._read(lambda s: s.result([key], read=True))
