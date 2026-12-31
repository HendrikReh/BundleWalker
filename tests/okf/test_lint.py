# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import hashlib
import os
import shutil
import stat
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import pytest
import yaml

from bundlewalker.domain import (
    MAX_LINT_MESSAGE_CHARACTERS,
    MAX_LINT_PATH_CHARACTERS,
    FindingOrigin,
    LintFinding,
    OkfDocument,
    Severity,
)
from bundlewalker.okf import lint_pages
from bundlewalker.okf import markdown as markdown_module
from bundlewalker.okf.derived import prepend_log_entry, regenerate_indexes
from bundlewalker.okf.documents import parse_document
from bundlewalker.okf.findings import finding
from bundlewalker.okf.lint import has_errors, lint_bundle
from tests.other_programs import add_files_of_other_programs

FIXTURE = Path(__file__).parents[1] / "fixtures" / "wiki-valid"


def _copy_fixture(tmp_path: Path) -> Path:
    root = tmp_path / "wiki"
    shutil.copytree(FIXTURE, root)
    return root


def _write_concept(
    root: Path,
    concept_id: str,
    metadata: dict[str, Any],
    body: str,
) -> None:
    path = root / f"{concept_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    frontmatter = yaml.safe_dump(metadata, sort_keys=False, allow_unicode=True)
    path.write_text(f"---\n{frontmatter}---\n{body}", encoding="utf-8")


def _findings_with_code(findings: list[LintFinding], code: str) -> list[LintFinding]:
    return [finding for finding in findings if finding.code == code]


def test_valid_bundle_has_no_findings(tmp_path: Path) -> None:
    assert lint_bundle(_copy_fixture(tmp_path)) == []


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("---\ntype: Topic\n", "missing frontmatter"),
        ("---\ntype: [\n---\n", "invalid frontmatter"),
        ("---\ntype: Topic\ncreated: !!timestamp 2026-02-30\n---\n", "invalid frontmatter"),
        (
            "---\ntype: Topic\nextra: " + "[" * 5_000 + "]" * 5_000 + "\n---\n",
            "frontmatter is nested too deeply",
        ),
    ],
    ids=["unclosed front matter", "invalid YAML", "impossible date", "nested too deeply"],
)
def test_parse_failures_are_aggregated_as_okf_errors(
    tmp_path: Path,
    content: str,
    message: str,
) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    (root / "broken.md").write_text(content, encoding="utf-8")

    findings = _findings_with_code(lint_bundle(root), "OKF001")

    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert findings[0].path == "broken.md"
    assert message in findings[0].message


def test_case_folded_concept_collision_is_an_okf_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "wiki"
    metadata = {"type": "Topic", "title": "One", "description": "A concept."}
    _write_concept(root, "topics/first", metadata, "\n# One\n")
    _write_concept(root, "topics/second", metadata, "\n# Two\n")
    regenerate_indexes(root)
    real_parse_document = lint_pages.parse_document_bytes

    def parse_with_collision(path: Path, relative: Path, content: bytes) -> OkfDocument:
        document = real_parse_document(path, relative, content)
        concept_id = "topics/Straße" if path.stem == "first" else "topics/STRASSE"
        return document.model_copy(update={"concept_id": concept_id})

    monkeypatch.setattr(lint_pages, "parse_document_bytes", parse_with_collision)

    collisions = _findings_with_code(lint_bundle(root), "OKF001")

    assert len(collisions) == 1
    assert collisions[0].severity is Severity.ERROR
    assert "collision" in collisions[0].message
    assert collisions[0].path == "topics/second.md"


@pytest.mark.parametrize(
    ("relative_path", "replacement", "message"),
    [
        ("index.md", "# Stale\n", "stale"),
        ("topics/index.md", None, "missing"),
    ],
)
def test_stale_and_missing_indexes_are_errors(
    tmp_path: Path,
    relative_path: str,
    replacement: str | None,
    message: str,
) -> None:
    root = _copy_fixture(tmp_path)
    path = root / relative_path
    if replacement is None:
        path.unlink()
    else:
        path.write_text(replacement, encoding="utf-8")

    findings = _findings_with_code(lint_bundle(root), "INDEX001")

    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert findings[0].path == relative_path
    assert message in findings[0].message


