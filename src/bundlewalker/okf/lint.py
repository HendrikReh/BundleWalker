# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import re
import stat
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from itertools import pairwise
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Literal, Protocol

import yaml

from bundlewalker.domain import (
    MAX_LINT_MESSAGE_CHARACTERS,
    MAX_LINT_PATH_CHARACTERS,
    ConceptType,
    FindingOrigin,
    LintFinding,
    OkfDocument,
    Severity,
)
from bundlewalker.errors import OkfError
from bundlewalker.files import path_is_dir, path_is_file, path_is_symlink
from bundlewalker.okf.attribution import read_attribution
from bundlewalker.okf.bundle import BundleInfo, read_bundle_info
from bundlewalker.okf.citations import parse_references, read_citations
from bundlewalker.okf.computations import computation_state
from bundlewalker.okf.derived import (
    index_kind,
    render_index,
    split_bundle_metadata,
    with_bundle_metadata,
)
from bundlewalker.okf.discovery import NonConcept
from bundlewalker.okf.documents import RESERVED_NAMES, parse_document
from bundlewalker.okf.fields import items, normalize_fields, parse_okf_instant
from bundlewalker.okf.frontmatter import load_frontmatter
from bundlewalker.okf.graph import references_for
from bundlewalker.okf.provenance import recorded_generator
from bundlewalker.okf.references import Inventory, resolve_reference
from bundlewalker.okf.tree import bundle_entries
from bundlewalker.paths import belongs_to_another_program, relative_parts

