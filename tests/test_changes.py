# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bundlewalker import __version__
from bundlewalker.changes import (
    ChangeValidationContext,
    build_prospective_wiki,
    render_draft,
    validate_change_set,
)
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    ConceptType,
    DraftConcept,
    OkfDocument,
)
from bundlewalker.errors import ChangeSetError
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import parse_document
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.workspace import (
    RawSource,
    Workspace,
    discover_workspace,
    initialize_workspace,
    load_raw_source,
)
from tests.other_programs import add_files_of_other_programs

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)
FENCE = "```"
GENERATED_NOW = {"by": f"bundlewalker/{__version__}", "at": "2026-07-15T12:00:00Z"}


def _draft(
    *,
    operation: ChangeOperation = ChangeOperation.CREATE,
    path: str = "topics/agents",
    type: ConceptType = ConceptType.TOPIC,
    body: str = "# Agents\n",
    citations: list[Citation] | None = None,
    base_digest: str | None = None,
    title: str = "Agents",
) -> DraftConcept:
    return DraftConcept(
        operation=operation,
        path=path,
        type=type,
        title=title,
        description="A concise description.",
        tags=["agents"],
        body=body,
        citations=citations or [],
        base_digest=base_digest,
    )


def _write_concept(
    workspace: Workspace,
    concept_id: str,
    *,
    type: str = "Topic",
    title: str = "Existing",
    body: str = "\n# Existing\n",
    extra: str = "",
) -> None:
    path = workspace.wiki_dir / f"{concept_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "---\n"
        f"type: {type}\n"
        f"title: {title}\n"
        "description: Existing knowledge.\n"
        "tags: [existing]\n"
        f"{extra}"
        "---\n"
        f"{body}",
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)


def _raw_source(tmp_path: Path, workspace: Workspace) -> RawSource:
    path = tmp_path / "source.txt"
    path.write_text("line one\nline two\nline three\n", encoding="utf-8")
    return load_raw_source(path, workspace)


def _ingest_context(tmp_path: Path) -> tuple[Workspace, RawSource, ChangeValidationContext]:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    source = _raw_source(tmp_path, workspace)
    return (
        workspace,
        source,
        ChangeValidationContext(
            mode="ingest",
            repository=OkfRepository(workspace.wiki_dir),
            readable_concepts=frozenset(),
            source=source,
        ),
    )


def _valid_source_draft(source: RawSource, *, suffix: str = "") -> DraftConcept:
    return _draft(
        path=f"{source.concept_id}{suffix}",
        type=ConceptType.SOURCE,
        title="Incoming source",
        body="# Incoming source\n\nA source claim [1].\n",
        citations=[
            Citation(
                number=1,
                concept_id=source.concept_id,
                start_line=1,
                end_line=2,
            )
        ],
    )


def _valid_ingest(source: RawSource, *drafts: DraftConcept) -> ChangeSet:
    return ChangeSet(
        summary="Integrated an incoming source.",
        source_sha256=source.sha256,
        drafts=[_valid_source_draft(source), *drafts],
    )


@pytest.mark.parametrize(
    ("draft", "message"),
    [
        (_draft(path="entities/agents", type=ConceptType.TOPIC), "category"),
        (_draft(path="topics/index", type=ConceptType.TOPIC), "reserved"),
    ],
)
def test_validation_rejects_wrong_categories_and_reserved_paths(
    tmp_path: Path,
    draft: DraftConcept,
    message: str,
) -> None:
    workspace, source, context = _ingest_context(tmp_path)

    with pytest.raises(ChangeSetError, match=message):
        validate_change_set(_valid_ingest(source, draft), context)

    assert workspace.wiki_dir.is_dir()


def test_validation_rejects_optional_markdown_suffix_aliases(tmp_path: Path) -> None:
    _, source, context = _ingest_context(tmp_path)
    change_set = ChangeSet(
        summary="Integrated an incoming source.",
        source_sha256=source.sha256,
        drafts=[_valid_source_draft(source, suffix=".md")],
    )

    with pytest.raises(ChangeSetError, match="canonical"):
        validate_change_set(change_set, context)


def test_validation_rejects_markdown_suffix_alias_before_duplicate_check(tmp_path: Path) -> None:
    _, source, context = _ingest_context(tmp_path)
    first = _draft(path="topics/agents")
    second = _draft(path="topics/agents.md", title="Other agents")

    with pytest.raises(ChangeSetError, match="canonical"):
        validate_change_set(_valid_ingest(source, first, second), context)


def test_validation_canonicalizes_alias_before_create_over_existing_check(
    tmp_path: Path,
) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    _write_concept(workspace, "topics/existing")

    with pytest.raises(ChangeSetError, match="canonical"):
        validate_change_set(
            _valid_ingest(source, _draft(path="topics//existing")),
            context,
        )


@pytest.mark.parametrize(
    "path",
    [
        "topics/Agents",
        "topics/café",
        "topics/two words",
        "topics/two.words",
        "topics/",
        "topics/nested/agents",
        "topics//agents",
        "topics/agents.md",
    ],
)
@pytest.mark.parametrize("operation", [ChangeOperation.CREATE, ChangeOperation.REPLACE])
def test_validation_rejects_noncanonical_create_and_replace_paths(
    tmp_path: Path,
    path: str,
    operation: ChangeOperation,
) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    if operation is ChangeOperation.REPLACE:
        _write_concept(workspace, "topics/agents")
    item = _draft(
        operation=operation,
        path=path,
        base_digest=(
            context.repository.get("topics/agents").digest
            if operation is ChangeOperation.REPLACE
            else None
        ),
    )

    with pytest.raises(ChangeSetError, match="canonical"):
        validate_change_set(_valid_ingest(source, item), context)