def test_root_index_bundle_metadata_is_accepted(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    index_path = root / "index.md"
    listing = index_path.read_text(encoding="utf-8")
    index_path.write_text(
        f'---\nokf_version: "0.3"\ntitle: Fixture bundle\nx-acme-owner: data\n---\n\n{listing}',
        encoding="utf-8",
    )

    assert lint_bundle(root) == []


def test_stale_listing_below_bundle_metadata_is_an_error(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    (root / "index.md").write_text(
        '---\nokf_version: "0.3"\n---\n\n# Stale\n',
        encoding="utf-8",
    )

    findings = _findings_with_code(lint_bundle(root), "INDEX001")

    assert [(finding.path, finding.message) for finding in findings] == [
        ("index.md", "stale generated index")
    ]


@pytest.mark.parametrize(
    "bundle_metadata",
    [
        "---\n- not\n- a mapping\n---\n",
        "---\ntitle: [unclosed\n---\n",
        "---\n---\n",
        # PyYAML fails on these with errors that are not its own.
        pytest.param("---\nreviewed: !!timestamp 2026-02-30\n---\n", id="impossible-date"),
        pytest.param(f"---\nsize: {'9' * 5_000}\n---\n", id="integer-too-long"),
        pytest.param(f"---\nnested: {'[' * 5_000}\n---\n", id="nested-too-deeply"),
    ],
)
def test_root_index_bundle_metadata_must_be_a_yaml_mapping(
    tmp_path: Path,
    bundle_metadata: str,
) -> None:
    root = _copy_fixture(tmp_path)
    index_path = root / "index.md"
    listing = index_path.read_text(encoding="utf-8")
    index_path.write_text(f"{bundle_metadata}\n{listing}", encoding="utf-8")

    findings = _findings_with_code(lint_bundle(root), "INDEX001")

    assert [(finding.severity, finding.path, finding.message) for finding in findings] == [
        (Severity.ERROR, "index.md", "bundle metadata frontmatter must be a YAML mapping")
    ]


def test_subdirectory_index_frontmatter_is_a_stale_index(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    index_path = root / "topics" / "index.md"
    listing = index_path.read_text(encoding="utf-8")
    index_path.write_text(f"---\ntitle: Topics\n---\n\n{listing}", encoding="utf-8")

    findings = _findings_with_code(lint_bundle(root), "INDEX001")

    assert [(finding.path, finding.message) for finding in findings] == [
        ("topics/index.md", "stale generated index")
    ]


def test_a_bundle_that_is_not_there_is_one_finding(tmp_path: Path) -> None:
    findings = lint_bundle(tmp_path / "wiki")

    assert [(finding.code, finding.severity, finding.message) for finding in findings] == [
        ("OKF001", Severity.ERROR, "bundle root is not a directory")
    ]


def test_a_bundle_whose_root_is_a_link_is_one_finding(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    linked = tmp_path / "linked"
    linked.symlink_to(root, target_is_directory=True)

    findings = lint_bundle(linked)

    assert [(finding.code, finding.severity, finding.message) for finding in findings] == [
        ("PATH001", Severity.ERROR, "bundle root must not be a symbolic link")
    ]


def test_a_log_that_is_not_text_is_an_error(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    (root / "log.md").write_bytes(b"# Knowledge Update Log\n\xff\n")

    findings = _findings_with_code(lint_bundle(root), "LOG001")

    assert [(finding.severity, finding.path, finding.message) for finding in findings] == [
        (Severity.ERROR, "log.md", "log is not readable UTF-8")
    ]


def test_invalid_log_date_is_an_error(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    (root / "log.md").write_text(
        "# Knowledge Update Log\n\n## 2026-02-30\n\n* **Update**: Impossible.\n",
        encoding="utf-8",
    )

    findings = _findings_with_code(lint_bundle(root), "LOG001")

    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert findings[0].path == "log.md"
    assert "2026-02-30" in findings[0].message


@pytest.mark.parametrize(
    ("headings", "chronology_error"),
    [
        (["2026-07-16", "2026-07-15"], False),
        (["2026-07-16", "2026-07-16"], False),
        (["2026-07-15", "2026-07-16"], True),
    ],
)
def test_log_dates_are_newest_first(
    tmp_path: Path,
    headings: list[str],
    chronology_error: bool,
) -> None:
    root = _copy_fixture(tmp_path)
    sections = "\n".join(f"## {value}\n\n* **Update**: Entry.\n" for value in headings)
    (root / "log.md").write_text(f"# Knowledge Update Log\n\n{sections}", encoding="utf-8")

    chronology = [
        finding
        for finding in _findings_with_code(lint_bundle(root), "LOG001")
        if "newest-first" in finding.message
    ]

    assert bool(chronology) is chronology_error


def test_malformed_log_date_does_not_create_a_second_chronology_error(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    (root / "log.md").write_text(
        "# Knowledge Update Log\n\n## not-a-date\n\n* **Update**: Entry.\n"
        "\n## 2026-07-16\n\n* **Update**: Entry.\n",
        encoding="utf-8",
    )

    log_findings = _findings_with_code(lint_bundle(root), "LOG001")

    assert len(log_findings) == 1
    assert "invalid log date" in log_findings[0].message


@pytest.mark.parametrize("target_kind", ["escaping", "internal", "broken"])
def test_lint_reports_directory_symlinks_without_following_them(
    tmp_path: Path,
    target_kind: str,
) -> None:
    root = _copy_fixture(tmp_path)
    link = root / "linked"
    if target_kind == "escaping":
        target = tmp_path / "outside"
        target.mkdir()
    elif target_kind == "internal":
        target = root / "topics"
    else:
        target = tmp_path / "missing"
    link.symlink_to(target, target_is_directory=True)

    path_findings = _findings_with_code(lint_bundle(root), "PATH001")

    assert [(finding.path, finding.severity) for finding in path_findings] == [
        ("linked", Severity.ERROR)
    ]
    assert "symbolic link" in path_findings[0].message


def test_lint_reports_fifo_without_opening_or_blocking_on_it(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    fifo = root / "unexpected.pipe"
    os.mkfifo(fifo)

    path_findings = _findings_with_code(lint_bundle(root), "PATH001")

    assert [(finding.path, finding.severity) for finding in path_findings] == [
        ("unexpected.pipe", Severity.ERROR)
    ]
    assert "regular file" in path_findings[0].message


@pytest.mark.skipif(os.geteuid() == 0, reason="the superuser can enter every directory")
@pytest.mark.parametrize("directory", ["topics", "."])
@pytest.mark.parametrize("mode", [0o000, 0o400, 0o100])
def test_lint_reports_a_directory_that_it_cannot_read(
    tmp_path: Path,
    directory: str,
    mode: int,
) -> None:
    root = _copy_fixture(tmp_path)
    locked = root / directory
    readable = stat.S_IMODE(locked.stat().st_mode)
    locked.chmod(mode)
    try:
        findings = lint_bundle(root)
    finally:
        locked.chmod(readable)

    path_findings = _findings_with_code(findings, "PATH001")
    assert path_findings
    assert all(finding.severity is Severity.ERROR for finding in path_findings)


def test_lint_passes_over_what_other_programs_keep_in_a_wiki(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    add_files_of_other_programs(root)
    # Not even a named pipe or a log of its own matters where another program keeps its files.
    os.mkfifo(root / ".obsidian" / "plugins" / "dataview" / "requests.pipe")
    (root / ".obsidian" / "log.md").write_text("## not a date\n", encoding="utf-8")

    assert lint_bundle(root) == []


def test_a_link_into_the_files_of_another_program_is_not_checked(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    agents = root / "topics" / "agents.md"
    agents.write_text(
        agents.read_text(encoding="utf-8")
        + "\nSee the [sketch](/.attachments/sketch.png)"
        + " and the [settings](../.obsidian/app.json).\n",
        encoding="utf-8",
    )

    assert _findings_with_code(lint_bundle(root), "LINK001") == []


def test_lint_reports_file_symlink_without_parsing_its_target(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    outside = tmp_path / "outside.md"
    outside.write_text("# No frontmatter\n", encoding="utf-8")
    (root / "linked.md").symlink_to(outside)

    findings = lint_bundle(root)

    assert any(finding.code == "PATH001" and finding.path == "linked.md" for finding in findings)
    assert not any(finding.code == "OKF001" and finding.path == "linked.md" for finding in findings)


def test_lint_looks_for_the_target_of_links_once_and_for_no_concept(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "wiki"
    looked_at: list[str] = []
    lstat = Path.lstat

    def counting_lstat(path: Path) -> os.stat_result:
        looked_at.append(path.name)
        return lstat(path)

    monkeypatch.setattr(Path, "lstat", counting_lstat)

    def lint_with(links: str) -> Counter[str]:
        for name in ("one", "two"):
            metadata = {"type": "Topic", "title": name, "description": f"Page {name}."}
            _write_concept(root, f"topics/{name}", metadata, links)
        (root / "topics" / "picture.png").write_bytes(b"picture")
        regenerate_indexes(root)
        looked_at.clear()
        findings = lint_bundle(root)
        assert {finding.code for finding in findings} <= {"LINK001", "ORPHAN001"}
        return Counter(looked_at)

    without_links = lint_with("No links.\n")
    links = "[1](one.md) [2](two.md) [picture](picture.png) [missing](missing.md)\n"

    assert lint_with(links * 5) - without_links == Counter()


def test_internal_links_do_not_follow_a_symlinked_directory(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    (root / "linked").symlink_to(root / "topics", target_is_directory=True)
    agents = root / "topics" / "agents.md"
    agents.write_text(
        agents.read_text(encoding="utf-8").replace(
            "[Agents](/topics/agents.md)", "[Agents](/linked/agents.md)"
        ),
        encoding="utf-8",
    )

    findings = lint_bundle(root)

    assert any(finding.code == "PATH001" and finding.path == "linked" for finding in findings)
    assert any(
        finding.code == "LINK001" and "/linked/agents.md" in finding.message for finding in findings
    )


def test_broken_internal_link_is_a_warning(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    agents = root / "topics" / "agents.md"
    agents.write_text(
        agents.read_text(encoding="utf-8").replace(
            "[Agents](/topics/agents.md)", "[Missing](/topics/missing.md)"
        ),
        encoding="utf-8",
    )

    findings = _findings_with_code(lint_bundle(root), "LINK001")

    assert len(findings) == 1
    assert findings[0].severity is Severity.WARNING
    assert findings[0].path == "topics/agents.md"
    assert "/topics/missing.md" in findings[0].message


def _link_findings(tmp_path: Path, href: str) -> list[str]:
    root = _copy_fixture(tmp_path)
    agents = root / "topics" / "agents.md"
    agents.write_text(
        agents.read_text(encoding="utf-8").replace(
            "[Agents](/topics/agents.md)", f"[Agents](/topics/agents.md) and [a link]({href})"
        ),
        encoding="utf-8",
    )
    return [finding.message for finding in _findings_with_code(lint_bundle(root), "LINK001")]


@pytest.mark.parametrize(
    "href",
    [
        "https://example.com/missing.md",
        "//example.com/missing.md",
        "mailto:missing.md",
        "#missing",
        "/topics/",
        "/topics",
        "../topics/",
        "agents.md#missing",
        "agents.md?missing",
        "%61gents.md",
    ],
)
def test_a_link_that_leaves_the_bundle_or_leads_to_something_is_no_finding(
    tmp_path: Path, href: str
) -> None:
    assert _link_findings(tmp_path, href) == []


@pytest.mark.parametrize(
    "href",
    ["missing.md", "/missing/", "../../outside.md", "/../outside.md"],
)
def test_a_link_that_leads_to_nothing_in_the_bundle_is_broken(tmp_path: Path, href: str) -> None:
    (tmp_path / "outside.md").write_text("# Outside the bundle\n", encoding="utf-8")

    assert _link_findings(tmp_path, href) == [f"broken internal link: {href}"]


def test_very_long_broken_link_is_reported_with_bounded_message(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    agents = root / "topics" / "agents.md"
    href = "/" + "x" * 9_000 + ".md"
    agents.write_text(
        agents.read_text(encoding="utf-8").replace(
            "[Agents](/topics/agents.md)", f"[Missing]({href})"
        ),
        encoding="utf-8",
    )

    findings = _findings_with_code(lint_bundle(root), "LINK001")

    assert len(findings) == 1
    assert len(findings[0].message) == MAX_LINT_MESSAGE_CHARACTERS
    assert findings[0].message.endswith("…")


def test_deterministic_finding_bounds_untrusted_path_and_message() -> None:
    bounded = finding(
        Severity.ERROR,
        "TEST001",
        "m" * (MAX_LINT_MESSAGE_CHARACTERS + 1_000),
        "p" * (MAX_LINT_PATH_CHARACTERS + 1_000),
    )

    assert len(bounded.message) == MAX_LINT_MESSAGE_CHARACTERS
    assert bounded.message.endswith("…")
    assert bounded.path is not None
    assert len(bounded.path) == MAX_LINT_PATH_CHARACTERS
    assert bounded.path.endswith("…")


def test_malformed_internal_target_does_not_abort_other_lint_passes(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    agents = root / "topics" / "agents.md"
    agents.write_text(
        agents.read_text(encoding="utf-8").replace("[Agents](/topics/agents.md)", "[bad](%00)"),
        encoding="utf-8",
    )
    (root / "log.md").write_text(
        "# Knowledge Update Log\n\n## 2026-02-30\n\n* **Update**: Impossible.\n",
        encoding="utf-8",
    )

    findings = lint_bundle(root)

    assert any(
        finding.code == "LINK001"
        and finding.path == "topics/agents.md"
        and "%00" in finding.message
        for finding in findings
    )
    assert any(finding.code == "LOG001" and finding.path == "log.md" for finding in findings)


def test_concept_without_inbound_concept_links_is_an_orphan_warning(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    _write_concept(
        root,
        "topics/orphan",
        {"type": "Source", "title": "Orphan", "description": "No inbound links."},
        "\n# Orphan\n",
    )
    regenerate_indexes(root)

    findings = _findings_with_code(lint_bundle(root), "ORPHAN001")

    assert [(finding.path, finding.severity) for finding in findings] == [
        ("topics/orphan.md", Severity.WARNING)
    ]


def test_synthesis_without_inbound_links_is_not_an_orphan(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    _write_concept(
        root,
        "syntheses/terminal-answer",
        {
            "type": "Synthesis",
            "title": "Terminal answer",
            "description": "A saved cited answer.",
        },
        "\n# Terminal answer\n\n[Agents](/topics/agents.md)\n",
    )
    _write_concept(
        root,
        "topics/unreferenced",
        {
            "type": "Topic",
            "title": "Unreferenced",
            "description": "No inbound links.",
        },
        "\n# Unreferenced\n\n[Agents](/topics/agents.md)\n",
    )
    regenerate_indexes(root)

    findings = _findings_with_code(lint_bundle(root), "ORPHAN001")

    assert [(finding.path, finding.severity) for finding in findings] == [
        ("topics/unreferenced.md", Severity.WARNING)
    ]


def test_unknown_types_and_extra_metadata_are_accepted(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    agents = root / "topics" / "agents.md"
    agents.write_text(
        agents.read_text(encoding="utf-8")
        .replace("type: Topic", "type: Experimental")
        .replace("title: Agents", "title: Agents\nowner: Hendrik"),
        encoding="utf-8",
    )
    regenerate_indexes(root)

    assert lint_bundle(root) == []


def test_findings_are_sorted_by_severity_code_path_and_message(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    (root / "index.md").write_text("stale\n", encoding="utf-8")
    agents = root / "topics" / "agents.md"
    agents.write_text(
        agents.read_text(encoding="utf-8").replace(
            "[Agents](/topics/agents.md)", "[Missing](/z-missing.md)"
        ),
        encoding="utf-8",
    )

    findings = lint_bundle(root)
    severity_order = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}
    keys = [
        (
            severity_order[finding.severity],
            finding.code,
            finding.path or "",
            finding.message,
        )
        for finding in findings
    ]

    assert keys == sorted(keys)


def test_has_errors_only_matches_error_severity() -> None:
    warning = LintFinding(
        origin=FindingOrigin.DETERMINISTIC,
        severity=Severity.WARNING,
        code="TEST001",
        message="Warning only.",
    )
    error = warning.model_copy(update={"severity": Severity.ERROR})

    assert not has_errors([warning])
    assert has_errors([warning, error])


@dataclass(frozen=True, slots=True)
class _Workspace:
    """What lint needs to know about a workspace: its root and where it keeps raw sources."""

    root: Path
    raw: str = "raw"

    @property
    def raw_dir(self) -> Path:
        return self.root / self.raw


def _make_workspace_bundle(tmp_path: Path) -> tuple[Path, Path, dict[str, Any]]:
    workspace = tmp_path / "workspace"
    wiki = workspace / "wiki"
    raw_path = workspace / "raw" / "source.txt"
    raw_path.parent.mkdir(parents=True)
    raw_bytes = b"line one\nline two\n"
    raw_path.write_bytes(raw_bytes)
    digest = hashlib.sha256(raw_bytes).hexdigest()
    source_metadata: dict[str, Any] = {
        "type": "Source",
        "title": "Source",
        "description": "Raw evidence.",
        "resource": f"urn:bundlewalker:source:sha256:{digest}",
        "source_sha256": digest,
        "raw_path": "raw/source.txt",
    }
    _write_concept(
        wiki,
        "sources/source",
        source_metadata,
        "\n# Source\n\nSee [Agents](/topics/agents.md).\n",
    )
    _write_concept(
        wiki,
        "topics/agents",
        {"type": "Topic", "title": "Agents", "description": "Agent notes."},
        (
            "\n# Agents\n\nA claim [1].\n\n# Citations\n\n"
            "[1] [Source](/sources/source.md) — raw lines 1\N{EN DASH}2\n"
        ),
    )
    regenerate_indexes(wiki)
    prepend_log_entry(
        wiki,
        "Created the fixture.",
        date=datetime(2026, 7, 15, tzinfo=UTC),
        kind="Initialization",
    )
    return workspace, wiki, source_metadata


def _source_findings(workspace: Path, wiki: Path, metadata: dict[str, Any]) -> list[str]:
    """Return what lint says about the Source document once it has other metadata."""
    _write_concept(
        wiki,
        "sources/source",
        metadata,
        "\n# Source\n\nSee [Agents](/topics/agents.md).\n",
    )
    regenerate_indexes(wiki)
    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "SOURCE001")
    assert all(
        (finding.severity, finding.path) == (Severity.ERROR, "sources/source.md")
        for finding in findings
    )
    return [finding.message for finding in findings]


def test_valid_workspace_extensions_and_citations_have_no_findings(tmp_path: Path) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)

    assert lint_bundle(wiki, _Workspace(workspace)) == []


def test_a_bundle_that_is_reached_through_a_link_has_the_same_findings(tmp_path: Path) -> None:
    """Every concept looked like an orphan there, and every citation like one of nothing."""
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    linked = tmp_path / "linked"
    linked.symlink_to(workspace, target_is_directory=True)

    assert lint_bundle(linked / wiki.name, _Workspace(linked)) == []


def test_a_raw_source_that_is_still_staged_is_read_where_it_is(tmp_path: Path) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    staged = tmp_path / "raw-source"
    (workspace / "raw" / "source.txt").rename(staged)

    missing = lint_bundle(wiki, _Workspace(workspace))
    found = lint_bundle(wiki, _Workspace(workspace), staged_raw={"raw/source.txt": staged})
    staged.write_bytes(b"different bytes\n")
    changed = lint_bundle(wiki, _Workspace(workspace), staged_raw={"raw/source.txt": staged})

    assert [finding.message for finding in _findings_with_code(missing, "SOURCE001")] == [
        "raw_path does not identify a regular file: raw/source.txt"
    ]
    assert found == []
    assert [finding.message for finding in _findings_with_code(changed, "SOURCE001")] == [
        "source_sha256 does not match raw bytes"
    ]


@pytest.mark.parametrize("field", ["resource", "source_sha256", "raw_path"])
def test_source_extension_fields_are_required(
    tmp_path: Path,
    field: str,
) -> None:
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    metadata.pop(field)
    _write_concept(
        wiki,
        "sources/source",
        metadata,
        "\n# Source\n\nSee [Agents](/topics/agents.md).\n",
    )
    regenerate_indexes(wiki)

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "SOURCE001")

    assert len(findings) == 1
    assert field in findings[0].message
    assert all(finding.severity is Severity.ERROR for finding in findings)


def test_the_resource_of_a_source_names_the_digest_that_the_source_names(tmp_path: Path) -> None:
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    metadata["resource"] = f"urn:bundlewalker:source:sha256:{'0' * 64}"

    assert _source_findings(workspace, wiki, metadata) == ["resource must match source_sha256"]


def test_a_raw_source_is_markdown_or_text(tmp_path: Path) -> None:
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    (workspace / "raw" / "source.txt").rename(workspace / "raw" / "source.pdf")
    metadata["raw_path"] = "raw/source.pdf"

    assert _source_findings(workspace, wiki, metadata) == [
        "raw_path must identify a .md or .txt file"
    ]


def test_a_raw_source_that_is_not_text_is_an_error(tmp_path: Path) -> None:
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    content = b"line one\n\xff\n"
    (workspace / "raw" / "source.txt").write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    metadata["source_sha256"] = digest
    metadata["resource"] = f"urn:bundlewalker:source:sha256:{digest}"

    assert _source_findings(workspace, wiki, metadata) == ["raw source is not UTF-8"]


@pytest.mark.skipif(os.geteuid() == 0, reason="the superuser can read every file")
def test_a_raw_source_that_cannot_be_read_is_an_error(tmp_path: Path) -> None:
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    (workspace / "raw" / "source.txt").chmod(0)

    assert _source_findings(workspace, wiki, metadata) == ["cannot read raw_path: raw/source.txt"]


@pytest.mark.parametrize("linked", ["file", "directory"])
def test_a_raw_source_outside_the_workspace_is_not_read_through_a_link(
    tmp_path: Path, linked: str
) -> None:
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    raw = workspace / "raw"
    if linked == "file":
        (raw / "source.txt").rename(outside / "source.txt")
        (raw / "source.txt").symlink_to(outside / "source.txt")
    else:
        raw.rename(outside / "raw")
        raw.symlink_to(outside / "raw", target_is_directory=True)

    assert _source_findings(workspace, wiki, metadata) == ["raw_path escapes workspace"]


def test_a_raw_source_that_is_a_link_in_the_workspace_is_no_regular_file(tmp_path: Path) -> None:
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    (workspace / "raw" / "source.txt").rename(workspace / "raw" / "original.txt")
    (workspace / "raw" / "source.txt").symlink_to("original.txt")

    assert _source_findings(workspace, wiki, metadata) == [
        "raw_path does not identify a regular file: raw/source.txt"
    ]


def test_source_raw_path_cannot_escape_workspace(tmp_path: Path) -> None:
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    metadata["raw_path"] = "../outside.txt"
    _write_concept(
        wiki,
        "sources/source",
        metadata,
        "\n# Source\n\nSee [Agents](/topics/agents.md).\n",
    )
    regenerate_indexes(wiki)

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "SOURCE001")

    assert any(
        "raw_path" in finding.message and "workspace" in finding.message for finding in findings
    )


def test_source_raw_path_must_be_below_raw_directory(tmp_path: Path) -> None:
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    other_path = workspace / "elsewhere" / "source.txt"
    other_path.parent.mkdir()
    shutil.copyfile(workspace / "raw" / "source.txt", other_path)
    metadata["raw_path"] = "elsewhere/source.txt"
    _write_concept(
        wiki,
        "sources/source",
        metadata,
        "\n# Source\n\nSee [Agents](/topics/agents.md).\n",
    )
    regenerate_indexes(wiki)

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "SOURCE001")

    assert len(findings) == 1
    assert "raw_path must be below raw/" in findings[0].message


@pytest.mark.parametrize(
    "configuration_file",
    [None, 'raw_dir = "elsewhere"\n', "raw_dir = ["],
    ids=["no file", "a file that names another directory", "a file that cannot be parsed"],
)
def test_the_raw_directory_is_the_one_of_the_workspace_that_lint_is_given(
    tmp_path: Path,
    configuration_file: str | None,
) -> None:
    """Lint is told where the raw sources are and reads no configuration file to find out."""
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    (workspace / "kept").mkdir()
    (workspace / "raw").rename(workspace / "kept" / "archive")
    metadata["raw_path"] = "kept/archive/source.txt"
    _write_concept(
        wiki,
        "sources/source",
        metadata,
        "\n# Source\n\nSee [Agents](/topics/agents.md).\n",
    )
    regenerate_indexes(wiki)
    if configuration_file is not None:
        (workspace / "bundlewalker.toml").write_text(configuration_file, encoding="utf-8")

    in_the_archive = lint_bundle(wiki, _Workspace(workspace, raw="kept/archive"))
    in_raw = lint_bundle(wiki, _Workspace(workspace))

    assert in_the_archive == []
    assert [finding.message for finding in _findings_with_code(in_raw, "SOURCE001")] == [
        "raw_path must be below raw/"
    ]


def test_a_raw_directory_outside_the_workspace_is_named_as_it_is(tmp_path: Path) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()

    findings = _findings_with_code(
        lint_bundle(wiki, _Workspace(workspace, raw=str(outside))),
        "SOURCE001",
    )

    assert [finding.message for finding in findings] == [f"raw_path must be below {outside}/"]


@pytest.mark.parametrize(
    "raw_path",
    ["raw/sou\x00rce.txt", "raw\x00/source.txt", "raw/\x00"],
)
def test_a_raw_path_that_no_file_system_takes_is_a_finding(tmp_path: Path, raw_path: str) -> None:
    """Lint ended in an error of the operating system, so nothing named the document."""
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    metadata["raw_path"] = raw_path
    _write_concept(
        wiki,
        "sources/source",
        metadata,
        "\n# Source\n\nSee [Agents](/topics/agents.md).\n",
    )
    regenerate_indexes(wiki)

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "SOURCE001")

    assert [(finding.path, finding.message) for finding in findings] == [
        ("sources/source.md", "raw_path must be a normalized workspace-relative path")
    ]


def test_source_digest_must_match_raw_bytes(tmp_path: Path) -> None:
    workspace, wiki, metadata = _make_workspace_bundle(tmp_path)
    wrong_digest = "0" * 64
    metadata["source_sha256"] = wrong_digest
    metadata["resource"] = f"urn:bundlewalker:source:sha256:{wrong_digest}"
    _write_concept(
        wiki,
        "sources/source",
        metadata,
        "\n# Source\n\nSee [Agents](/topics/agents.md).\n",
    )
    regenerate_indexes(wiki)

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "SOURCE001")

    assert any("does not match raw bytes" in finding.message for finding in findings)


def test_citation_markers_must_match_references(tmp_path: Path) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    topic = wiki / "topics" / "agents.md"
    topic.write_text(
        topic.read_text(encoding="utf-8").replace("A claim [1].", "A claim [2]."),
        encoding="utf-8",
    )

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "CITATION001")

    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert findings[0].path == "topics/agents.md"
    assert "markers" in findings[0].message and "references" in findings[0].message


@pytest.mark.parametrize(
    "markers",
    ["[1] and [0]", "[1] and [101]", f"[1] and [{'9' * 5_000}]", "[1] " * 1_001],
    ids=["zero", "above-the-largest-number", "5000-digits", "1001-markers"],
)
def test_citation_markers_beyond_the_limits_are_one_finding(tmp_path: Path, markers: str) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    topic = wiki / "topics" / "agents.md"
    topic.write_text(
        topic.read_text(encoding="utf-8").replace("A claim [1].", f"A claim {markers}."),
        encoding="utf-8",
    )

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "CITATION001")

    assert [(finding.severity, finding.path, finding.message) for finding in findings] == [
        (
            Severity.ERROR,
            "topics/agents.md",
            "citation markers exceed supported numeric or count limits",
        )
    ]


FENCE = "```"


def _replace_claim(wiki: Path, claims: str) -> None:
    topic = wiki / "topics" / "agents.md"
    text = topic.read_text(encoding="utf-8")
    assert text.count("A claim [1].") == 1
    topic.write_text(text.replace("A claim [1].", claims), encoding="utf-8")


@pytest.mark.parametrize(
    "claims",
    [
        f"A claim [1].\n\n{FENCE}python\nfirst = rows[0]\nlast = rows[101]\n{FENCE}",
        "A claim [1] about `sys.argv[0]` and `rows[3]`.",
        "A claim [1].\n\n    buffer[4096] = 0",
        f"A claim [1].\n\n{FENCE}\n" + "rows[7] = 0\n" * 1_001 + FENCE,
    ],
    ids=["fence", "spans", "indented", "many"],
)
def test_a_bracketed_number_in_code_is_no_citation_marker(tmp_path: Path, claims: str) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    _replace_claim(wiki, claims)

    assert _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "CITATION001") == []


def test_a_citations_heading_that_a_code_block_shows_is_part_of_the_code(tmp_path: Path) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    _replace_claim(
        wiki,
        f"A claim [1].\n\n{FENCE}markdown\n# Citations\n\n[1] an example of the section\n{FENCE}",
    )

    assert _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "CITATION001") == []


def test_a_document_without_citations_may_show_a_citations_section_in_code(tmp_path: Path) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    topic = wiki / "topics" / "agents.md"
    text = topic.read_text(encoding="utf-8")
    claims_end = text.index("A claim [1].")
    topic.write_text(
        text[:claims_end]
        + "See [the source](/sources/source.md).\n\n"
        + f"{FENCE}markdown\n# Citations\n\n[1] an example of the section\n{FENCE}\n",
        encoding="utf-8",
    )

    assert _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "CITATION001") == []


def test_a_citation_that_is_marked_only_in_code_is_accepted_as_before(tmp_path: Path) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    _replace_claim(wiki, f"A claim.\n\n{FENCE}python\nvalue = compute()  # [1]\n{FENCE}")

    assert _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "CITATION001") == []


def test_citations_below_a_code_block_that_was_never_closed_are_read_as_before(
    tmp_path: Path,
) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    _replace_claim(wiki, f"A claim [1].\n\n{FENCE}python\nfirst = rows[0]")

    findings = lint_bundle(wiki, _Workspace(workspace))

    assert _findings_with_code(findings, "CITATION001") == []


def test_a_reference_that_nothing_marks_is_still_an_error(tmp_path: Path) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    _replace_claim(wiki, "A claim about `rows[2]`.")

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "CITATION001")

    assert [finding.message for finding in findings] == [
        "citation markers do not match references: markers=[], references=[1]"
    ]


def test_lint_parses_the_markdown_of_a_body_once_for_its_links_and_its_citations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    bodies = {
        parse_document(path, wiki).body
        for path in (wiki / "sources" / "source.md", wiki / "topics" / "agents.md")
    }
    parsed: list[str] = []
    real_read = markdown_module._read  # pyright: ignore[reportPrivateUsage]

    def recording_read(markdown: str) -> markdown_module.MarkdownReading:
        parsed.append(markdown)
        return real_read(markdown)

    monkeypatch.setattr(markdown_module, "_read", recording_read)

    assert lint_bundle(wiki, _Workspace(workspace)) == []
    assert lint_bundle(wiki, _Workspace(workspace)) == []

    assert len(bodies) == 2
    assert sorted(parsed) == sorted(bodies)


def test_malformed_citation_target_is_a_link_warning_and_citation_error(
    tmp_path: Path,
) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    topic = wiki / "topics" / "agents.md"
    topic.write_text(
        topic.read_text(encoding="utf-8").replace("/sources/source.md", "%00"),
        encoding="utf-8",
    )

    findings = lint_bundle(wiki, _Workspace(workspace))

    assert any(
        finding.code == "LINK001" and finding.path == "topics/agents.md" for finding in findings
    )
    assert any(
        finding.code == "CITATION001"
        and finding.path == "topics/agents.md"
        and "does not reference an existing concept" in finding.message
        for finding in findings
    )


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ("/topics/agents.md", "citation 1 line range does not target a Source concept"),
        ("/topics/missing.md", "citation 1 does not reference an existing concept"),
        ("//[not-an-address/a.md", "citation 1 does not reference an existing concept"),
    ],
)
def test_citation_line_ranges_need_a_source(tmp_path: Path, target: str, message: str) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    topic = wiki / "topics" / "agents.md"
    topic.write_text(
        topic.read_text(encoding="utf-8").replace("/sources/source.md", target),
        encoding="utf-8",
    )

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "CITATION001")

    assert [(finding.path, finding.message) for finding in findings] == [
        ("topics/agents.md", message)
    ]


def test_citation_line_ranges_of_a_lost_source_cannot_be_verified(tmp_path: Path) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    (workspace / "raw" / "source.txt").unlink()

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "CITATION001")

    assert [(finding.path, finding.message) for finding in findings] == [
        ("topics/agents.md", "citation 1 line range cannot be verified")
    ]


@pytest.mark.parametrize("span", ["1\N{EN DASH}3", "2\N{EN DASH}1"])
def test_citation_line_ranges_must_fit_raw_source(
    tmp_path: Path,
    span: str,
) -> None:
    workspace, wiki, _ = _make_workspace_bundle(tmp_path)
    topic = wiki / "topics" / "agents.md"
    topic.write_text(
        topic.read_text(encoding="utf-8").replace("raw lines 1\N{EN DASH}2", f"raw lines {span}"),
        encoding="utf-8",
    )

    findings = _findings_with_code(lint_bundle(wiki, _Workspace(workspace)), "CITATION001")

    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert findings[0].path == "topics/agents.md"
    assert "line range" in findings[0].message


@pytest.mark.parametrize("profile", ["workspace", "okf"])
def test_one_lint_lists_each_directory_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: Literal["workspace", "okf"]
) -> None:
    root = _copy_fixture(tmp_path)
    (root / "topics" / "deeper").mkdir()
    listed: Counter[Path] = Counter()
    scandir, listdir = os.scandir, os.listdir

    def counted_scandir(path: str) -> Any:
        listed[Path(path)] += 1
        return scandir(path)

    def counted_listdir(path: str) -> list[str]:
        listed[Path(path)] += 1
        return listdir(path)

    monkeypatch.setattr(os, "scandir", counted_scandir)
    monkeypatch.setattr(os, "listdir", counted_listdir)
    lint_bundle(root, profile=profile)
    monkeypatch.undo()

    directories = [path for path in root.rglob("*") if path.is_dir()]
    assert listed == dict.fromkeys([root, *directories], 1)


