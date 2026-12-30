# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Revision-bound queries for the managed cockpit. Standalone folders stay isolated."""

import hmac
import re
import secrets
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from itertools import islice
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from bundlewalker.application.contracts import MAX_SEARCH_CHARACTERS, LintResult
from bundlewalker.application.explorer import (
    BundleIssue,
    BundleLink,
    BundlePage,
    bundle_page,
    invalid,
    page_links,
    readable_bundle_info,
)
from bundlewalker.cancellation import checkpoint
from bundlewalker.domain import LintFinding, OkfDocument
from bundlewalker.evidence import EvidenceView
from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.cache import DerivedCache, derived_limit
from bundlewalker.okf.citations import read_citations
from bundlewalker.okf.fields import normalize_fields, parse_okf_instant, text
from bundlewalker.okf.lint import lint_bundle
from bundlewalker.okf.lint_pages import lint_fields, lint_footnotes
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.signals import Signals, document_signals
from bundlewalker.okf.snapshot import Revisions, Snapshot, Stamp, consistent_tree, optional_tree
from bundlewalker.retrieval import ranked_documents
from bundlewalker.workspace import Workspace

type View = Literal["connections", "evidence", "edit", "version", "lifecycle", "verify"]
type Metric = Literal[
    "", "outdated-evidence", "overdue", "past-checks", "draft", "unchecked", "no-sources", "retired"
]


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    query: str = Field(default="", max_length=MAX_SEARCH_CHARACTERS)
    type: str = Field(default="", max_length=512)
    current_only: bool = False
    sort: Literal["rank", "title", "id"] = "rank"
    status: Literal["", "stable", "draft", "deprecated", "unknown"] = ""
    trust: Literal["", "human-reviewed", "machine-confirmed", "unverified"] = ""
    freshness: Literal["", "fresh", "stale", "unknown", "malformed"] = ""
    show: Metric = ""


class ExpiredCursor(Exception):
    """The client must replace the entire result set before continuing."""


_SECRET = secrets.token_bytes(32)
_LIFETIME = 300_000_000


_tree_digests = DerivedCache[tuple[Path, int], tuple[Revisions, bytes]]()


def _checked[T](items: Iterable[T]) -> Iterator[T]:
    """Bound work even when a filter rejects every input and yields no result."""
    for index, item in enumerate(items):
        if index % 64 == 0:
            checkpoint()
        yield item
    checkpoint()


def _tree_digest(key: tuple[Path, int], tree: Mapping[str, Stamp | None]) -> bytes:
    # Library and inventory still scan independently. Only skip canonicalization
    # when every path and stamp matches the last scan, including unreadable files.
    cacheable = bool(tree) and derived_limit() > 0
    if cacheable:
        try:
            previous = _tree_digests.get(key)
            if previous is not None and previous[0] == tree:
                return previous[1]
        except MemoryError:
            cacheable = False
    digest = sha256()
    cost = 512
    for entry in _checked(sorted(_checked(tree.items()))):
        digest.update(repr(entry).encode("utf-8", "surrogatepass"))
        cost += 512 + 4 * len(entry[0])
    value = digest.digest()
    if cacheable:
        try:
            if cost <= derived_limit():
                snapshot = dict(tree)
                checkpoint()
                _tree_digests.put(key, (snapshot, value), cost)
        except MemoryError:
            pass
    return value


def revision_scope(ws: Workspace, kind: str, *trees: Mapping[str, Stamp | None]) -> bytes:
    digest = sha256(repr((ws, kind)).encode("utf-8", "surrogatepass"))
    for position, tree in enumerate(trees):
        digest.update(b"\0")
        digest.update(_tree_digest((ws.root, position), tree))
    return digest.digest()


def _micros(at: datetime) -> int:
    return int(at.timestamp() * 1_000_000)


def _expiry(now: datetime, docs: Iterable[OkfDocument]) -> int:
    end = _micros(now) + _LIFETIME
    for doc in _checked(docs):
        extra = doc.metadata.model_extra
        if not extra:
            continue
        fields = normalize_fields(extra)
        for v in (fields.raw.get("stale_after"), *(e.get("at") for e in fields.verified)):
            instant = parse_okf_instant(v)
            if instant and now < instant:
                end = min(end, _micros(instant))
    return end


@dataclass(frozen=True)
class _Window:
    scope: bytes
    start: int
    end: int
    offset: int = 0

    def cursor(self, offset: int) -> str:
        data = f"{self.start}.{self.end}.{offset}"
        return data + "." + hmac.digest(_SECRET, self.scope + data.encode(), "sha256").hex()

    @classmethod
    def read(cls, scope: bytes, now: datetime, token: str) -> "_Window":
        if not re.fullmatch(r"[0-9]{1,18}\.[0-9]{1,18}\.[0-9]{1,10}\.[a-f0-9]{64}", token):
            raise invalid("Invalid page cursor.")
        start, end, offset, _ = token.split(".")
        window = cls(scope, int(start), int(end), int(offset))
        if (
            not hmac.compare_digest(token, window.cursor(window.offset))
            or not window.start <= _micros(now) < window.end
        ):
            raise ExpiredCursor
        return window


