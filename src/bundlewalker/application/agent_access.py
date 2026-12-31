# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Offline agent reads, evaluated against a single set of documents per request."""

from collections.abc import Callable
from dataclasses import replace
from typing import Literal

from pydantic import BaseModel, ConfigDict

from bundlewalker.application.access import Access, ProviderGrants
from bundlewalker.application.contracts import ConceptPage, ConceptSummaryResult
from bundlewalker.application.errors import ApplicationError, ApplicationErrorCode, public_errors
from bundlewalker.application.facade import WorkspaceApplication
from bundlewalker.application.knowledge import (
    concept_summary,
    cursor_start,
    encode_cursor,
    validate_public_concept_id,
)
from bundlewalker.coordination import off_event_loop
from bundlewalker.evidence import Decision, EvidencePath, EvidenceView
from bundlewalker.okf.editing import authenticated_text
from bundlewalker.okf.provenance import format_timestamp
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.snapshot import Snapshot, read_snapshot
from bundlewalker.originals import consistent_originals
from bundlewalker.retrieval import search_documents
from bundlewalker.transactions import TransactionDiagnosticStatus, inspect_transaction_state
from bundlewalker.workflows.context import validate_repository_path
from bundlewalker.workspace import AgentPolicy, Workspace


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


class _Snapshot(EvidenceView):
    def __init__(
        self,
        workspace: Workspace,
        policy: AgentPolicy,
        snapshot: Snapshot,
        *,
        current: bool = False,
        browse: bool = False,
    ):
        root = workspace.wiki_dir
        super().__init__(
            root,
            snapshot.documents,
            snapshot.now,
            workspace,
            inventory=snapshot.inventory(),
            lookup=snapshot.lookup,
        )
        self.policy = policy
        self.current = current
        self.browse = browse
        self._hits: dict[str, Decision] = {}

    def eligible(self, key: str) -> Decision:
        decision = self.check(key, self.policy, current=self.current)
        # Ordinary browsing may show the page itself even when no trustworthy
        # evidence trace can be returned. Keep the root lifecycle restriction.
        if (
            self.browse
            and not self.current
            and decision.reason
            and key in self.signals
            and self.signals[key].status in ("stable", "draft")
        ):
            return Decision()
        return decision

    def result(
        self, keys: list[str], *, read: bool = False, reasons: set[str] | None = None
    ) -> AgentResult:
        hits: list[AgentHit] = []
        denied = set(reasons or ())
        evidence: tuple[EvidencePath, ...] = ()
        markdown = None
        for key in keys:
            decision = self._hits.get(key) or self.eligible(key)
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
        reasons: set[str] = set()

        def allowed(key: str) -> bool:
            decision = self.eligible(key)
            if decision.reason:
                reasons.add(decision.reason)
                return False
            self._hits[key] = decision
            return True

        # Default Current discovery can inherit a retired match's rank.
        # Direct reads and stricter policies never redirect a denied page.
        hits = search_documents(
            self.docs.values(),
            query,
            kind,
            limit,
            current_only=self.current and self.browse,
            view=self,
            eligible=allowed,
        )
        return self.result([hit.concept_id for hit in hits], reasons=reasons if not hits else None)

    def page(self, cursor: str | None) -> ConceptPage:
        keys = sorted(self.docs)
        selected: list[ConceptSummaryResult] = []
        for key in keys[cursor_start(keys, cursor) :]:
            if self.eligible(key).reason is None:
                if len(selected) == 100:
                    return ConceptPage(
                        items=tuple(selected), next_cursor=encode_cursor(selected[-1].concept_id)
                    )
                selected.append(concept_summary(self.docs[key]))
        return ConceptPage(items=tuple(selected), next_cursor=None)


class AgentReader:
    """A policy can only be strengthened by an individual read request."""

    def __init__(self, app: WorkspaceApplication, policy: AgentPolicy, *, browse: bool = False):
        self.browse = browse
        self.app = app
        self.policy = policy

    async def _read[T](
        self,
        read: Callable[[_Snapshot], T],
        *,
        verified_only: bool = False,
        current_only: bool = False,
        point: bool = False,
    ) -> T:
        policy = self.policy
        if verified_only:
            policy = replace(policy, allow_unverified=False, require_human_verification=True)
        if current_only:
            policy = replace(policy, allow_drafts=False)
        workspace, clock = self.app.workspace, self.app.dependencies.clock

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
            repository = OkfRepository(workspace.wiki_dir)
            with (
                consistent_originals(),
                read_snapshot(repository, clock(), readable=True, point=point) as snapshot,
            ):
                result = read(
                    _Snapshot(
                        workspace,
                        policy,
                        snapshot,
                        current=current_only,
                        browse=self.browse and not verified_only,
                    )
                )
            if identity() != before:
                raise ApplicationError(
                    ApplicationErrorCode.WORKSPACE_ERROR, "Workspace changed during read."
                )
            return result

        with public_errors(
            "Cannot inspect agent evidence.", causes=(OSError, ValueError, RecursionError)
        ):
            return await off_event_loop(workspace, checked)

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
        return await self._read(lambda s: s.result([key], read=True), point=True)


def _reader(
    application: WorkspaceApplication, read_only: bool, trusted: bool
) -> AgentReader | None:
    policy = application.workspace.config.agent_policy
    if trusted:
        policy = AgentPolicy()
    elif read_only and policy is None:
        policy = AgentPolicy(
            require_human_verification=False,
            require_freshness=False,
            allow_drafts=True,
            allow_unverified=True,
            require_source_evidence=False,
        )
        return AgentReader(application, policy, browse=True)
    return AgentReader(application, policy) if policy is not None else None


def resolve_access(
    application: WorkspaceApplication,
    read_only: bool,
    trusted: bool,
    prepare: bool,
    full_access: bool,
    grants: ProviderGrants | None,
) -> tuple[AgentReader | None, Access]:
    if sum((read_only or trusted, prepare, full_access)) > 1:
        raise ValueError("Choose only one MCP role.")
    if grants is not None and not (prepare or full_access):
        raise ValueError("Model grants require --prepare or --full-access.")
    reader = _reader(application, read_only, trusted)
    if reader:
        access = Access("reader")
    elif prepare or full_access:
        access = Access("prepare" if prepare else "full", grants or ProviderGrants())
    else:
        access = Access("legacy")
    return reader, access