def test_lint_uses_one_layout_per_page_and_reads_fresh_bytes(tmp_path: Path) -> None:
    from bundlewalker.okf import citations
    from bundlewalker.workspace import initialize_workspace

    ws = initialize_workspace(tmp_path / "knowledge")
    root = ws.wiki_dir
    for i in range(8):
        _write_concept(
            root,
            f"topics/p{i}",
            {"type": "Topic"},
            f"Claim {i} [1].\n\n# Citations\n\n[1] [Page](/topics/p0.md)\n",
        )
    regenerate_indexes(root)
    from unittest.mock import patch

    with patch.object(citations, "_find_heading", wraps=vars(citations)["_find_heading"]) as find:
        lint_bundle(root, ws)
        assert find.call_count == 8
    page = root / "topics/p1.md"
    page.write_text(page.read_text().replace("/topics/p0.md", "/topics/no.md"))
    assert any(f.code == "LINK001" and f.path == "topics/p1.md" for f in lint_bundle(root))


def test_lint_does_not_resolve_each_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "wiki"
    for i in range(8):
        _write_concept(root, f"topics/p{i}", {"type": "Topic"}, f"Claim {i}.\n")
    regenerate_indexes(root)
    original = Path.resolve

    def resolve(self: Path, strict: bool = False) -> Path:
        assert self.parent != root / "topics" or not self.name.startswith("p")
        return original(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve)
    assert not [f for f in lint_bundle(root) if f.code == "OKF001"]


@pytest.mark.parametrize("redirect", ["directory", "page"])
def test_lint_rejects_replaced_links_after_inventory(tmp_path: Path, redirect: str) -> None:
    from bundlewalker.okf.tree import BundleTree

    root = tmp_path / "wiki"
    _write_concept(root, "topics/one", {"type": "Topic"}, "Original")
    tree = BundleTree.read(root)
    target = root / "topics"
    if redirect == "page":
        target /= "one.md"
    outside = tmp_path / "moved"
    target.rename(outside)
    target.symlink_to(outside)
    docs, findings = lint_pages.parse_documents(tree)
    assert not docs
    assert [(entry.code, entry.path) for entry in findings] == [("OKF001", "topics/one.md")]