def _metrics(
    doc: OkfDocument, s: Signals, outdated: set[str], info: BundleInfo, inventory: Inventory
) -> Iterable[str]:
    if s.freshness == "stale":
        yield "overdue"
    if s.status == "deprecated":
        yield "retired"
    if s.status == "draft":
        yield "draft"
    if s.historical and not s.current:
        yield "past-checks"
    if s.trust == "unverified" and not s.historical:
        yield "unchecked"
    sources = any(
        text(x.get("resource")) for x in normalize_fields(doc.metadata.model_extra or {}).sources
    )
    needs_citation = doc.metadata.type != "Source" and not sources
    check_outdated = s.status != "deprecated" and bool(outdated)
    if not needs_citation and not check_outdated:
        return
    # A navigation link alone cannot be evidence. Structured source bindings
    # and numbered references are the two ways page_links can mark a citation.
    if not sources and not read_citations(doc.body).references:
        if needs_citation:
            yield "no-sources"
        return
    links = page_links(doc, info, inventory)
    if check_outdated and any(
        link.target != doc.concept_id
        and link.target in outdated
        and link.field in {"citation", "sources.resource"}
        for link in links
    ):
        yield "outdated-evidence"
    if needs_citation and not any(link.field == "citation" for link in links):
        yield "no-sources"


def _upkeep(snapshot: Snapshot) -> tuple[dict[str, set[str]], int]:
    docs = snapshot.documents
    signals = {k: document_signals(d, now=snapshot.now) for k, d in _checked(docs.items())}
    outdated = {k for k, s in signals.items() if s.freshness == "stale" or s.status == "deprecated"}
    info = readable_bundle_info(snapshot.root)
    inventory = snapshot.inventory()
    groups: dict[str, set[str]] = defaultdict(set)
    for k, doc in docs.items():
        checkpoint()
        for label in _metrics(doc, signals[k], outdated, info, inventory):
            groups[label].add(k)
    return groups, sum(s.trust == "human-reviewed" for s in signals.values())


def _plain_page(
    snapshot: Snapshot, window: _Window, limit: int
) -> tuple[list[OkfDocument], str | None]:
    """Continue at the next candidate filename without rereading prior pages."""
    lookup = snapshot.lookup
    assert lookup is not None
    keys = sorted(name[:-3] for name in _checked(snapshot.revisions) if name.endswith(".md"))
    result: list[OkfDocument] = []
    for i in range(window.offset, len(keys)):
        checkpoint()
        doc = lookup(keys[i])
        if doc is None:
            continue
        if len(result) == limit:
            return result, window.cursor(i)
        result.append(doc)
    return result, None


def library(
    ws: Workspace, snapshot: Snapshot, selection: Selection, limit: int, cursor: str | None
) -> tuple[list[OkfDocument], str | None]:
    if not 1 <= limit <= 100:
        raise invalid("Invalid page size.")
    docs = snapshot.documents
    now = snapshot.now
    originals = optional_tree(ws.raw_dir) if selection.current_only else nullcontext[Revisions]({})
    with originals as raw:
        scope = revision_scope(ws, selection.model_dump_json(), snapshot.revisions, raw)
        window = (
            _Window.read(scope, now, cursor)
            if cursor is not None
            else _Window(scope, _micros(now), _expiry(now, docs.values()))
        )
        if snapshot.lookup is not None:
            return _plain_page(snapshot, window, limit)
        group = _upkeep(snapshot)[0].get(selection.show, set()) if selection.show else None
        view = (
            EvidenceView(snapshot.root, docs, now, ws, inventory=snapshot.inventory())
            if selection.current_only
            else None
        )

        def accepts(key: str) -> bool:
            if group is not None and key not in group:
                return False
            if not (selection.status or selection.freshness or selection.trust):
                return True
            s = view.signals_for(key) if view else document_signals(docs[key], now=now)
            return (
                (not selection.status or s.status == selection.status)
                and (not selection.trust or s.trust == selection.trust)
                and (not selection.freshness or s.freshness == selection.freshness)
            )

        found: Iterable[OkfDocument]
        if selection.query.strip():
            found = ranked_documents(
                docs.values(),
                selection.query,
                selection.type or None,
                current_only=selection.current_only,
                view=view,
                eligible=accepts,
            )
        else:
            found = (
                doc
                for key, doc in _checked(docs.items())
                if (not selection.type or selection.type == doc.metadata.type)
                and accepts(key)
                and (view is None or not view.check(key).reason)
            )
        if selection.sort == "title":
            found = sorted(
                found,
                key=lambda doc: ((doc.metadata.title or doc.concept_id).casefold(), doc.concept_id),
            )
        elif selection.sort == "id" and selection.query.strip():
            found = sorted(found, key=lambda doc: doc.concept_id)
        stop = window.offset + limit
        page = list(islice(found, window.offset, stop + 1))
        checkpoint()
        return page[:limit], window.cursor(stop) if len(page) > limit else None