_SEVERITY_ORDER = {
    Severity.ERROR: 0,
    Severity.WARNING: 1,
    Severity.INFO: 2,
}
_LOG_HEADING = re.compile(r"^## (?P<date>.+)$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SOURCE_RESOURCE = re.compile(r"^urn:bundlewalker:source:sha256:[0-9a-f]{64}$")
_NOTHING_STAGED: Mapping[str, Path] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class _RawSource:
    line_count: int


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


def lint_bundle(
    wiki_root: Path,
    workspace: BundleWorkspace | None = None,
    *,
    staged_raw: Mapping[str, Path] = _NOTHING_STAGED,
    profile: Literal["workspace", "okf"] = "workspace",
) -> list[LintFinding]:
    """Return all deterministic conformance and health findings for an OKF bundle.

    With a workspace, the Source documents and the citations are checked against the raw
    sources that the workspace keeps. Where it keeps them is what the workspace says: lint
    reads no configuration, so an operation works with the one reading that its caller made.

    ``staged_raw`` gives the raw sources that are about to be added: for each raw path, as a
    Source document names it, the file that has its content now.
    """
    try:
        root_mode = wiki_root.lstat().st_mode
    except OSError:
        root_mode = 0
    if stat.S_ISLNK(root_mode):
        return [
            _finding(
                Severity.ERROR,
                "PATH001",
                "bundle root must not be a symbolic link",
            )
        ]
    if not stat.S_ISDIR(root_mode):
        return [
            _finding(
                Severity.ERROR,
                "OKF001",
                "bundle root is not a directory",
            )
        ]

    findings = _lint_path_structure(wiki_root)
    documents, parse_findings = _parse_documents(wiki_root, exact=profile == "okf")
    findings.extend(parse_findings)
    findings.extend(_lint_indexes(wiki_root, documents, workspace_checks=profile == "workspace"))
    if profile == "okf":
        try:
            info = read_bundle_info(wiki_root)
        except OkfError:
            pass  # The structural check already reported the index.
        else:
            if info.version not in {(0, 1), (0, 2), (0, 3)}:
                findings.append(
                    _finding(
                        Severity.WARNING,
                        "VERSION001",
                        "missing or unfamiliar OKF version",
                        "index.md",
                    )
                )
    findings.extend(_lint_logs(wiki_root, exact=profile == "okf"))
    try:
        inventory = Inventory.scan(wiki_root, (d.concept_id + ".md" for d in documents))
    except OSError:
        findings.append(_finding(Severity.ERROR, "PATH001", "cannot inspect bundle entries"))
        inventory = Inventory({})
    link_findings, inbound_counts = _lint_links(wiki_root, documents, inventory)
    findings.extend(link_findings)
    findings.extend(_lint_orphans(wiki_root, documents, inbound_counts))

    if profile == "okf":
        findings.extend(_optional_fields(documents, inventory, wiki_root))
    if workspace is None or profile == "okf":
        for document in documents:
            findings.extend(
                _finding(Severity.WARNING, "ATTR001", issue, document.concept_id + ".md")
                for issue in read_attribution(document).issues
            )
    if workspace is not None and profile == "workspace":
        raw_sources, source_findings = _lint_sources(
            wiki_root,
            workspace,
            documents,
            staged_raw,
        )
        findings.extend(source_findings)
        findings.extend(
            _lint_citations(
                wiki_root,
                documents,
                raw_sources,
                inventory,
            )
        )

    return sorted(
        findings,
        key=lambda finding: (
            _SEVERITY_ORDER[finding.severity],
            finding.code,
            finding.path or "",
            finding.message,
        ),
    )


def has_errors(findings: Iterable[LintFinding]) -> bool:
    return any(finding.severity is Severity.ERROR for finding in findings)


def _optional_fields(
    documents: list[OkfDocument], inventory: Inventory, root: Path
) -> Iterator[LintFinding]:
    try:
        bundle = read_bundle_info(root)
    except OkfError:
        bundle = BundleInfo()
    for doc in documents:
        extra = doc.metadata.model_extra or {}
        fields = normalize_fields(extra)
        issues = list(fields.issues)
        if any(parse_okf_instant(e.get("at")) is None for e in fields.verified):
            issues.append("invalid verification instant")
        if fields.generated and parse_okf_instant(fields.generated.get("at")) is None:
            issues.append("unknown generation time")
        if items(extra.get("stale_after")) and parse_okf_instant(extra["stale_after"]) is None:
            issues.append("invalid stale_after")
        issues.extend(computation_state(doc, bundle=bundle, inventory=inventory).issues)
        for issue in issues[:16]:
            yield _finding(Severity.WARNING, "FIELD001", issue, doc.concept_id + ".md")


def _lint_path_structure(root: Path) -> list[LintFinding]:
    """Inspect entries with lstat semantics so links and special files are never followed.

    What another program keeps in the bundle is not inspected: it is not part of the bundle.
    """
    findings: list[LintFinding] = []
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            entries = sorted(directory.iterdir(), key=lambda path: path.name)
        except OSError:
            relative = directory.relative_to(root).as_posix()
            findings.append(
                _finding(
                    Severity.ERROR,
                    "PATH001",
                    "cannot inspect bundle directory",
                    None if relative == "." else relative,
                )
            )
            continue
        for entry in entries:
            if belongs_to_another_program(entry.name):
                continue
            relative = entry.relative_to(root).as_posix()
            try:
                mode = entry.lstat().st_mode
            except OSError:
                findings.append(
                    _finding(Severity.ERROR, "PATH001", "cannot inspect bundle entry", relative)
                )
                continue
            if stat.S_ISLNK(mode):
                findings.append(
                    _finding(
                        Severity.ERROR,
                        "PATH001",
                        "symbolic link entries are not allowed in an OKF bundle",
                        relative,
                    )
                )
            elif stat.S_ISDIR(mode):
                pending.append(entry)
            elif not stat.S_ISREG(mode):
                findings.append(
                    _finding(
                        Severity.ERROR,
                        "PATH001",
                        "bundle entry is not a regular file or directory",
                        relative,
                    )
                )
    return findings


def _parse_documents(
    root: Path, *, exact: bool = False
) -> tuple[list[OkfDocument], list[LintFinding]]:
    documents: list[OkfDocument] = []
    findings: list[LintFinding] = []
    folded_ids: dict[str, OkfDocument] = {}

    try:
        paths = sorted(
            (
                path
                for path in bundle_entries(root)
                if (path.suffix if exact else path.suffix.casefold()) == ".md"
                and (path.name if exact else path.name.casefold()) not in RESERVED_NAMES
                and not path_is_symlink(path)
                and path_is_file(path)
            ),
            key=lambda path: path.relative_to(root).as_posix(),
        )
    except OSError:
        return [], [_finding(Severity.ERROR, "OKF001", "cannot scan bundle root")]

    for path in paths:
        relative_path = path.relative_to(root).as_posix()
        try:
            document = (
                parse_document(path, root, exact_names=True)
                if exact
                else parse_document(path, root)
            )
        except NonConcept:
            findings.append(
                _finding(
                    Severity.WARNING, "OKF002", "Markdown without a concept type", relative_path
                )
            )
            continue
        except OkfError as exc:
            message = str(exc).replace(str(path), relative_path)
            findings.append(_finding(Severity.ERROR, "OKF001", message, relative_path))
            continue

        if not exact and (previous := folded_ids.get(document.concept_id.casefold())):
            findings.append(
                _finding(
                    Severity.ERROR,
                    "OKF001",
                    (
                        "case-folded concept path collision: "
                        f"{previous.concept_id} and {document.concept_id}"
                    ),
                    relative_path,
                )
            )
        else:
            folded_ids[document.concept_id.casefold()] = document
        documents.append(document)

    documents.sort(key=lambda document: document.concept_id)
    return documents, findings


def _lint_indexes(
    root: Path, documents: list[OkfDocument], *, workspace_checks: bool
) -> list[LintFinding]:
    findings: list[LintFinding] = []
    try:
        directories = {root}
        directories.update(
            path for path in bundle_entries(root) if not path_is_symlink(path) and path_is_dir(path)
        )
    except OSError:
        return [_finding(Severity.ERROR, "INDEX001", "cannot scan bundle directories")]

    main = root / "index.md"
    try:
        managed = (
            not path_is_symlink(main)
            and path_is_file(main)
            and index_kind(main.read_text(encoding="utf-8"), "# Knowledge Index") == "managed"
        )
    except (OSError, UnicodeError):
        managed = False
    ordered_directories = sorted(
        directories,
        key=lambda path: path.relative_to(root).as_posix(),
    )
    for directory in ordered_directories:
        relative_directory = directory.relative_to(root)
        child_directories = sorted(
            (
                candidate
                for candidate in directories
                if candidate != root and candidate.parent == directory
            ),
            key=lambda path: path.relative_to(root).as_posix(),
        )
        child_documents = [
            document
            for document in documents
            if PurePosixPath(document.concept_id).parent
            == PurePosixPath(relative_directory.as_posix())
        ]
        index_path = directory / "index.md"
        relative_index = index_path.relative_to(root).as_posix()
        expected = render_index(
            directory,
            relative_directory,
            child_directories,
            child_documents,
        )
        findings.extend(
            _finding(
                Severity.WARNING if problem == "custom index retained" else Severity.ERROR,
                "INDEX001",
                problem,
                relative_index,
            )
            for problem in _index_problems(
                index_path,
                expected,
                is_root=directory == root,
                workspace_checks=workspace_checks,
                managed=managed,
            )
        )
    return findings


def _index_problems(
    path: Path, listing: str, *, is_root: bool, workspace_checks: bool, managed: bool
) -> Iterator[str]:
    """Compare an index with its listing, which may follow bundle metadata in the root."""
    try:
        if not workspace_checks and not any(p.name == "index.md" for p in path.parent.iterdir()):
            return
        if not path_is_file(path) or path_is_symlink(path):
            if workspace_checks and managed:
                yield "missing generated index"
            return
        actual = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        yield "generated index is not readable UTF-8"
        return
    bundle_metadata = split_bundle_metadata(actual)[0] if is_root else ""
    if bundle_metadata and not _is_yaml_mapping(bundle_metadata):
        yield "bundle metadata frontmatter must be a YAML mapping"
    if actual.splitlines()[:1] == ["---"] and not bundle_metadata:
        yield "stale generated index" if not is_root else "unclosed root metadata"
    elif workspace_checks and actual != with_bundle_metadata(bundle_metadata, listing):
        if (
            index_kind(actual, listing.splitlines()[0]) == "custom"
            and len(split_bundle_metadata(actual)[1].strip().splitlines()) > 1
        ):
            yield "custom index retained"
        else:
            yield "stale generated index"


def _is_yaml_mapping(frontmatter_block: str) -> bool:
    lines = frontmatter_block.splitlines()
    try:
        parsed = load_frontmatter("\n".join(lines[1:-1]))
    except (yaml.YAMLError, ValueError, OverflowError, RecursionError):
        # As for a document: PyYAML does not fail with its own errors only.
        return False
    return isinstance(parsed, dict)


def _lint_logs(root: Path, *, exact: bool = False) -> list[LintFinding]:
    findings: list[LintFinding] = []
    try:
        log_paths = sorted(
            (
                path
                for path in bundle_entries(root)
                if (path.name if exact else path.name.casefold()) == "log.md"
                and not path_is_symlink(path)
                and path_is_file(path)
            ),
            key=lambda path: path.relative_to(root).as_posix(),
        )
    except OSError:
        return [_finding(Severity.ERROR, "LOG001", "cannot scan bundle logs")]

    for path in log_paths:
        relative_path = path.relative_to(root).as_posix()
        if path_is_symlink(path) or not path.resolve(strict=False).is_relative_to(
            root.resolve(strict=False)
        ):
            findings.append(
                _finding(Severity.ERROR, "LOG001", "log path escapes bundle", relative_path)
            )
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            findings.append(
                _finding(
                    Severity.ERROR,
                    "LOG001",
                    "log is not readable UTF-8",
                    relative_path,
                )
            )
            continue
        if lines[:1] == ["---"]:
            findings.append(
                _finding(
                    Severity.ERROR, "LOG001", "log must not contain frontmatter", relative_path
                )
            )
        valid_dates: list[date] = []
        for line in lines:
            match = _LOG_HEADING.fullmatch(line)
            if match is None:
                continue
            value = match.group("date")
            try:
                parsed = date.fromisoformat(value)
            except ValueError:
                parsed = None
            if parsed is None or parsed.isoformat() != value:
                findings.append(
                    _finding(
                        Severity.ERROR,
                        "LOG001",
                        f"invalid log date: {value}",
                        relative_path,
                    )
                )
            else:
                valid_dates.append(parsed)
        if any(later > earlier for earlier, later in pairwise(valid_dates)):
            findings.append(
                _finding(
                    Severity.ERROR,
                    "LOG001",
                    "log date headings must be newest-first",
                    relative_path,
                )
            )
    return findings


def _lint_links(
    root: Path,
    documents: list[OkfDocument],
    inventory: Inventory,
) -> tuple[list[LintFinding], dict[str, int]]:
    findings: list[LintFinding] = []
    inbound_counts = {document.concept_id: 0 for document in documents}
    documents_by_path = _by_path(root, documents)
    reported_broken_links: set[tuple[str, str]] = set()

    try:
        bundle = read_bundle_info(root)
    except OkfError:
        bundle = BundleInfo()
    for relative_path, document in documents_by_path.items():
        for field, href, result in references_for(document, bundle=bundle, inventory=inventory):
            target = result.target
            if result.kind in {"hidden", "external", "local"}:
                continue
            if target is not None and (linked_document := documents_by_path.get(target)):
                inbound_counts[linked_document.concept_id] += 1
            elif result.kind in {"invalid", "missing"}:
                key = (document.concept_id, href)
                if key not in reported_broken_links:
                    findings.append(
                        _finding(
                            Severity.WARNING,
                            "LINK001",
                            f"broken internal link: {href}"
                            if field == "body"
                            else f"unresolved {field} reference",
                            relative_path,
                        )
                    )
                    reported_broken_links.add(key)
    return findings, inbound_counts


def _lint_orphans(
    root: Path,
    documents: list[OkfDocument],
    inbound_counts: dict[str, int],
) -> list[LintFinding]:
    return [
        _finding(
            Severity.WARNING,
            "ORPHAN001",
            "concept has no inbound concept links",
            document.path.relative_to(root).as_posix(),
        )
        for document in documents
        if inbound_counts[document.concept_id] == 0
        and document.metadata.type != ConceptType.SYNTHESIS.value
    ]


def _lint_sources(
    wiki_root: Path,
    workspace: BundleWorkspace,
    documents: list[OkfDocument],
    staged_raw: Mapping[str, Path],
) -> tuple[dict[str, _RawSource], list[LintFinding]]:
    sources: dict[str, _RawSource] = {}
    findings: list[LintFinding] = []
    workspace_root = workspace.root
    raw_directory = workspace.raw_dir
    resolved_workspace = workspace_root.resolve(strict=False)

    for document in documents:
        if document.metadata.type != "Source":
            continue
        relative_document = document.path.relative_to(wiki_root).as_posix()
        extra = document.metadata.model_extra or {}
        source_digest = extra.get("source_sha256")
        raw_path_value = extra.get("raw_path")

        valid_digest = (
            isinstance(source_digest, str) and _SHA256.fullmatch(source_digest) is not None
        )
        if not valid_digest:
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    "source_sha256 must be a lowercase 64-character SHA-256 digest",
                    relative_document,
                )
            )

        resource = document.metadata.resource
        if resource is None or _SOURCE_RESOURCE.fullmatch(resource) is None:
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    "resource must be a BundleWalker source SHA-256 URN",
                    relative_document,
                )
            )
        elif valid_digest and resource != f"urn:bundlewalker:source:sha256:{source_digest}":
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    "resource must match source_sha256",
                    relative_document,
                )
            )

        raw_relative = _workspace_relative_path(raw_path_value)
        if raw_relative is None:
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    "raw_path must be a normalized workspace-relative path",
                    relative_document,
                )
            )
            continue
        raw_path = workspace_root.joinpath(*raw_relative.parts)
        if not raw_path.is_relative_to(raw_directory):
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    f"raw_path must be below {_name_in(workspace_root, raw_directory)}/",
                    relative_document,
                )
            )
            continue
        if raw_relative.suffix not in {".md", ".txt"}:
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    "raw_path must identify a .md or .txt file",
                    relative_document,
                )
            )
            continue

        resolved_raw_path = raw_path.resolve(strict=False)
        if not resolved_raw_path.is_relative_to(resolved_workspace):
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    "raw_path escapes workspace",
                    relative_document,
                )
            )
            continue
        raw_path = staged_raw.get(raw_relative.as_posix(), raw_path)
        if path_is_symlink(raw_path) or not path_is_file(raw_path):
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    f"raw_path does not identify a regular file: {raw_relative.as_posix()}",
                    relative_document,
                )
            )
            continue
        try:
            raw_bytes = raw_path.read_bytes()
        except OSError:
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    f"cannot read raw_path: {raw_relative.as_posix()}",
                    relative_document,
                )
            )
            continue
        if valid_digest and sha256(raw_bytes).hexdigest() != source_digest:
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    "source_sha256 does not match raw bytes",
                    relative_document,
                )
            )
        try:
            raw_text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            findings.append(
                _finding(
                    Severity.ERROR,
                    "SOURCE001",
                    "raw source is not UTF-8",
                    relative_document,
                )
            )
            continue
        sources[document.concept_id] = _RawSource(
            line_count=len(raw_text.splitlines()),
        )
    return sources, findings


