# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Lint rules for evidence: the raw sources behind Source pages, and the citations of them."""

import re
from collections.abc import Iterable, Iterator, Mapping
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Protocol

from bundlewalker.domain import LintFinding, OkfDocument, Severity
from bundlewalker.files import path_is_file, path_is_symlink
from bundlewalker.okf.attribution import Attribution, attribution_for
from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.citations import Reference, parse_references, read_citations
from bundlewalker.okf.findings import finding
from bundlewalker.okf.provenance import SOURCE_RESOURCE_PREFIX, recorded_generator
from bundlewalker.okf.references import Inventory, resolve_reference
from bundlewalker.paths import relative_parts

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class BundleWorkspace(Protocol):
    """The workspace that a bundle is the wiki of, as far as lint has to know it."""

    @property
    def root(self) -> Path:
        """The directory that the raw paths of Source documents are relative to."""
        ...

    @property
    def raw_dir(self) -> Path:
        """The directory that keeps the raw sources."""
        ...


class _UnusableSource(Exception):
    """The raw source of a page cannot be read, for the reason that the message gives."""


def lint_sources(
    documents: Mapping[str, OkfDocument],
    workspace: BundleWorkspace,
    staged_raw: Mapping[str, Path],
) -> tuple[dict[str, int], list[LintFinding]]:
    """Check Source pages against their raw sources, whose line counts are returned by ID."""
    line_counts: dict[str, int] = {}
    findings: list[LintFinding] = []
    for path, document in documents.items():
        if document.metadata.type != "Source":
            continue
        extra = document.metadata.model_extra or {}
        digest = extra.get("source_sha256")
        if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
            digest = None
        problems = list(_identity_problems(digest, document.metadata.resource))
        try:
            content = _read_raw(extra.get("raw_path"), workspace, staged_raw)
            if digest is not None and sha256(content).hexdigest() != digest:
                problems.append("source_sha256 does not match raw bytes")
            line_counts[document.concept_id] = _count_lines(content)
        except _UnusableSource as exc:
            problems.append(str(exc))
        findings.extend(finding(Severity.ERROR, "SOURCE001", text, path) for text in problems)
    return line_counts, findings


def verified_line_counts(
    root: Path, workspace: BundleWorkspace, documents: Iterable[OkfDocument]
) -> dict[str, int]:
    """Return the line counts of all raw sources, or none if any source has a problem."""
    by_path = {document.path.relative_to(root).as_posix(): document for document in documents}
    line_counts, findings = lint_sources(by_path, workspace, {})
    return {} if findings else line_counts


def _identity_problems(digest: str | None, resource: str | None) -> Iterator[str]:
    if digest is None:
        yield "source_sha256 must be a lowercase 64-character SHA-256 digest"
    if (
        resource is None
        or not resource.startswith(SOURCE_RESOURCE_PREFIX)
        or _SHA256.fullmatch(resource.removeprefix(SOURCE_RESOURCE_PREFIX)) is None
    ):
        yield "resource must be a BundleWalker source SHA-256 URN"
    elif digest is not None and resource != SOURCE_RESOURCE_PREFIX + digest:
        yield "resource must match source_sha256"


def _read_raw(value: object, workspace: BundleWorkspace, staged_raw: Mapping[str, Path]) -> bytes:
    if not isinstance(value, str) or relative_parts(value) is None:
        raise _UnusableSource("raw_path must be a normalized workspace-relative path")
    relative = PurePosixPath(value)
    path = workspace.root.joinpath(*relative.parts)
    if not path.is_relative_to(workspace.raw_dir):
        raw_name = _name_in(workspace.root, workspace.raw_dir)
        raise _UnusableSource(f"raw_path must be below {raw_name}/")
    if relative.suffix not in {".md", ".txt"}:
        raise _UnusableSource("raw_path must identify a .md or .txt file")
    if not path.resolve(strict=False).is_relative_to(workspace.root.resolve(strict=False)):
        raise _UnusableSource("raw_path escapes workspace")
    path = staged_raw.get(relative.as_posix(), path)
    if path_is_symlink(path) or not path_is_file(path):
        raise _UnusableSource(f"raw_path does not identify a regular file: {relative.as_posix()}")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise _UnusableSource(f"cannot read raw_path: {relative.as_posix()}") from exc


