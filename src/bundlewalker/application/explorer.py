# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""A bounded, read-only view of an OKF directory, independent of workspace discovery."""

import os
import stat
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel

from bundlewalker.application.errors import ApplicationError, ApplicationErrorCode
from bundlewalker.domain import OkfDocument, is_concept_id
from bundlewalker.errors import OkfError
from bundlewalker.evidence import EvidenceView
from bundlewalker.files import path_is_dir, path_is_file, path_is_symlink
from bundlewalker.okf.attribution import Binding, attribution_for
from bundlewalker.okf.bundle import BundleInfo, read_bundle_info, split_bundle_metadata
from bundlewalker.okf.citations import parse_references, read_citations
from bundlewalker.okf.documents import RESERVED_NAMES, parse_document
from bundlewalker.okf.fields import normalize_fields, text
from bundlewalker.okf.graph import edges_for
from bundlewalker.okf.lint import lint_bundle
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.signals import document_signals
from bundlewalker.originals import checked_original, consistent_originals
from bundlewalker.paths import belongs_to_another_program
from bundlewalker.workspace import Workspace

MAX_BYTES = 64 * 1024 * 1024
MAX_FILES = 20000


class BundleLink(BaseModel):
    field: str
    target: str
    href: str
    label: str | None = None
    start: int | None = None
    end: int | None = None


class BundlePage(BaseModel):
    current_id: str | None = None
    id: str
    type: str
    title: str
    body: str
    metadata: str
    digest: str
    links: tuple[BundleLink, ...]
    status: str
    trust: str
    bound: bool
    freshness: str
    deadline: str
    verifications: tuple[str, ...]
    current: int
    historical: int
    sources: tuple[str, ...]


class BundleIssue(BaseModel):
    path: str
    code: str
    severity: str
    message: str


class BundleView(BaseModel):
    title: str
    version: str | None
    description: str | None
    license: str | None
    pages: tuple[BundlePage, ...]
    issues: tuple[BundleIssue, ...]


class Passage(BaseModel):
    first: int
    lines: tuple[str, ...]
    total: int
    sha256: str


def invalid(message: str) -> ApplicationError:
    return ApplicationError(ApplicationErrorCode.INVALID_INPUT, message)


def _unreadable(error: OSError) -> None:
    raise error


def _regular_bytes(parent: int, name: str, limit: int) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > limit:
            raise invalid("Choose regular files within the size limit.")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            raise invalid("The selected content is too large.")
        return data
    finally:
        os.close(fd)


@contextmanager
def snapshot(root: Path, *, assets: bool = False) -> Generator[Path]:
    """Parse only a private copy. No following links or reopening untrusted paths."""
    if not root.is_absolute() or ".." in root.parts or not root.name or not str(root).isprintable():
        raise invalid("Choose an absolute bundle directory.")
    try:
        if path_is_symlink(root) or not path_is_dir(root):
            raise invalid("Choose an existing folder that is not a link.")
        root = root.resolve(strict=True)
        with TemporaryDirectory(prefix="bundlewalker-read-") as directory:
            copy = Path(directory)
            if copy.resolve().is_relative_to(root):
                raise invalid("Select a bundle folder outside the temporary directory root.")
            remaining = MAX_BYTES
            count = 0
            for base, dirs, files, fd in os.fwalk(root, follow_symlinks=False, onerror=_unreadable):
                relative = Path(base).relative_to(root)
                dirs[:] = [d for d in dirs if not belongs_to_another_program(d)]
                files = [f for f in files if not belongs_to_another_program(f)]
                count += len(files) + len(dirs)
                if count > MAX_FILES or len(relative.parts) > 64:
                    raise invalid("Bundle exceeds the entry or nesting limit.")
                target = copy / relative
                target.mkdir(exist_ok=True)
                for name in dirs + files:
                    if not name.isprintable() or "\\" in name:
                        raise invalid("A bundle entry has an unsafe name.")
                    mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
                    if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                        raise invalid("The folder contains a link or special file.")
                if "bundlewalker.toml" in files:
                    raise invalid("Select the wiki folder inside the workspace.")
                for name in files:
                    data = (
                        _regular_bytes(fd, name, remaining)
                        if assets or name.lower().endswith(".md")
                        else b""
                    )
                    remaining -= len(data)
                    with (target / name).open("xb") as out:
                        out.write(data)
            yield copy
    except (OSError, ValueError, RecursionError, OverflowError, OkfError) as exc:
        raise invalid("Cannot inspect this bundle. Check its files and permissions.") from exc