@pytest.mark.parametrize("slug", ["a", "agents-2", "123", "a1-b2-c3"])
def test_validation_accepts_normalized_ascii_slugs(tmp_path: Path, slug: str) -> None:
    _, source, context = _ingest_context(tmp_path)

    validate_change_set(_valid_ingest(source, _draft(path=f"topics/{slug}")), context)


@pytest.mark.parametrize(
    ("first_path", "second_path", "message"),
    [
        ("topics/agents", "topics//agents", "canonical"),
        ("topics/Agents", "topics/agents", "canonical"),
    ],
)
def test_validation_rejects_prospective_target_aliases_before_operations(
    tmp_path: Path,
    first_path: str,
    second_path: str,
    message: str,
) -> None:
    _, source, context = _ingest_context(tmp_path)

    with pytest.raises(ChangeSetError, match=message):
        validate_change_set(
            _valid_ingest(
                source,
                _draft(path=first_path),
                _draft(path=second_path, title="Other agents"),
            ),
            context,
        )


def test_validation_rejects_bare_category_path(tmp_path: Path) -> None:
    _, source, context = _ingest_context(tmp_path)

    with pytest.raises(ChangeSetError, match="canonical"):
        validate_change_set(
            _valid_ingest(source, _draft(path="topics")),
            context,
        )


@pytest.mark.parametrize(
    "path",
    [
        "topics/nested/..",
        "topics/nested/../agents",
        "topics/./agents",
        "topics/.",
    ],
)
def test_validation_rejects_dot_segments_before_adding_markdown_suffix(
    tmp_path: Path,
    path: str,
) -> None:
    _, source, context = _ingest_context(tmp_path)

    with pytest.raises(ChangeSetError, match="canonical"):
        validate_change_set(
            _valid_ingest(source, _draft(path=path)),
            context,
        )


def test_validation_enforces_create_replace_and_base_digest_rules(tmp_path: Path) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    _write_concept(workspace, "topics/existing")
    existing = context.repository.get("topics/existing")

    with pytest.raises(ChangeSetError, match="already exists"):
        validate_change_set(
            _valid_ingest(source, _draft(path="topics/existing")),
            context,
        )
    with pytest.raises(ChangeSetError, match="does not exist"):
        validate_change_set(
            _valid_ingest(
                source,
                _draft(
                    operation=ChangeOperation.REPLACE,
                    path="topics/missing",
                    base_digest="0" * 64,
                ),
            ),
            context,
        )
    with pytest.raises(ChangeSetError, match="stale"):
        validate_change_set(
            _valid_ingest(
                source,
                _draft(
                    operation=ChangeOperation.REPLACE,
                    path="topics/existing",
                    base_digest="0" * 64,
                ),
            ),
            context,
        )

    valid_replacement = _draft(
        operation=ChangeOperation.REPLACE,
        path="topics/existing",
        base_digest=existing.digest,
    )
    validate_change_set(_valid_ingest(source, valid_replacement), context)


@pytest.mark.parametrize("source_count", [0, 2])
def test_ingestion_requires_exactly_one_matching_source_draft(
    tmp_path: Path,
    source_count: int,
) -> None:
    _, source, context = _ingest_context(tmp_path)
    source_drafts = [_valid_source_draft(source) for _ in range(source_count)]
    if source_count == 2:
        source_drafts[1] = source_drafts[1].model_copy(update={"path": f"sources/{'f' * 12}-other"})
    change_set = ChangeSet(
        summary="Invalid source cardinality.",
        source_sha256=source.sha256,
        drafts=[*source_drafts, _draft()],
    )

    with pytest.raises(ChangeSetError, match="exactly one Source"):
        validate_change_set(change_set, context)


def test_ingestion_rejects_wrong_source_identity_and_synthesis(tmp_path: Path) -> None:
    _, source, context = _ingest_context(tmp_path)
    wrong_source = _valid_source_draft(source).model_copy(update={"path": "sources/wrong-source"})

    with pytest.raises(ChangeSetError, match="source concept"):
        validate_change_set(
            ChangeSet(
                summary="Wrong identity.",
                source_sha256=source.sha256,
                drafts=[wrong_source],
            ),
            context,
        )
    with pytest.raises(ChangeSetError, match="Synthesis"):
        validate_change_set(
            _valid_ingest(
                source,
                _draft(path="syntheses/answer", type=ConceptType.SYNTHESIS),
            ),
            context,
        )


def test_ingestion_requires_matching_change_set_source_digest(tmp_path: Path) -> None:
    _, source, context = _ingest_context(tmp_path)
    change_set = _valid_ingest(source).model_copy(update={"source_sha256": "0" * 64})

    with pytest.raises(ChangeSetError, match="source_sha256"):
        validate_change_set(change_set, context)