def verified_line_counts(
    root: Path, workspace: BundleWorkspace, documents: list[OkfDocument]
) -> dict[str, int]:
    sources, findings = _lint_sources(root, workspace, documents, {})
    if has_errors(findings):
        return {}
    return {name: source.line_count for name, source in sources.items()}


def _lint_attribution(
    document: OkfDocument, inventory: Inventory, raw_sources: dict[str, _RawSource]
) -> Iterator[LintFinding]:
    attribution = read_attribution(document)
    owner = document.concept_id + ".md"
    managed = (recorded_generator(document.metadata) or "").startswith("bundlewalker/")
    for issue in attribution.issues:
        fatal = managed and issue != "explanatory footnote has no structured source"
        yield _finding(Severity.ERROR if fatal else Severity.WARNING, "ATTR001", issue, owner)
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
            yield _finding(Severity.ERROR, "ATTR001", "invalid evidence target", owner)
            continue
        if binding.end is not None and (
            key not in raw_sources or binding.end > raw_sources[key].line_count
        ):
            yield _finding(Severity.ERROR, "CITATION001", "invalid raw line range", owner)


def _lint_citations(
    root: Path,
    documents: list[OkfDocument],
    raw_sources: dict[str, _RawSource],
    inventory: Inventory,
) -> list[LintFinding]:
    findings: list[LintFinding] = []
    documents_by_path = _by_path(root, documents)

    for relative_path, document in documents_by_path.items():
        findings.extend(_lint_attribution(document, inventory, raw_sources))
        layout = read_citations(document.body)
        references, malformed_numbers = parse_references(layout.references)
        reference_numbers = [reference.number for reference in references]
        markers = layout.claim_markers(cited=frozenset(reference_numbers))
        marker_numbers = markers.numbers

        findings.extend(
            _finding(
                Severity.ERROR,
                "CITATION001",
                f"citation reference {number} is malformed",
                relative_path,
            )
            for number in malformed_numbers
        )

        if markers.problem is not None:
            findings.append(
                _finding(
                    Severity.ERROR,
                    "CITATION001",
                    "citation markers exceed supported numeric or count limits",
                    relative_path,
                )
            )

        all_numbers = sorted(set(marker_numbers) | set(reference_numbers))
        contiguous_numbers = list(range(1, max(all_numbers) + 1)) if all_numbers else []
        if (
            set(marker_numbers) != set(reference_numbers)
            or len(reference_numbers) != len(set(reference_numbers))
            or all_numbers != contiguous_numbers
        ):
            findings.append(
                _finding(
                    Severity.ERROR,
                    "CITATION001",
                    (
                        "citation markers do not match references: "
                        f"markers={sorted(set(marker_numbers))}, "
                        f"references={sorted(reference_numbers)}"
                    ),
                    relative_path,
                )
            )

        for reference in references:
            resolved = resolve_reference(
                reference.target,
                owner=relative_path,
                field="citation",
                bundle=BundleInfo(),
                inventory=inventory,
            )
            target = (
                documents_by_path.get(resolved.target or "") if resolved.kind == "concept" else None
            )
            if target is None:
                findings.append(
                    _finding(
                        Severity.ERROR,
                        "CITATION001",
                        f"citation {reference.number} does not reference an existing concept",
                        relative_path,
                    )
                )
                continue
            if reference.start_line is None or reference.end_line is None:
                continue
            if target.metadata.type != "Source":
                findings.append(
                    _finding(
                        Severity.ERROR,
                        "CITATION001",
                        f"citation {reference.number} line range does not target a Source concept",
                        relative_path,
                    )
                )
                continue
            raw_source = raw_sources.get(target.concept_id)
            if raw_source is None:
                findings.append(
                    _finding(
                        Severity.ERROR,
                        "CITATION001",
                        f"citation {reference.number} line range cannot be verified",
                        relative_path,
                    )
                )
                continue
            if (
                reference.start_line < 1
                or reference.end_line < reference.start_line
                or reference.end_line > raw_source.line_count
            ):
                findings.append(
                    _finding(
                        Severity.ERROR,
                        "CITATION001",
                        (
                            f"citation {reference.number} line range "
                            f"{reference.start_line}-{reference.end_line} is outside "
                            f"raw source lines 1-{raw_source.line_count}"
                        ),
                        relative_path,
                    )
                )
    return findings


def _by_path(root: Path, documents: list[OkfDocument]) -> dict[str, OkfDocument]:
    return {document.path.relative_to(root).as_posix(): document for document in documents}


def _workspace_relative_path(value: object) -> PurePosixPath | None:
    if not isinstance(value, str) or relative_parts(value) is None:
        return None
    return PurePosixPath(value)


def _name_in(workspace_root: Path, path: Path) -> str:
    """Name a path the way the documents of the workspace would: relative to its root."""
    try:
        return path.relative_to(workspace_root).as_posix()
    except ValueError:
        return path.as_posix()


def _finding(
    severity: Severity,
    code: str,
    message: str,
    path: str | None = None,
) -> LintFinding:
    return LintFinding(
        origin=FindingOrigin.DETERMINISTIC,
        severity=severity,
        code=code,
        message=_bounded_finding_text(message, MAX_LINT_MESSAGE_CHARACTERS),
        path=(_bounded_finding_text(path, MAX_LINT_PATH_CHARACTERS) if path is not None else None),
    )


def _bounded_finding_text(value: str, maximum: int) -> str:
    if len(value) <= maximum:
        return value
    return f"{value[: maximum - 1]}…"
