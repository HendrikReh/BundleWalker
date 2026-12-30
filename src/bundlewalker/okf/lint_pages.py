# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Lint rules for the pages of a bundle: whether they parse, their fields and their links."""

import os
import stat
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path

from bundlewalker.cancellation import checkpoint
from bundlewalker.domain import ConceptType, LintFinding, OkfDocument, Severity
from bundlewalker.errors import InvalidDocumentError, OkfError
from bundlewalker.files import open_directory_below
from bundlewalker.okf.attribution import read_attribution
from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.computations import computation_state
from bundlewalker.okf.discovery import NonConcept
from bundlewalker.okf.documents import RESERVED_NAMES, parse_document_bytes
from bundlewalker.okf.fields import items, normalize_fields, parse_okf_instant
from bundlewalker.okf.findings import finding
from bundlewalker.okf.graph import references_for
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.tree import BundleEntry, BundleTree


@contextmanager
def _page_reader(root: Path) -> Generator[Callable[[BundleEntry], OkfDocument]]:
    """Reuse only the current checked parent. Each regular file is opened and read anew."""
    with ExitStack() as stack:
        current: Path | None = None
        directory: int

        def read(page: BundleEntry) -> OkfDocument:
            nonlocal current, directory
            relative = Path(page.relative)
            if relative.is_absolute() or ".." in relative.parts or relative.name != page.path.name:
                raise InvalidDocumentError("document escapes bundle", page.path)
            parent = relative.parent
            if parent != current:
                stack.close()
                current = None
                directory = stack.enter_context(open_directory_below(root, parent.parts, OkfError))
                current = parent
            try:
                fd = os.open(
                    relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
                )
                try:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        raise InvalidDocumentError("not a regular document", page.path)
                    with os.fdopen(fd, "rb", closefd=False) as stream:
                        content = stream.read()
                finally:
                    os.close(fd)
            except OSError as exc:
                raise InvalidDocumentError("cannot read document", page.path) from exc
            return parse_document_bytes(page.path, relative, content)

        yield read


def parse_documents(
    tree: BundleTree, *, exact: bool = False
) -> tuple[dict[str, OkfDocument], list[LintFinding]]:
    """Return the pages that parse, by their path and in the order of their IDs."""
    try:
        pages = [entry for entry in tree.entries if _is_page(entry, exact=exact) and entry.is_file]
    except OSError:
        return {}, [finding(Severity.ERROR, "OKF001", "cannot scan bundle root")]

    documents: dict[str, OkfDocument] = {}
    findings: list[LintFinding] = []
    folded_ids: dict[str, str] = {}
    with _page_reader(tree.root) as read:
        for index, page in enumerate(pages):
            if index % 64 == 0:
                checkpoint()
            try:
                document = read(page)
            except NonConcept:
                message = "Markdown without a concept type"
                findings.append(finding(Severity.WARNING, "OKF002", message, page.relative))
                continue
            except OkfError as exc:
                message = str(exc).replace(str(page.path), page.relative)
                findings.append(finding(Severity.ERROR, "OKF001", message, page.relative))
                continue
            folded_id = document.concept_id.casefold()
            if not exact and (previous := folded_ids.get(folded_id)):
                message = (
                    f"case-folded concept path collision: {previous} and {document.concept_id}"
                )
                findings.append(finding(Severity.ERROR, "OKF001", message, page.relative))
            else:
                folded_ids[folded_id] = document.concept_id
            documents[page.relative] = document
    in_order = sorted(documents.items(), key=lambda item: item[1].concept_id)
    return dict(in_order), findings


def _is_page(entry: BundleEntry, *, exact: bool) -> bool:
    name = entry.path.name
    if exact:
        return entry.path.suffix == ".md" and name not in RESERVED_NAMES
    return entry.path.suffix.casefold() == ".md" and name.casefold() not in RESERVED_NAMES


def lint_fields(
    documents: Iterable[OkfDocument], bundle: BundleInfo, inventory: Inventory
) -> Iterator[LintFinding]:
    """Report optional fields that hold something else than OKF gives them."""
    for document in documents:
        extra = document.metadata.model_extra or {}
        fields = normalize_fields(extra)
        issues = list(fields.issues)
        if any(parse_okf_instant(entry.get("at")) is None for entry in fields.verified):
            issues.append("invalid verification instant")
        if fields.generated and parse_okf_instant(fields.generated.get("at")) is None:
            issues.append("unknown generation time")
        if items(extra.get("stale_after")) and parse_okf_instant(extra["stale_after"]) is None:
            issues.append("invalid stale_after")
        issues.extend(computation_state(document, bundle=bundle, inventory=inventory).issues)
        for issue in issues[:16]:
            yield finding(Severity.WARNING, "FIELD001", issue, document.concept_id + ".md")


def lint_footnotes(documents: Iterable[OkfDocument]) -> Iterator[LintFinding]:
    for document in documents:
        for issue in read_attribution(document).issues:
            yield finding(Severity.WARNING, "ATTR001", issue, document.concept_id + ".md")


def lint_links(
    documents: Mapping[str, OkfDocument], bundle: BundleInfo, inventory: Inventory
) -> Iterator[LintFinding]:
    """Report links that lead nowhere, and pages that no other link leads to."""
    linked: set[str] = set()
    for path, document in documents.items():
        broken: set[str] = set()
        for field, href, result in references_for(document, bundle=bundle, inventory=inventory):
            if result.kind in {"hidden", "external", "local"}:
                continue
            if result.target is not None and result.target in documents:
                linked.add(documents[result.target].concept_id)
            elif result.kind in {"invalid", "missing"} and href not in broken:
                broken.add(href)
                message = (
                    f"broken internal link: {href}"
                    if field == "body"
                    else f"unresolved {field} reference"
                )
                yield finding(Severity.WARNING, "LINK001", message, path)
    for path, document in documents.items():
        if (
            document.concept_id not in linked
            and document.metadata.type != ConceptType.SYNTHESIS.value
        ):
            message = "concept has no inbound concept links"
            yield finding(Severity.WARNING, "ORPHAN001", message, path)