@dataclass(frozen=True)
class Health:
    lint: LintResult
    total: int
    checked: int
    counts: dict[str, int]
    severities: dict[str, int]
    titles: dict[str, str]
    next_cursor: str | None


@dataclass(frozen=True)
class _Report:
    findings: tuple[LintFinding, ...]
    titles: dict[str, str]
    checked: int
    counts: dict[str, int]
    severities: dict[str, int]
    end: int


_REPORTS = DerivedCache[tuple[bytes, int], _Report]()


def health(ws: Workspace, now: datetime, cursor: str | None) -> Health:
    with consistent_tree(ws.wiki_dir) as revisions, optional_tree(ws.raw_dir) as raw:
        scope = revision_scope(ws, "health", revisions, raw)
        window = _Window.read(scope, now, cursor) if cursor is not None else None
        report = _REPORTS.get((scope, window.start)) if window else None
        if report is None:
            # First page always refreshes. Eviction or disabling the cache permits a direct read.
            docs: dict[str, OkfDocument] = {}
            findings = tuple(lint_bundle(ws.wiki_dir, ws, collected=docs))
            groups, checked = _upkeep(Snapshot(ws.wiki_dir, now, docs, (), revisions))
            titles = {k + ".md": (d.metadata.title or k)[:512] for k, d in docs.items()}
            report = _Report(
                findings,
                titles,
                checked,
                {k: len(v) for k, v in groups.items()},
                dict(Counter(f.severity.value for f in findings)),
                _expiry(now, docs.values()),
            )
            if window is None:
                window = _Window(scope, _micros(now), report.end)
            if len(findings) > 100:
                cost = sum(512 + 4 * (len(k) + len(v)) for k, v in titles.items()) + sum(
                    1024 + 4 * len(f.model_dump_json()) for f in findings
                )
                checkpoint()
                _REPORTS.put((scope, window.start), report, cost)
        assert window is not None
        stop = window.offset + 100
        batch = report.findings[window.offset : stop]
        return Health(
            LintResult(findings=batch, deterministic_has_errors="error" in report.severities),
            len(report.titles),
            report.checked,
            report.counts,
            report.severities,
            {f.path: report.titles[f.path] for f in batch if f.path and f.path in report.titles},
            window.cursor(stop) if len(report.findings) > stop else None,
        )


@dataclass(frozen=True)
class Neighborhood:
    pages: tuple[BundlePage, ...]
    issues: tuple[BundleIssue, ...]
    truncated: bool


def _select_neighbors(
    key: str,
    view: View,
    docs: Mapping[str, OkfDocument],
    edges: Callable[[str], tuple[BundleLink, ...]],
) -> tuple[dict[str, int], bool]:
    incoming: dict[str, list[str]] = defaultdict(list)
    if view in {"connections", "version"}:
        for name in docs:
            checkpoint()
            for edge in edges(name):
                if view == "connections" and edge.target != key:
                    continue
                if view == "version" and edge.field == "superseded_by":
                    continue
                incoming[edge.target].append(name)
    selected: dict[str, int] = {key: 0}
    queue = deque([key])
    truncated = False
    while queue:
        item = queue.popleft()
        depth = selected[item]
        targets = list(incoming[item]) if view == "version" or item == key else []
        if view == "connections" and item == key:
            targets.extend(edge.target for edge in edges(item))
        if view == "evidence":
            targets.extend(
                edge.target
                for edge in edges(item)
                if edge.field in {"citation", "sources.resource"}
            )
        for target in targets:
            if target not in docs or target in selected:
                continue
            if len(selected) >= 100 or depth >= 15:
                truncated = True
                continue
            selected[target] = depth + 1
            queue.append(target)
    return selected, truncated


def neighborhood(snapshot: Snapshot, key: str, digest: str, view: View) -> Neighborhood:
    docs = snapshot.documents
    doc = docs.get(key)
    if not doc or doc.digest != digest:
        raise ExpiredCursor
    info = readable_bundle_info(snapshot.root)
    inventory = snapshot.inventory()
    links: dict[str, tuple[BundleLink, ...]] = {}

    def edges(k: str) -> tuple[BundleLink, ...]:
        if k not in links:
            links[k] = page_links(docs[k], info, inventory)
        return links[k]

    selected, truncated = _select_neighbors(key, view, docs, edges)
    pages: list[BundlePage] = []
    for name in selected:
        related = tuple(
            link
            for link in edges(name)
            if link.target in selected or (name == key and link.field == "superseded_by")
        )
        if len(related) > 100:
            truncated = True
        pages.append(
            bundle_page(
                docs[name],
                info,
                inventory,
                snapshot.now,
                None,
                links=related[:100],
                summary=name != key,
            )
        )
    issues: tuple[BundleIssue, ...] = ()
    if view == "evidence":
        problems = [*lint_fields([doc], info, inventory), *lint_footnotes([doc])]
        issues = tuple(
            BundleIssue(
                code=i.code, severity=i.severity.value, path=i.path or "", message=i.message
            )
            for i in problems[:100]
        )
        truncated = truncated or len(problems) > 100
    return Neighborhood(tuple(pages), issues, truncated)