def page_links(doc: OkfDocument, info: BundleInfo, inventory: Inventory) -> tuple[BundleLink, ...]:
    layout = read_citations(doc.body)
    numbered, _ = parse_references(layout.references)
    attribution = attribution_for(doc, layout, numbered)
    bindings = list(attribution.bindings) if not attribution.issues else []
    bindings.extend(Binding(str(r.number), r.target, r.start_line, r.end_line) for r in numbered)
    by_resource: dict[str, list[Binding]] = {}
    for binding in dict.fromkeys(bindings):
        by_resource.setdefault(binding.resource, []).append(binding)
    result: list[BundleLink] = []
    for edge in dict.fromkeys(edges_for(doc, bundle=info, inventory=inventory)):
        matches = (
            by_resource.get(edge.href, []) if edge.field == "sources.resource" or numbered else []
        )
        if matches:
            result.extend(
                BundleLink(
                    field="citation",
                    target=edge.target,
                    href=edge.href,
                    label=b.label,
                    start=b.start,
                    end=b.end,
                )
                for b in matches
            )
        else:
            result.append(BundleLink(field=edge.field, target=edge.target, href=edge.href))
    # A Source may cite its own immutable evidence through its content URN.
    if doc.metadata.type == "Source":
        result.extend(
            BundleLink(
                field="citation",
                target=doc.concept_id,
                href=b.resource,
                label=b.label,
                start=b.start,
                end=b.end,
            )
            for b in by_resource.get(doc.metadata.resource or "", [])
        )
    return tuple(result)


def bundle_page(
    doc: OkfDocument,
    info: BundleInfo,
    inventory: Inventory,
    now: datetime,
    view: EvidenceView | None,
    *,
    links: tuple[BundleLink, ...] | None = None,
    summary: bool = False,
) -> BundlePage:
    fields = normalize_fields(doc.metadata.model_extra or {})
    signals = document_signals(doc, now=now)
    metadata = "" if summary else split_bundle_metadata(doc.path.read_bytes().decode("utf-8"))[0]
    return BundlePage(
        current_id=view.current_match(doc.concept_id) if view else None,
        id=doc.concept_id,
        title=doc.metadata.title or doc.concept_id,
        type=doc.metadata.type,
        body="" if summary else doc.body,
        metadata=metadata,
        digest=doc.digest,
        links=page_links(doc, info, inventory) if links is None else links,
        status=signals.status,
        trust=signals.trust,
        bound=signals.bound,
        freshness=signals.freshness,
        current=signals.current,
        historical=signals.historical,
        deadline=str(fields.raw.get("stale_after") or "")[:64],
        verifications=()
        if summary
        else tuple(f"{e.get('by')} · {e.get('at')}"[:512] for e in fields.verified),
        sources=()
        if summary
        else tuple(value for source in fields.sources if (value := text(source.get("resource")))),
    )


def documents(folder: Path) -> Generator[OkfDocument]:
    for path in sorted(folder.rglob("*.md")):
        if not path_is_file(path) or path.name in RESERVED_NAMES:
            continue
        try:
            yield parse_document(path, folder, exact_names=True)
        except OkfError:
            continue  # Lint reports malformed entries alongside readable pages.


def readable_bundle_info(folder: Path) -> BundleInfo:
    """Keep reading valid pages while lint reports a malformed index."""
    try:
        return read_bundle_info(folder)
    except OkfError:
        return BundleInfo()


@consistent_originals()
def explore(
    root: Path, *, workspace: Workspace | None = None, as_of: datetime | None = None
) -> BundleView:
    with snapshot(root) as folder:
        info = readable_bundle_info(folder)
        docs = {doc.concept_id: doc for doc in documents(folder)}
        inventory = Inventory.for_concepts(folder, docs)
        now = as_of or datetime.now(UTC)
        view = (
            EvidenceView(folder, docs, now, workspace, bundle=info, inventory=inventory)
            if workspace
            else None
        )
        issues = lint_bundle(folder, profile="okf")
        return BundleView(
            title=info.title or root.name,
            version=info.declared,
            description=info.description,
            license=info.license,
            pages=tuple(bundle_page(doc, info, inventory, now, view) for doc in docs.values()),
            issues=tuple(
                BundleIssue(
                    code=i.code, severity=i.severity.value, path=i.path or "", message=i.message
                )
                for i in issues
            ),
        )


def original(workspace: Workspace, key: str, digest: str) -> tuple[str, str]:
    """Only an authenticated Source in this workspace can name a raw file."""
    error = invalid("Original unavailable. Check the source integrity and reload the page.")
    if not is_concept_id(key):
        raise error
    try:
        path = workspace.wiki_dir / (key + ".md")
        if path.resolve(strict=True) != path:
            raise error
        doc = parse_document(path, workspace.wiki_dir)
        if doc.digest != digest:
            raise error
        return checked_original(workspace, doc)
    except (OSError, ValueError, OkfError) as exc:
        raise error from exc


def passage(workspace: Workspace, key: str, digest: str, start: int, end: int | None) -> Passage:
    content, checksum = original(workspace, key, digest)
    lines = content.splitlines()
    if end is None:
        end = min(start + 199, len(lines))
    if not 1 <= start <= end <= len(lines) or end - start >= 200:
        raise invalid("Choose up to 200 lines in the accepted source.")
    first = max(1, start - 2)
    return Passage(
        first=first, lines=tuple(lines[first - 1 : end + 2]), total=len(lines), sha256=checksum
    )
