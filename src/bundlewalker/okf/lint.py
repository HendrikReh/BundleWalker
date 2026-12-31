# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Deterministic lint of an OKF bundle.

The rules are in ``lint_structure``, ``lint_pages`` and ``lint_evidence``. They share one walk
over the bundle, one reading of its pages and one of its metadata.
"""

from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from bundlewalker.domain import LintFinding, OkfDocument, Severity
from bundlewalker.errors import OkfError
from bundlewalker.files import path_is_dir, path_is_symlink
from bundlewalker.okf.bundle import BundleInfo, read_bundle_info
from bundlewalker.okf.findings import finding, finding_order
from bundlewalker.okf.lint_evidence import BundleWorkspace, lint_citations, lint_sources
from bundlewalker.okf.lint_pages import lint_fields, lint_footnotes, lint_links, parse_documents
from bundlewalker.okf.lint_structure import lint_entries, lint_indexes, lint_logs
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.tree import BundleTree

_KNOWN_VERSIONS = {(0, 1), (0, 2), (0, 3)}
_NOTHING_STAGED: Mapping[str, Path] = MappingProxyType({})


def lint_bundle(
    wiki_root: Path,
    workspace: BundleWorkspace | None = None,
    *,
    staged_raw: Mapping[str, Path] = _NOTHING_STAGED,
    profile: Literal["workspace", "okf"] = "workspace",
    collected: dict[str, OkfDocument] | None = None,
) -> list[LintFinding]:
    """Return all deterministic conformance and health findings for an OKF bundle.

    With a workspace, the Source documents and the citations are checked against the raw
    sources that the workspace keeps. Where it keeps them is what the workspace says: lint
    reads no configuration, so an operation works with the one reading that its caller made.

    ``staged_raw`` gives the raw sources that are about to be added: for each raw path, as a
    Source document names it, the file that has its content now.
    """
    return sorted(
        _findings(wiki_root, workspace, staged_raw, exact=profile == "okf", collected=collected),
        key=finding_order,
    )


def has_errors(findings: Iterable[LintFinding]) -> bool:
    return any(item.severity is Severity.ERROR for item in findings)


def _findings(
    root: Path,
    workspace: BundleWorkspace | None,
    staged_raw: Mapping[str, Path],
    *,
    exact: bool,
    collected: dict[str, OkfDocument] | None,
) -> Iterator[LintFinding]:
    """Run the rules. ``exact`` is for any OKF bundle, not only for one of BundleWalker."""
    if (problem := _root_problem(root)) is not None:
        yield problem
        return
    tree = BundleTree.read(root)
    yield from lint_entries(tree)
    documents, parse_findings = parse_documents(tree, exact=exact)
    if collected is not None:
        # Match tolerant discovery's first spelling when concept names collide.
        seen: set[str] = set()
        for doc in documents.values():
            folded = doc.concept_id.casefold()
            if folded not in seen:
                collected[doc.concept_id] = doc
                seen.add(folded)
    pages = documents.values()
    yield from parse_findings
    yield from lint_indexes(tree, tuple(pages), workspace_checks=not exact)
    try:
        bundle = read_bundle_info(root)
    except OkfError:
        bundle = BundleInfo()  # The structural check already reported the index.
    else:
        if exact and bundle.version not in _KNOWN_VERSIONS:
            message = "missing or unfamiliar OKF version"
            yield finding(Severity.WARNING, "VERSION001", message, "index.md")
    yield from lint_logs(tree, exact=exact)
    try:
        inventory = Inventory.of(tree, (page.concept_id + ".md" for page in pages))
    except OSError:
        yield finding(Severity.ERROR, "PATH001", "cannot inspect bundle entries")
        inventory = Inventory({})
    yield from lint_links(documents, bundle, inventory)
    if exact:
        yield from lint_fields(pages, bundle, inventory)
    if exact or workspace is None:
        yield from lint_footnotes(pages)
    else:
        line_counts, source_findings = lint_sources(documents, workspace, staged_raw)
        yield from source_findings
        yield from lint_citations(documents, line_counts, inventory)


def _root_problem(root: Path) -> LintFinding | None:
    try:
        if path_is_symlink(root):
            message = "bundle root must not be a symbolic link"
            return finding(Severity.ERROR, "PATH001", message)
        usable = path_is_dir(root)
    except OSError:
        usable = False
    if usable:
        return None
    return finding(Severity.ERROR, "OKF001", "bundle root is not a directory")