def test_synthesis_requires_one_synthesis_and_no_source(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    context = ChangeValidationContext(
        mode="synthesis",
        repository=OkfRepository(workspace.wiki_dir),
        readable_concepts=frozenset(),
    )

    with pytest.raises(ChangeSetError, match="exactly one Synthesis"):
        validate_change_set(
            ChangeSet(
                summary="Wrong type.",
                drafts=[_draft(path="sources/answer", type=ConceptType.SOURCE)],
            ),
            context,
        )

    source = _raw_source(tmp_path, workspace)
    invalid_context = ChangeValidationContext(
        mode="synthesis",
        repository=context.repository,
        readable_concepts=frozenset(),
        source=source,
    )
    synthesis = _draft(path="syntheses/answer", type=ConceptType.SYNTHESIS)
    with pytest.raises(ChangeSetError, match="must not include a source"):
        validate_change_set(ChangeSet(summary="Answer.", drafts=[synthesis]), invalid_context)

    validate_change_set(ChangeSet(summary="Answer.", drafts=[synthesis]), context)


def test_synthesis_mode_accepts_one_digest_protected_synthesis_replacement(
    tmp_path: Path,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    _write_concept(workspace, "syntheses/existing", type="Synthesis")
    repository = OkfRepository(workspace.wiki_dir)
    existing = repository.get("syntheses/existing")
    context = ChangeValidationContext(
        mode="synthesis",
        repository=repository,
        readable_concepts=frozenset(),
    )
    replacement = _draft(
        operation=ChangeOperation.REPLACE,
        path="syntheses/existing",
        type=ConceptType.SYNTHESIS,
        base_digest=existing.digest,
    )

    validate_change_set(ChangeSet(summary="Refresh.", drafts=[replacement]), context)


def test_synthesis_mode_rejects_replacing_a_non_synthesis(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    _write_concept(workspace, "syntheses/not-a-synthesis", type="Topic")
    repository = OkfRepository(workspace.wiki_dir)
    existing = repository.get("syntheses/not-a-synthesis")
    context = ChangeValidationContext(
        mode="synthesis",
        repository=repository,
        readable_concepts=frozenset(),
    )
    replacement = _draft(
        operation=ChangeOperation.REPLACE,
        path="syntheses/not-a-synthesis",
        type=ConceptType.SYNTHESIS,
        base_digest=existing.digest,
    )

    with pytest.raises(ChangeSetError, match="existing Synthesis"):
        validate_change_set(ChangeSet(summary="Refresh.", drafts=[replacement]), context)


def test_synthesis_replacement_rejects_self_citation(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    synthesis_id = "syntheses/existing"
    _write_concept(workspace, synthesis_id, type="Synthesis")
    repository = OkfRepository(workspace.wiki_dir)
    existing = repository.get(synthesis_id)
    context = ChangeValidationContext(
        mode="synthesis",
        repository=repository,
        readable_concepts=frozenset({synthesis_id}),
    )
    replacement = _draft(
        operation=ChangeOperation.REPLACE,
        path=synthesis_id,
        type=ConceptType.SYNTHESIS,
        body="# Existing\n\nA circular conclusion [1].\n",
        citations=[Citation(number=1, concept_id=synthesis_id)],
        base_digest=existing.digest,
    )

    with pytest.raises(ChangeSetError, match="cannot cite itself"):
        validate_change_set(ChangeSet(summary="Refresh.", drafts=[replacement]), context)


@pytest.mark.parametrize(
    ("body", "citations", "message"),
    [
        ("# Agents\n\nClaim [1].\n", [], "markers"),
        (
            "# Agents\n",
            [Citation(number=1, concept_id="sources/missing")],
            "markers",
        ),
        (
            "# Agents\n\nClaims [1] and [3].\n",
            [
                Citation(number=1, concept_id="sources/missing"),
                Citation(number=3, concept_id="sources/missing"),
            ],
            "contiguous",
        ),
    ],
)
def test_validation_rejects_missing_extra_and_noncontiguous_citations(
    tmp_path: Path,
    body: str,
    citations: list[Citation],
    message: str,
) -> None:
    _, source, context = _ingest_context(tmp_path)
    topic = _draft(body=body, citations=citations)

    with pytest.raises(ChangeSetError, match=message):
        validate_change_set(_valid_ingest(source, topic), context)


@pytest.mark.parametrize(
    ("markers", "message"),
    [
        ("[1] and [0]", "citation number exceeds supported limits: topics/agents"),
        ("[1] and [101]", "citation number exceeds supported limits: topics/agents"),
        (f"[1] and [{'9' * 5_000}]", "citation number exceeds supported limits: topics/agents"),
        ("[1] " * 1_001, "too many citation markers: topics/agents"),
    ],
    ids=["zero", "above-the-largest-number", "5000-digits", "1001-markers"],
)
def test_validation_rejects_markers_beyond_the_limits(
    tmp_path: Path,
    markers: str,
    message: str,
) -> None:
    _, source, context = _ingest_context(tmp_path)
    topic = _draft(
        body=f"# Agents\n\nClaims {markers}.\n",
        citations=[Citation(number=1, concept_id=source.concept_id)],
    )

    with pytest.raises(ChangeSetError) as caught:
        validate_change_set(_valid_ingest(source, topic), context)

    assert str(caught.value) == message


@pytest.mark.parametrize(
    "body",
    [
        f"# Arrays\n\nThe first element [1].\n\n{FENCE}python\nfirst = rows[0]\n{FENCE}\n",
        "# Arrays\n\nRead the program name from `sys.argv[0]` [1].\n",
        "# Arrays\n\nA claim [1].\n\n    buffer[4096] = 0\n",
        "# Arrays\n\nA claim [1]; the third element is `rows[3]`.\n",
        "# Arrays\n\nThe second element is `rows[2]`, the first `rows[1]` [1].\n",
        f"# Arrays\n\n{FENCE}\n" + "rows[7] = 0\n" * 1_001 + f"{FENCE}\n\nA claim [1].\n",
    ],
    ids=["zero-in-a-fence", "zero-in-a-span", "large-in-indented", "gap", "order", "many"],
)
def test_validation_takes_no_bracketed_number_in_code_for_a_marker(
    tmp_path: Path,
    body: str,
) -> None:
    _, source, context = _ingest_context(tmp_path)
    topic = _draft(body=body, citations=[Citation(number=1, concept_id=source.concept_id)])

    validate_change_set(_valid_ingest(source, topic), context)


def test_validation_still_accepts_a_citation_that_is_marked_only_in_code(tmp_path: Path) -> None:
    _, source, context = _ingest_context(tmp_path)
    topic = _draft(
        body=f"# Agents\n\nA claim [1].\n\n{FENCE}python\nvalue = compute()  # [2]\n{FENCE}\n",
        citations=[
            Citation(number=1, concept_id=source.concept_id),
            Citation(number=2, concept_id=source.concept_id),
        ],
    )

    validate_change_set(_valid_ingest(source, topic), context)


def test_validation_rejects_a_citation_that_nothing_marks(tmp_path: Path) -> None:
    _, source, context = _ingest_context(tmp_path)
    topic = _draft(
        body="# Agents\n\nA claim [1] about `rows[3]`.\n",
        citations=[
            Citation(number=1, concept_id=source.concept_id),
            Citation(number=2, concept_id=source.concept_id),
        ],
    )

    with pytest.raises(ChangeSetError, match="citation numbers must be contiguous"):
        validate_change_set(_valid_ingest(source, topic), context)


def test_validation_rejects_nonexistent_citation_targets(tmp_path: Path) -> None:
    _, source, context = _ingest_context(tmp_path)
    topic = _draft(
        body="# Agents\n\nClaim [1].\n",
        citations=[Citation(number=1, concept_id="sources/missing")],
    )

    with pytest.raises(ChangeSetError, match="does not exist"):
        validate_change_set(_valid_ingest(source, topic), context)


def test_synthesis_rejects_unread_citations(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    _write_concept(workspace, "topics/agents")
    context = ChangeValidationContext(
        mode="synthesis",
        repository=OkfRepository(workspace.wiki_dir),
        readable_concepts=frozenset(),
    )
    synthesis = _draft(
        path="syntheses/answer",
        type=ConceptType.SYNTHESIS,
        body="# Answer\n\nA conclusion [1].\n",
        citations=[Citation(number=1, concept_id="topics/agents")],
    )

    with pytest.raises(ChangeSetError, match="not read"):
        validate_change_set(ChangeSet(summary="Saved answer.", drafts=[synthesis]), context)


def test_synthesis_rejects_self_citation_even_if_future_id_is_marked_readable(
    tmp_path: Path,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    synthesis_id = "syntheses/answer"
    context = ChangeValidationContext(
        mode="synthesis",
        repository=OkfRepository(workspace.wiki_dir),
        readable_concepts=frozenset({synthesis_id}),
    )
    synthesis = _draft(
        path=synthesis_id,
        type=ConceptType.SYNTHESIS,
        body="# Answer\n\nA circular conclusion [1].\n",
        citations=[Citation(number=1, concept_id=synthesis_id)],
    )

    with pytest.raises(ChangeSetError, match="live concept"):
        validate_change_set(ChangeSet(summary="Saved answer.", drafts=[synthesis]), context)


@pytest.mark.parametrize(("start", "end"), [(1, 4), (4, 4)])
def test_validation_rejects_source_spans_outside_raw_line_count(
    tmp_path: Path,
    start: int,
    end: int,
) -> None:
    _, source, context = _ingest_context(tmp_path)
    source_draft = _valid_source_draft(source).model_copy(
        update={
            "citations": [
                Citation(
                    number=1,
                    concept_id=source.concept_id,
                    start_line=start,
                    end_line=end,
                )
            ]
        }
    )

    with pytest.raises(ChangeSetError, match=r"lines 1-3"):
        validate_change_set(
            ChangeSet(
                summary="Out-of-range evidence.",
                source_sha256=source.sha256,
                drafts=[source_draft],
            ),
            context,
        )


def test_render_draft_preserves_unknown_metadata_and_normalizes_citations(
    tmp_path: Path,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    raw_bytes = b"source evidence\n"
    digest = hashlib.sha256(raw_bytes).hexdigest()
    raw_relative = Path(f"raw/{digest[:12]}-evidence.txt")
    (workspace.root / raw_relative).write_bytes(raw_bytes)
    source_id = f"sources/{digest[:12]}-evidence"
    _write_concept(
        workspace,
        source_id,
        type="Source",
        title="Evidence source",
        extra=(
            f"resource: urn:bundlewalker:source:sha256:{digest}\n"
            f"source_sha256: {digest}\n"
            f"raw_path: {raw_relative.as_posix()}\n"
        ),
    )
    _write_concept(
        workspace,
        "topics/agents",
        title="Old title",
        body="\n# Old title\n",
        extra="owner: Hendrik\nreview_state: draft\n",
    )
    repository = OkfRepository(workspace.wiki_dir)
    existing = repository.get("topics/agents")
    context = ChangeValidationContext(
        mode="ingest",
        repository=repository,
        readable_concepts=frozenset({source_id, "topics/agents"}),
        source=None,
    )
    replacement = _draft(
        operation=ChangeOperation.REPLACE,
        path="topics/agents",
        title="New title",
        body="# New title\n\nEvidence [1].\n\n# Citations\n\n[99] stale\n",
        citations=[Citation(number=1, concept_id=source_id, start_line=1, end_line=1)],
        base_digest=existing.digest,
    )

    rendered = render_draft(
        replacement,
        context,
        occurred_at=NOW,
        prospective_drafts=(replacement,),
    )
    rendered_path = tmp_path / "rendered.md"
    rendered_path.write_text(rendered, encoding="utf-8")
    parsed = parse_document(rendered_path, tmp_path)

    assert parsed.metadata.type == "Topic"
    assert parsed.metadata.title == "New title"
    assert parsed.metadata.description == "A concise description."
    assert parsed.metadata.tags == ["agents"]
    assert parsed.metadata.timestamp == NOW
    assert parsed.metadata.model_extra == {
        "generated": GENERATED_NOW,
        "sources": [
            {
                "id": "1",
                "resource": f"/{source_id}.md",
                "title": "Evidence source",
                "x-bundlewalker-raw-lines": {"start": 1, "end": 1},
            }
        ],
        "owner": "Hendrik",
        "review_state": "draft",
    }
    assert "\nresource:" not in rendered
    assert parsed.body == (
        "# New title\n\nEvidence [1].\n\n"
        "# Citations\n\n"
        f"[1] [Evidence source](/{source_id}.md) — raw lines 1\u20131\n"
    )


def test_render_draft_records_okf_generation_and_sources(tmp_path: Path) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    _write_concept(workspace, "topics/existing", title="Existing [notes]")
    source_draft = _valid_source_draft(source)
    topic = _draft(
        body="# Agents\n\nIncoming evidence [1] extends existing notes [2].\n",
        citations=[
            Citation(number=2, concept_id="topics/existing"),
            Citation(number=1, concept_id=source.concept_id, start_line=2, end_line=3),
        ],
    )

    rendered = render_draft(
        topic,
        context,
        occurred_at=NOW,
        prospective_drafts=(source_draft, topic),
    )

    assert rendered == (
        "---\n"
        "type: Topic\n"
        "title: Agents\n"
        "description: A concise description.\n"
        "tags:\n"
        "- agents\n"
        "timestamp: 2026-07-15 12:00:00+00:00\n"
        "generated:\n"
        f"  by: bundlewalker/{__version__}\n"
        "  at: '2026-07-15T12:00:00Z'\n"
        "sources:\n"
        "- id: '1'\n"
        f"  resource: /{source.concept_id}.md\n"
        "  title: Incoming source\n"
        "  x-bundlewalker-raw-lines:\n"
        "    start: 2\n"
        "    end: 3\n"
        "- id: '2'\n"
        "  resource: /topics/existing.md\n"
        "  title: Existing [notes]\n"
        "---\n"
        "# Agents\n\nIncoming evidence [1] extends existing notes [2].\n\n"
        "# Citations\n\n"
        f"[1] [Incoming source](/{source.concept_id}.md) — raw lines 2\u20133\n"
        "[2] [Existing \\[notes\\]](/topics/existing.md)\n"
    )


def test_render_draft_points_a_source_self_citation_at_its_raw_bytes(tmp_path: Path) -> None:
    _, source, context = _ingest_context(tmp_path)
    source_draft = _valid_source_draft(source)

    rendered = render_draft(
        source_draft,
        context,
        occurred_at=NOW,
        prospective_drafts=(source_draft,),
    )
    rendered_path = tmp_path / "rendered.md"
    rendered_path.write_text(rendered, encoding="utf-8")
    parsed = parse_document(rendered_path, tmp_path)

    raw_urn = f"urn:bundlewalker:source:sha256:{source.sha256}"
    assert parsed.metadata.resource == raw_urn
    assert parsed.metadata.model_extra == {
        "generated": GENERATED_NOW,
        "sources": [
            {
                "id": "1",
                "resource": raw_urn,
                "title": "Incoming source",
                "x-bundlewalker-raw-lines": {"start": 1, "end": 2},
            }
        ],
        "source_sha256": source.sha256,
        "raw_path": source.stored_relative_path.as_posix(),
    }


def test_render_draft_omits_sources_without_citations(tmp_path: Path) -> None:
    _, _, context = _ingest_context(tmp_path)
    topic = _draft()

    rendered = render_draft(topic, context, occurred_at=NOW, prospective_drafts=(topic,))
    rendered_path = tmp_path / "rendered.md"
    rendered_path.write_text(rendered, encoding="utf-8")
    parsed = parse_document(rendered_path, tmp_path)

    assert parsed.metadata.model_extra == {"generated": GENERATED_NOW}


def test_render_draft_replaces_provenance_of_the_page_it_replaces(tmp_path: Path) -> None:
    workspace, _, context = _ingest_context(tmp_path)
    _write_concept(
        workspace,
        "topics/agents",
        extra=(
            "generated: {by: reference_agent/gemini-2.5-pro, at: '2026-06-20T22:53:05Z'}\n"
            "verified: {by: 'human:ahormati', at: '2026-06-25T09:00:00Z'}\n"
            "status: stable\n"
            "stale_after: '2026-12-31T00:00:00Z'\n"
            "sources:\n"
            "- {id: ga4-schema, resource: https://example.com/schema, usage_count: 5000}\n"
            "usage_window: {from: '2026-06-01T00:00:00Z', to: '2026-06-30T00:00:00Z'}\n"
            "x-acme-owner: data\n"
        ),
    )
    existing = OkfRepository(workspace.wiki_dir).get("topics/agents")
    replacement = _draft(
        operation=ChangeOperation.REPLACE,
        body="# Agents\n\nRewritten without evidence.\n",
        base_digest=existing.digest,
    )

    rendered = render_draft(
        replacement,
        context,
        occurred_at=NOW,
        prospective_drafts=(replacement,),
    )
    rendered_path = tmp_path / "rendered.md"
    rendered_path.write_text(rendered, encoding="utf-8")
    parsed = parse_document(rendered_path, tmp_path)

    assert parsed.metadata.model_extra == {
        "generated": GENERATED_NOW,
        "verified": {"by": "human:ahormati", "at": "2026-06-25T09:00:00Z"},
        "status": "stable",
        "stale_after": "2026-12-31T00:00:00Z",
        "x-acme-owner": "data",
    }


def test_render_draft_accepts_a_recorded_generator(tmp_path: Path) -> None:
    _, _, context = _ingest_context(tmp_path)
    topic = _draft()

    rendered = render_draft(
        topic,
        context,
        occurred_at=NOW,
        prospective_drafts=(topic,),
        generated_by="bundlewalker/0.0.1",
    )

    assert "generated:\n  by: bundlewalker/0.0.1\n  at: '2026-07-15T12:00:00Z'\n" in rendered


def test_render_draft_can_reproduce_the_shape_before_okf_provenance(tmp_path: Path) -> None:
    workspace, _, context = _ingest_context(tmp_path)
    _write_concept(workspace, "topics/existing")
    _write_concept(
        workspace,
        "topics/agents",
        extra="sources:\n- {resource: https://example.com/schema}\nowner: Hendrik\n",
    )
    existing = OkfRepository(workspace.wiki_dir).get("topics/agents")
    replacement = _draft(
        operation=ChangeOperation.REPLACE,
        body="# Agents\n\nExisting notes [1].\n",
        citations=[Citation(number=1, concept_id="topics/existing")],
        base_digest=existing.digest,
    )

    rendered = render_draft(
        replacement,
        context,
        occurred_at=NOW,
        prospective_drafts=(replacement,),
        legacy_shape=True,
    )

    assert rendered == (
        "---\n"
        "type: Topic\n"
        "title: Agents\n"
        "description: A concise description.\n"
        "tags:\n"
        "- agents\n"
        "timestamp: 2026-07-15 12:00:00+00:00\n"
        "sources:\n"
        "- resource: https://example.com/schema\n"
        "owner: Hendrik\n"
        "---\n"
        "# Agents\n\nExisting notes [1].\n\n"
        "# Citations\n\n"
        "[1] [Existing](/topics/existing.md)\n"
    )


def _rendered_body(rendered: str) -> str:
    return rendered.split("---\n", 2)[2]


def test_render_draft_keeps_a_body_whole_whose_code_block_shows_a_citations_section(
    tmp_path: Path,
) -> None:
    _, source, context = _ingest_context(tmp_path)
    body = (
        "# Agents\n\nA claim [1].\n\n"
        f"{FENCE}markdown\n# Citations\n\n[1] an example of the section\n{FENCE}\n\n"
        "This closing paragraph is part of the draft.\n"
    )
    topic = _draft(
        body=body,
        citations=[Citation(number=1, concept_id=source.concept_id, start_line=1, end_line=1)],
    )
    change_set = _valid_ingest(source, topic)
    validate_change_set(change_set, context)

    rendered = render_draft(topic, context, occurred_at=NOW, prospective_drafts=change_set.drafts)

    assert _rendered_body(rendered) == (
        f"{body}\n"
        "# Citations\n\n"
        f"[1] [Incoming source](/{source.concept_id}.md) — raw lines 1\u20131\n"
    )


def test_render_draft_closes_a_code_block_that_the_draft_left_open(tmp_path: Path) -> None:
    _, source, context = _ingest_context(tmp_path)
    topic = _draft(
        body=f"# Agents\n\nA claim [1].\n\n{FENCE}python\nfirst = rows[0]\n",
        citations=[Citation(number=1, concept_id=source.concept_id)],
    )
    change_set = _valid_ingest(source, topic)
    validate_change_set(change_set, context)

    rendered = render_draft(topic, context, occurred_at=NOW, prospective_drafts=change_set.drafts)

    assert _rendered_body(rendered) == (
        f"# Agents\n\nA claim [1].\n\n{FENCE}python\nfirst = rows[0]\n{FENCE}\n\n"
        "# Citations\n\n"
        f"[1] [Incoming source](/{source.concept_id}.md)\n"
    )


def test_render_draft_replaces_a_citations_section_that_the_draft_brought_along(
    tmp_path: Path,
) -> None:
    _, source, context = _ingest_context(tmp_path)
    topic = _draft(
        body=(
            f"# Agents\n\nA claim [1].\n\n{FENCE}python\nleft = open\n\n# Citations\n\n[1] stale\n"
        ),
        citations=[Citation(number=1, concept_id=source.concept_id)],
    )
    change_set = _valid_ingest(source, topic)
    validate_change_set(change_set, context)

    rendered = render_draft(topic, context, occurred_at=NOW, prospective_drafts=change_set.drafts)

    assert _rendered_body(rendered) == (
        f"# Agents\n\nA claim [1].\n\n{FENCE}python\nleft = open\n{FENCE}\n\n"
        "# Citations\n\n"
        f"[1] [Incoming source](/{source.concept_id}.md)\n"
    )


def test_validation_returns_the_live_documents_it_validated_against(tmp_path: Path) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    _write_concept(workspace, "topics/existing")

    live_documents = validate_change_set(_valid_ingest(source), context)

    assert list(live_documents) == ["topics/existing"]
    assert live_documents["topics/existing"].metadata.title == "Existing"


def test_render_draft_reads_the_wiki_only_when_it_is_not_given_the_live_documents(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    _write_concept(workspace, "topics/agents", extra="owner: Hendrik\n")
    existing = context.repository.get("topics/agents")
    replacement = _draft(
        operation=ChangeOperation.REPLACE,
        path="topics/agents",
        body="# Agents\n\nIncoming evidence [1].\n",
        citations=[Citation(number=1, concept_id=source.concept_id, start_line=1, end_line=1)],
        base_digest=existing.digest,
    )
    change_set = _valid_ingest(source, replacement)
    live_documents = validate_change_set(change_set, context)
    scans = 0
    scan = OkfRepository.scan

    def counted_scan(repository: OkfRepository) -> dict[str, OkfDocument]:
        nonlocal scans
        scans += 1
        return scan(repository)

    monkeypatch.setattr(OkfRepository, "scan", counted_scan)

    from_given_documents = render_draft(
        replacement,
        context,
        occurred_at=NOW,
        prospective_drafts=change_set.drafts,
        live_documents=live_documents,
    )
    assert scans == 0
    from_its_own_reading = render_draft(
        replacement,
        context,
        occurred_at=NOW,
        prospective_drafts=change_set.drafts,
    )
    assert scans == 1

    assert from_given_documents == from_its_own_reading
    assert "owner: Hendrik\n" in from_given_documents
    assert "[1] [Incoming source]" in from_given_documents


def test_build_prospective_wiki_updates_derived_files_and_logs_once(
    tmp_path: Path,
) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    (workspace.root / source.stored_relative_path).write_bytes(source.content)
    change_set = _valid_ingest(
        source,
        _draft(
            path="topics/agents",
            body="# Agents\n\nIncoming evidence [1].\n",
            citations=[
                Citation(
                    number=1,
                    concept_id=source.concept_id,
                    start_line=2,
                    end_line=3,
                )
            ],
        ),
    )
    destination = tmp_path / "prospective"
    before_log = (workspace.wiki_dir / "log.md").read_text(encoding="utf-8")

    build_prospective_wiki(workspace, change_set, context, destination, NOW)

    assert (destination / f"{source.concept_id}.md").is_file()
    assert "[Agents](agents.md)" in (destination / "topics/index.md").read_text(encoding="utf-8")
    after_log = (destination / "log.md").read_text(encoding="utf-8")
    assert after_log.count("Integrated an incoming source.") == 1
    assert after_log.count("* **Update**:") == before_log.count("* **Update**:") + 1


def test_build_prospective_wiki_keeps_bundle_metadata_of_the_root_index(
    tmp_path: Path,
) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    (workspace.root / source.stored_relative_path).write_bytes(source.content)
    root_index = workspace.wiki_dir / "index.md"
    bundle_metadata = (
        "---\n"
        'okf_version: "0.3"\n'
        "title:   Agent notes   # spacing and comments are the owner's\n"
        "description: Use for questions about agent tooling.\n"
        "x-owner: hendrik\n"
        "---\n"
    )
    seeded = root_index.read_text(encoding="utf-8")
    assert seeded.startswith('---\nokf_version: "0.3"\n---\n\n# Knowledge Index\n')
    root_index.write_text(
        seeded.replace('---\nokf_version: "0.3"\n---\n', bundle_metadata),
        encoding="utf-8",
    )
    destination = tmp_path / "prospective"

    build_prospective_wiki(workspace, _valid_ingest(source), context, destination, NOW)

    prospective_index = (destination / "index.md").read_text(encoding="utf-8")
    assert prospective_index.startswith(f"{bundle_metadata}\n# Knowledge Index\n")
    assert f"[Incoming source]({source.concept_id.removeprefix('sources/')}.md)" in (
        destination / "sources/index.md"
    ).read_text(encoding="utf-8")


def test_build_prospective_wiki_leaves_out_what_other_programs_keep_in_the_live_one(
    tmp_path: Path,
) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    (workspace.root / source.stored_relative_path).write_bytes(source.content)
    add_files_of_other_programs(workspace.wiki_dir)
    destination = tmp_path / "prospective"

    build_prospective_wiki(workspace, _valid_ingest(source), context, destination, NOW)

    assert (destination / f"{source.concept_id}.md").is_file()
    assert [
        path.relative_to(destination).as_posix()
        for path in destination.rglob("*")
        if any(part.startswith(".") for part in path.relative_to(destination).parts)
        or path.name == "Thumbs.db"
    ] == []


def test_build_prospective_wiki_refuses_deterministic_lint_errors(
    tmp_path: Path,
) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    (workspace.root / source.stored_relative_path).write_bytes(source.content)
    (workspace.wiki_dir / "log.md").write_text(
        "# Knowledge Update Log\n\n## 2026-02-30\n\n* **Update**: Invalid.\n",
        encoding="utf-8",
    )

    with pytest.raises(ChangeSetError, match="LOG001"):
        build_prospective_wiki(
            workspace,
            _valid_ingest(source),
            context,
            tmp_path / "prospective",
            NOW,
        )


def test_build_prospective_wiki_never_writes_through_a_copied_live_symlink(
    tmp_path: Path,
) -> None:
    workspace, source, _ = _ingest_context(tmp_path)
    (workspace.root / source.stored_relative_path).write_bytes(source.content)
    _write_concept(workspace, "topics/live-target", title="Live target")
    live_target = workspace.wiki_dir / "topics/live-target.md"
    linked_concept = workspace.wiki_dir / "topics/linked.md"
    linked_concept.symlink_to(live_target.resolve())
    regenerate_indexes(workspace.wiki_dir)
    repository = OkfRepository(workspace.wiki_dir)
    context = ChangeValidationContext(
        mode="ingest",
        repository=repository,
        readable_concepts=frozenset(),
        source=source,
    )
    replacement = _draft(
        operation=ChangeOperation.REPLACE,
        path="topics/linked",
        title="Prospective replacement",
        base_digest=repository.get("topics/linked").digest,
    )
    live_bytes = live_target.read_bytes()
    destination = tmp_path / "prospective"

    build_prospective_wiki(
        workspace,
        _valid_ingest(source, replacement),
        context,
        destination,
        NOW,
    )

    assert live_target.read_bytes() == live_bytes
    assert (destination / "topics/linked.md").is_file()
    assert not (destination / "topics/linked.md").is_symlink()


def test_build_prospective_wiki_rejects_a_live_symlink_that_escapes_the_wiki(
    tmp_path: Path,
) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    (workspace.root / source.stored_relative_path).write_bytes(source.content)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("outside data\n", encoding="utf-8")
    (workspace.wiki_dir / "topics/external").symlink_to(
        outside,
        target_is_directory=True,
    )

    with pytest.raises(ChangeSetError, match="symlink escapes"):
        build_prospective_wiki(
            workspace,
            _valid_ingest(source),
            context,
            tmp_path / "prospective",
            NOW,
        )


def test_build_prospective_wiki_rejects_destination_inside_live_wiki(
    tmp_path: Path,
) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    (workspace.root / source.stored_relative_path).write_bytes(source.content)
    destination = workspace.wiki_dir / "prospective"

    with pytest.raises(ChangeSetError, match="outside the live wiki"):
        build_prospective_wiki(
            workspace,
            _valid_ingest(source),
            context,
            destination,
            NOW,
        )

    assert not destination.exists()


def test_build_prospective_wiki_rejects_destination_inside_configured_raw_dir(
    tmp_path: Path,
) -> None:
    initialized = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    config_path = initialized.root / "bundlewalker.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            'raw_dir = "raw"',
            'raw_dir = "archive"',
        ),
        encoding="utf-8",
    )
    initialized.raw_dir.rename(initialized.root / "archive")
    workspace = discover_workspace(initialized.root)
    source = _raw_source(tmp_path, workspace)
    (workspace.root / source.stored_relative_path).write_bytes(source.content)
    context = ChangeValidationContext(
        mode="ingest",
        repository=OkfRepository(workspace.wiki_dir),
        readable_concepts=frozenset(),
        source=source,
    )
    destination = workspace.raw_dir / "prospective-wiki"

    with pytest.raises(ChangeSetError, match="outside the live workspace"):
        build_prospective_wiki(
            workspace,
            _valid_ingest(source),
            context,
            destination,
            NOW,
        )

    assert not destination.exists()


def test_unchanged_topic_keeps_verification_on_ingest(tmp_path: Path) -> None:
    ws, source, ctx = _ingest_context(tmp_path)
    (ws.root / source.stored_relative_path).write_bytes(source.content)
    name = "topics/agents"
    page = ws.wiki_dir / f"{name}.md"
    page.write_text(
        "---\ntype: Topic\ntitle: Agents\ndescription: A concise description.\n"
        "tags: [agents]\ngenerated: {by: 'bundlewalker/0.5.0', at: 2026-07-12T12:00:00Z}\n"
        "verified: {by: 'human:editor', at: 2026-07-13T12:00:00Z}\n---\n# Agents\n"
    )
    existing = ctx.repository.get(name)
    draft = _draft(operation=ChangeOperation.REPLACE, base_digest=existing.digest)
    build_prospective_wiki(ws, _valid_ingest(source, draft), ctx, tmp_path / "proposed", NOW)
    assert (tmp_path / "proposed/topics/agents.md").read_bytes() == page.read_bytes()
    draft.body = "Changed."
    build_prospective_wiki(ws, _valid_ingest(source, draft), ctx, tmp_path / "changed", NOW)
    updated = (tmp_path / "changed/topics/agents.md").read_text()
    assert "Changed." in updated and "human:editor" in updated and "2026-07-15" in updated


def test_ingestion_cannot_cite_an_unread_live_page(tmp_path: Path) -> None:
    workspace, source, context = _ingest_context(tmp_path)
    _write_concept(workspace, "topics/existing")
    topic = _draft(body="Claim [1].", citations=[Citation(number=1, concept_id="topics/existing")])
    with pytest.raises(ChangeSetError, match="completely read"):
        validate_change_set(_valid_ingest(source, topic), context)