def _count_lines(content: bytes) -> int:
    try:
        return len(content.decode("utf-8").splitlines())
    except UnicodeDecodeError as exc:
        raise _UnusableSource("raw source is not UTF-8") from exc


def _name_in(workspace_root: Path, path: Path) -> str:
    """Name a path the way the documents of the workspace would: relative to its root."""
    try:
        return path.relative_to(workspace_root).as_posix()
    except ValueError:
        return path.as_posix()


def lint_citations(
    documents: Mapping[str, OkfDocument], line_counts: Mapping[str, int], inventory: Inventory
) -> Iterator[LintFinding]:
    for path, document in documents.items():
        layout = read_citations(document.body)
        references, malformed = parse_references(layout.references)
        yield from _lint_attribution(
            document, inventory, line_counts, attribution_for(document, layout, references)
        )
        numbers = [reference.number for reference in references]
        markers = layout.claim_markers(cited=frozenset(numbers))
        problems = [f"citation reference {number} is malformed" for number in malformed]
        if markers.problem is not None:
            problems.append("citation markers exceed supported numeric or count limits")
        if not _numbers_match(markers.numbers, numbers):
            problems.append(
                "citation markers do not match references: "
                f"markers={sorted(set(markers.numbers))}, references={sorted(numbers)}"
            )
        for reference in references:
            target = resolve_reference(
                reference.target,
                owner=path,
                field="citation",
                bundle=BundleInfo(),
                inventory=inventory,
            )
            cited = documents.get(target.target or "") if target.kind == "concept" else None
            if problem := _reference_problem(reference, cited, line_counts):
                problems.append(f"citation {reference.number} {problem}")
        for problem in problems:
            yield finding(Severity.ERROR, "CITATION001", problem, path)


def _numbers_match(markers: Iterable[int], references: list[int]) -> bool:
    """Each marker has exactly one reference and each reference a marker, counted from 1."""
    return set(markers) == set(references) and sorted(references) == list(
        range(1, len(references) + 1)
    )


def _reference_problem(
    reference: Reference, cited: OkfDocument | None, line_counts: Mapping[str, int]
) -> str | None:
    if cited is None:
        return "does not reference an existing concept"
    start, end = reference.start_line, reference.end_line
    if start is None or end is None:
        return None
    if cited.metadata.type != "Source":
        return "line range does not target a Source concept"
    line_count = line_counts.get(cited.concept_id)
    if line_count is None:
        return "line range cannot be verified"
    if start < 1 or end < start or end > line_count:
        return f"line range {start}-{end} is outside raw source lines 1-{line_count}"
    return None


def _lint_attribution(
    document: OkfDocument,
    inventory: Inventory,
    line_counts: Mapping[str, int],
    attribution: Attribution,
) -> Iterator[LintFinding]:
    owner = document.concept_id + ".md"
    managed = (recorded_generator(document.metadata) or "").startswith("bundlewalker/")
    for issue in attribution.issues:
        fatal = managed and issue != "explanatory footnote has no structured source"
        yield finding(Severity.ERROR if fatal else Severity.WARNING, "ATTR001", issue, owner)
    if not managed:
        return
    for binding in set(attribution.bindings):
        target = resolve_reference(
            binding.resource,
            owner=owner,
            field="sources.resource",
            bundle=BundleInfo(declared="0.3", version=(0, 3)),
            inventory=inventory,
        )
        if document.metadata.type == "Source" and document.metadata.resource == binding.resource:
            key = document.concept_id
        elif target.kind == "concept" and target.target:
            key = target.target.removesuffix(".md")
        else:
            yield finding(Severity.ERROR, "ATTR001", "invalid evidence target", owner)
            continue
        if binding.end is not None and binding.end > line_counts.get(key, 0):
            yield finding(Severity.ERROR, "CITATION001", "invalid raw line range", owner)
