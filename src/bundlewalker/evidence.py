# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""One request's evidence graph. Never substitute a successor for a cited revision."""

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType

import yaml
from pydantic import BaseModel, ConfigDict

from bundlewalker.domain import OkfDocument
from bundlewalker.errors import ChangeSetError
from bundlewalker.okf.attribution import Binding, attribution_for
from bundlewalker.okf.bundle import BundleInfo, read_bundle_info
from bundlewalker.okf.citations import numbers_match, parse_references, read_citations
from bundlewalker.okf.current import current_target
from bundlewalker.okf.fields import normalize_fields, parse_okf_instant
from bundlewalker.okf.references import Inventory, resolve_reference
from bundlewalker.okf.signals import (
    EVIDENCE_DIGEST,
    Signals,
    document_signals,
    evaluate,
    material_digest,
)
from bundlewalker.originals import checked_original
from bundlewalker.workspace import AgentPolicy, Workspace

_MAX_DEPTH = 16
_MAX_DOCUMENTS = 256
_MAX_EDGES = 1024
_MAX_BINDINGS = 100


class EvidencePath(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: tuple[str, ...]
    revisions: tuple[str, ...]
    source_sha256: str
    start_line: int | None
    end_line: int | None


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
    layout = read_citations(doc.body)
    references, errors = parse_references(layout.references)
    attribution = attribution_for(doc, layout, references)
    if attribution.issues or attribution.style == "mixed":
        return None
    numbers = [ref.number for ref in references]
    markers = layout.claim_markers(frozenset(numbers))
    if (
        errors
        or (layout.references.strip() and not references)
        or markers.problem
        or not numbers_match(markers.numbers, numbers)
    ):
        return None
    if attribution.style == "footnote":
        return tuple((b, "sources.resource") for b in dict.fromkeys(attribution.bindings))
    return tuple(
        (Binding(str(r.number), r.target, r.start_line, r.end_line), "citation") for r in references
    )


@dataclass(frozen=True, slots=True)
class ResolvedCitation:
    """A relative reference can change destination without either page changing."""

    owner: str
    field: str
    resource: str
    target: str


@dataclass(frozen=True, slots=True)
class Decision:
    reason: str | None = None
    revisions: frozenset[tuple[str, str]] = frozenset()
    evidence: tuple[EvidencePath, ...] = ()
    failure_path: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    expires: datetime | None = None
    support: str = "unknown"
    digest: str | None = None
    resolutions: frozenset[ResolvedCitation] = frozenset()


class _Denied(Exception):
    def __init__(self, reason: str, path: tuple[str, ...]):
        self.reason = reason
        self.path = path


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


type Edges = tuple[tuple[Binding, str], ...]


class EvidenceView:
    """Immutable document membership and clock, with request-local memoized facts."""

    def __init__(
        self,
        root: Path,
        docs: Mapping[str, OkfDocument],
        now: datetime,
        workspace: Workspace | None = None,
        *,
        bundle: BundleInfo | None = None,
        inventory: Inventory | None = None,
        lookup: Callable[[str], OkfDocument | None] | None = None,
    ):
        self._documents = dict(docs)
        self.docs = MappingProxyType(self._documents)
        self.lookup = lookup
        self.now = now
        self.workspace = workspace
        self.bundle = bundle or read_bundle_info(root)
        self.inventory = inventory or Inventory.for_concepts(root, docs)
        self.signals: dict[str, Signals] = {}
        self._facts: dict[str, tuple[tuple[Binding, str], ...] | None] = {}
        self._originals: dict[str, tuple[str, int] | None] = {}
        self._material: dict[str, str] = {}

    def document(self, key: str) -> OkfDocument | None:
        """Memoize a visited revision only for the lifetime of this read."""
        if key not in self.docs and self.lookup is not None:
            document = self.lookup(key)
            if document is not None:
                self._documents[key] = document
        return self.docs.get(key)

    def resolve_current(self, key: str) -> tuple[str | None, Decision]:
        """Resolve discovery hits only. Citation traversal always follows the declared ID."""
        target = current_target(
            key, documents=self.docs, bundle=self.bundle, inventory=self.inventory
        )
        if not target:
            return None, Decision("not_stable")
        decision = self.check(target)
        return (None if decision.reason else target), decision

    def current_match(self, key: str) -> str | None:
        return self.resolve_current(key)[0]

    def signals_for(self, key: str) -> Signals:
        if key not in self.signals:
            self.signals[key] = document_signals(self.docs[key], now=self.now)
        return self.signals[key]

    def bindings(self, doc: OkfDocument) -> Edges | None:
        if doc.concept_id not in self._facts:
            self._facts[doc.concept_id] = _citations(doc)
        return self._facts[doc.concept_id]

    def material(self, doc: OkfDocument) -> str:
        if doc.concept_id not in self._material:
            self._material[doc.concept_id] = material_digest(doc)
        return self._material[doc.concept_id]

    def original(self, doc: OkfDocument) -> tuple[str, int] | None:
        key = doc.concept_id
        if key not in self._originals:
            self._originals[key] = None
            if self.workspace:
                try:
                    content, checksum = checked_original(self.workspace, doc)
                    self._originals[key] = (checksum, len(content.splitlines()))
                except (OSError, ValueError):
                    pass
        return self._originals[key]

    def support(self, key: str, digest: str) -> str:
        fields = normalize_fields(self.docs[key].metadata.model_extra or {})
        known = False
        for event in fields.verified:
            if EVIDENCE_DIGEST not in event:
                continue
            check = evaluate(
                replace(fields, verified=(event,)), now=self.now, digest=self._material[key]
            )
            if check.bound and check.trust == "human-reviewed":
                known = True
                if event[EVIDENCE_DIGEST] == digest:
                    return "matched"
        return "changed" if known else "unknown"

    def check(
        self,
        key: str,
        policy: AgentPolicy | None = None,
        *,
        current: bool = True,
        bind: bool = False,
    ) -> Decision:
        """Current by default. Binding checks structure independently of deadlines and trust."""
        return _Traversal(self, policy, current, bind).run(key)


@dataclass(slots=True)
class CurrentChecks:
    """Accumulate the earliest deadline, then check it after all file guards close."""

    earliest: datetime | None = None
    _targets: dict[tuple[str, str, str], str] = field(
        default_factory=dict[tuple[str, str, str], str], init=False
    )

    def include(
        self, view: EvidenceView, keys: Iterable[str], expected: frozenset[ResolvedCitation]
    ) -> bool:
        missing = set(expected)
        for key in keys:
            decision = view.check(key)
            if decision.reason is not None:
                return False
            # A refresh may remove a whole branch. Only references present in
            # both graphs must still select the same page in the rendered wiki.
            for edge in decision.resolutions:
                reference = (edge.owner, edge.field, edge.resource)
                if self._targets.setdefault(reference, edge.target) != edge.target:
                    return False
            missing.difference_update(decision.resolutions)
            if decision.expires and (self.earliest is None or decision.expires < self.earliest):
                self.earliest = decision.expires
        # The exact read revisions bind the citation text. Also require its original
        # destination, even if a different eligible page now shadows a legacy path.
        return not missing

    def unexpired(self, clock: Callable[[], datetime] | None) -> bool:
        return self.earliest is None or clock is None or clock() < self.earliest


type Child = tuple[str, str, int | None, int | None, str]


class _Traversal:
    """A fresh budget per root. Paths use an active stack, independent of unique IDs."""

    def __init__(self, view: EvidenceView, policy: AgentPolicy | None, current: bool, bind: bool):
        self.view = view
        self.policy = policy
        self.current = current
        self.bind = bind
        self.paths: list[EvidencePath] = []
        self.warnings: set[str] = set()
        self.seen: set[str] = set()
        self.deadlines: list[datetime] = []
        self.edges = 0
        self.resolutions: set[ResolvedCitation] = set()
        self.support = "unknown"
        self.trust_failure: tuple[str, tuple[str, ...]] | None = None

    def run(self, key: str) -> Decision:
        try:
            digest = self.visit(key, ())
        except _Denied as failure:
            return Decision(failure.reason, failure_path=failure.path)
        except (ChangeSetError, OSError, ValueError, TypeError, RecursionError, yaml.YAMLError):
            return Decision("unavailable", failure_path=(key,))
        if self.trust_failure and self.policy and self.policy.require_human_verification:
            reason, path = self.trust_failure
            return Decision(reason, failure_path=path, support=self.support)
        return Decision(
            evidence=tuple(self.paths),
            warnings=tuple(sorted(self.warnings)),
            expires=min(self.deadlines, default=None),
            support=self.support,
            digest=digest or None,
            resolutions=frozenset(self.resolutions),
            revisions=frozenset((k, self.view.docs[k].digest) for k in self.seen),
        )

    def status(self, doc: OkfDocument, path: tuple[str, ...]) -> None:
        if self.bind:
            return
        signals = self.view.signals_for(doc.concept_id)
        deadline = parse_okf_instant((doc.metadata.model_extra or {}).get("stale_after"))
        if deadline:
            self.deadlines.append(deadline)
        if self.policy and (reason := _rejection(signals, self.policy)):
            raise _Denied(reason, path)
        if self.current:
            if signals.status != "stable":
                raise _Denied("not_stable", path)
            if signals.freshness in ("stale", "malformed"):
                raise _Denied(signals.freshness, path)
            if signals.freshness == "unknown":
                self.warnings.add("missing_deadline")

    def visit(self, name: str, parents: tuple[str, ...], span: Binding | None = None) -> str:
        path = (*parents, name)
        self.seen.add(name)
        if name in parents or len(path) > _MAX_DEPTH or len(self.seen) > _MAX_DOCUMENTS:
            raise _Denied("cycle_or_limit", path)
        doc = self.view.document(name)
        if doc is None:
            if parents and self.view.lookup is not None:
                raise _Denied("unresolved_citation", parents)
            raise _Denied("unavailable", path)
        self.status(doc, path)
        links = self.view.bindings(doc)
        if links is None:
            raise _Denied("invalid_citations", path)
        self.edges += len(links)
        if len(links) > _MAX_BINDINGS or self.edges > _MAX_EDGES:
            raise _Denied("cycle_or_limit", path)
        children: list[Child] = []
        checksum = None
        if doc.metadata.type == "Source":
            checksum = self.source(doc, path, links, span)
        else:
            if span and span.start is not None:
                raise _Denied("invalid_span", path)
            children = self.children(name, path, links)
        if self.bind or (self.policy and self.policy.require_human_verification):
            return self.binding(doc, path, children, checksum)
        return ""

    def source(
        self, doc: OkfDocument, path: tuple[str, ...], links: Edges, span: Binding | None
    ) -> str:
        original = self.view.original(doc)
        if original is None:
            raise _Denied("source_integrity", path)
        checksum, count = original
        for item, _ in links:
            if item.resource not in (doc.metadata.resource, f"/{doc.concept_id}.md"):
                raise _Denied("invalid_citations", path)
            if item.end is not None and (item.start is None or not item.start <= item.end <= count):
                raise _Denied("invalid_span", path)
        if (
            span
            and span.end is not None
            and (span.start is None or not span.start <= span.end <= count)
        ):
            raise _Denied("invalid_span", path)
        self.paths.append(
            EvidencePath(
                path=path,
                revisions=tuple(self.view.docs[n].digest for n in path),
                source_sha256=checksum,
                start_line=span.start if span else None,
                end_line=span.end if span else None,
            )
        )
        return checksum

    def children(self, name: str, path: tuple[str, ...], links: Edges) -> list[Child]:
        if not links:
            if self.policy and self.policy.require_source_evidence:
                raise _Denied("no_source_evidence", path)
            self.warnings.add("uncited")
        children: list[Child] = []
        for link, reference_field in links:
            target = resolve_reference(
                link.resource,
                owner=name + ".md",
                field=reference_field,
                bundle=self.view.bundle,
                inventory=self.view.inventory,
            )
            # A point read classifies the exact Markdown candidate in visit(),
            # after checking the traversal budget and before accepting its content.
            candidate = target.kind == "markdown" and self.view.lookup is not None
            if not target.target or (target.kind != "concept" and not candidate):
                raise _Denied("unresolved_citation", path)
            child = target.target.removesuffix(".md")
            self.resolutions.add(ResolvedCitation(name, reference_field, link.resource, child))
            children.append(
                (link.label, child, link.start, link.end, self.visit(child, path, link))
            )
        return children

    def binding(
        self, doc: OkfDocument, path: tuple[str, ...], children: list[Child], checksum: str | None
    ) -> str:
        name = doc.concept_id
        digest = sha256(
            _canonical(
                [1, name, self.view.material(doc), checksum, sorted(children, key=_canonical)]
            )
        ).hexdigest()
        state = self.view.support(name, digest) if children else "leaf"
        if len(path) == 1:
            self.support = state
        if children and state != "matched" and not self.trust_failure:
            self.trust_failure = ("support_" + state, path)
        return digest
