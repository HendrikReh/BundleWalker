# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import re
import shutil
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import ValidationError

from bundlewalker.domain import (
    CATEGORY_BY_TYPE,
    ChangeOperation,
    ChangeSet,
    Citation,
    ConceptType,
    DraftConcept,
    OkfDocument,
    OkfMetadata,
)
from bundlewalker.errors import AgentFailure, AgentRunError, ChangeSetError, OkfError
from bundlewalker.evidence import EvidenceView, ResolvedCitation
from bundlewalker.files import path_exists, path_is_dir, path_is_symlink
from bundlewalker.okf.bundle import BundleInfo, read_bundle_info
from bundlewalker.okf.citations import (
    MarkerProblem,
    read_citations,
    reference_target,
    render_reference,
    with_references,
)
from bundlewalker.okf.derived import prepend_log_entry, regenerate_indexes
from bundlewalker.okf.discovery import occupied_paths, path_key
from bundlewalker.okf.documents import concept_path, render_document
from bundlewalker.okf.editing import authenticated_text, edit_page
from bundlewalker.okf.equivalence import equivalent_content
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.provenance import (
    GENERATED_FIELD,
    RAW_LINES_FIELD,
    SOURCE_RESOURCE_PREFIX,
    SOURCES_FIELD,
    generated_record,
    producer_actor,
)
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.revision import Revision, revise
from bundlewalker.okf.tree import bundle_entries
from bundlewalker.okf.writer import render_attribution
from bundlewalker.originals import consistent_originals
from bundlewalker.paths import SLUG_PATTERN, names_of_other_programs
from bundlewalker.workspace import RawSource, Workspace

_SOURCE_EXTENSION_FIELDS = frozenset({"source_sha256", "raw_path"})
_CANONICAL_DRAFT_PATH = re.compile(rf"^(?:{'|'.join(CATEGORY_BY_TYPE.values())})/{SLUG_PATTERN}$")


@dataclass(frozen=True, slots=True)
class ChangeValidationContext:
    mode: Literal["ingest", "synthesis", "maintenance"]
    repository: OkfRepository
    readable_concepts: frozenset[str]
    source: RawSource | None = None
    revision: Revision | None = None
    current_roots: tuple[str, ...] = ()
    clock: Callable[[], datetime] | None = None
    read_revisions: frozenset[tuple[str, str]] = frozenset()
    resolutions: frozenset[ResolvedCitation] = frozenset()


def require_unchanged_reads(
    revisions: Iterable[tuple[str, str]], lookup: Callable[[str], OkfDocument | None]
) -> None:
    """Check the exact revisions returned to the model, including repeated reads."""
    for key, digest in revisions:
        try:
            document = lookup(key)
        except OkfError:
            document = None
        if document is None or document.digest != digest:
            raise AgentRunError(
                "a page read during the model run changed", reason=AgentFailure.EVIDENCE_CHANGED
            )


def validate_change_set(
    change_set: ChangeSet,
    context: ChangeValidationContext,
    *,
    live_documents: dict[str, OkfDocument] | None = None,
) -> dict[str, OkfDocument]:
    """Validate a model-produced proposal against live and prospective concepts.

    ``live_documents`` are for a caller that has just read them in the same piece of work.
    They must not be older than that: without them the live wiki is read here.

    Returns the live documents that the proposal was validated against, so that a caller
    which goes on to render the drafts does so from the same reading of the wiki.
    """
    try:
        change_set = ChangeSet.model_validate(change_set.model_dump(mode="python"))
    except ValidationError as exc:
        raise ChangeSetError("change set exceeds producer limits or has invalid fields") from exc
    if live_documents is None:
        try:
            live_documents = context.repository.scan()
        except OkfError as exc:
            # A malformed edit to a read page is drift, not a correctable model output.
            require_unchanged_reads(context.read_revisions, context.repository.get)
            raise ChangeSetError(f"cannot validate against the current wiki: {exc}") from exc

    require_unchanged_reads(context.read_revisions, live_documents.get)
    normalized_drafts: dict[str, DraftConcept] = {}
    folded_drafts: dict[str, str] = {}
    for draft in change_set.drafts:
        concept_id = _normalized_draft_path(draft.path)
        if concept_id in normalized_drafts:
            raise ChangeSetError(f"change set contains duplicate path: {concept_id}")
        folded_id = concept_id.casefold()
        if previous := folded_drafts.get(folded_id):
            raise ChangeSetError(
                f"change set contains a case-fold path collision: {previous} and {concept_id}"
            )
        normalized_drafts[concept_id] = draft
        folded_drafts[folded_id] = concept_id

    occupied = occupied_paths(context.repository.root)
    live_ids = {concept_id.casefold(): concept_id for concept_id in live_documents}
    for concept_id, draft in normalized_drafts.items():
        _validate_category(concept_id, draft.type)
        _validate_operation(concept_id, draft, live_documents, live_ids)
        if draft.operation is ChangeOperation.CREATE and path_key(f"{concept_id}.md") in occupied:
            raise ChangeSetError(f"create target is occupied: {concept_id}")

    if context.mode == "maintenance":
        _validate_revision(context, normalized_drafts, live_documents)
    else:
        _validate_mode(change_set, context, normalized_drafts, live_documents)
    _validate_citations(context, normalized_drafts, live_documents)
    return live_documents


def render_draft(
    draft: DraftConcept,
    context: ChangeValidationContext,
    *,
    occurred_at: datetime,
    prospective_drafts: Iterable[DraftConcept] = (),
    live_documents: Mapping[str, OkfDocument] | None = None,
    generated_by: str | None = None,
    legacy_shape: bool = False,
    bundle: BundleInfo | None = None,
    inventory: Inventory | None = None,
) -> str:
    """Render one validated draft as deterministic OKF Markdown.

    ``live_documents`` are the documents the draft was validated against. Without them the
    live wiki is read here, once for every draft that is rendered.

    ``generated_by`` replaces the recorded producer actor, and ``legacy_shape`` reproduces the
    rendering that predates OKF provenance. Both exist so a refresh can compare its canonical
    replacement with the page it would replace; accepted writes use neither.
    """
    concept_id = _normalized_draft_path(draft.path)
    if live_documents is None:
        live_documents = context.repository.scan()
    existing = live_documents.get(concept_id)
    prospective_by_id = {
        _normalized_draft_path(candidate.path): candidate for candidate in prospective_drafts
    }
    source_urn: str | None = None
    source_fields: dict[str, object] = {}
    if draft.type is ConceptType.SOURCE:
        source = context.source
        if source is None or concept_id != source.concept_id:
            raise ChangeSetError("Source drafts require their matching raw source")
        source_urn = SOURCE_RESOURCE_PREFIX + source.sha256
        source_fields = {
            "resource": source_urn,
            "source_sha256": source.sha256,
            "raw_path": source.stored_relative_path.as_posix(),
        }
    citations = sorted(draft.citations, key=lambda item: item.number)

    extras = dict(existing.metadata.model_extra or {}) if existing is not None else {}
    for field in _SOURCE_EXTENSION_FIELDS:
        extras.pop(field, None)

    metadata_values: dict[str, object] = {
        "type": draft.type.value,
        "title": draft.title,
        "description": draft.description,
        "tags": draft.tags,
        "timestamp": occurred_at,
    }
    entries: list[dict[str, object]] = []
    if not legacy_shape:
        metadata_values[GENERATED_FIELD] = generated_record(
            by=generated_by or producer_actor(),
            at=occurred_at,
        )
        if citations:
            entries = [
                _source_entry(
                    citation,
                    own_source_urn=source_urn if citation.concept_id == concept_id else None,
                    live_documents=live_documents,
                    prospective_drafts=prospective_by_id,
                )
                for citation in citations
            ]
    if legacy_shape:
        metadata_values.update(extras)
    metadata_values.update(source_fields)

    body = read_citations(draft.body).claims.rstrip()
    if citations:
        body = with_references(
            body,
            (
                _render_citation(
                    citation,
                    live_documents=live_documents,
                    prospective_drafts=prospective_by_id,
                )
                for citation in citations
            ),
        )
    if existing is not None and not legacy_shape:
        inventory = inventory or Inventory.for_concepts(context.repository.root, live_documents)
        if (
            bundle is not None
            and context.mode == "ingest"
            and draft.type in {ConceptType.TOPIC, ConceptType.ENTITY}
        ):
            candidate = existing.model_copy(
                update={
                    "body": body + "\n",
                    "metadata": OkfMetadata.model_validate(metadata_values),
                }
            )
            if equivalent_content(existing, candidate, bundle=bundle, inventory=inventory):
                return authenticated_text(existing)
    if entries:
        if bundle is not None:
            body, entries = render_attribution(body, entries, existing, bundle, inventory)
        metadata_values[SOURCES_FIELD] = entries
    metadata = OkfMetadata.model_validate(metadata_values)
    if existing is not None and not legacy_shape:
        return edit_page(
            existing,
            metadata_values,
            f"{body}\n",
            bundle=bundle or read_bundle_info(context.repository.root),
            inventory=inventory,
        )
    return render_document(metadata, f"{body}\n")


@consistent_originals()
def build_prospective_wiki(
    workspace: Workspace,
    change_set: ChangeSet,
    context: ChangeValidationContext,
    destination: Path,
    occurred_at: datetime,
) -> None:
    """Build and lint the complete wiki tree that a proposal would produce.

    What other programs keep in the live wiki is no part of a proposal and is not copied.
    """
    live_documents = validate_change_set(change_set, context)
    revision = context.revision
    if context.current_roots or (revision and revision.action == "verify"):
        view = EvidenceView(context.repository.root, live_documents, occurred_at, workspace)
        if any(view.check(k).reason for k in context.current_roots):
            raise AgentRunError(
                "query citation is not current", reason=AgentFailure.EVIDENCE_CHANGED
            )
        if revision and revision.action == "verify":
            binding = view.check(revision.key, bind=True)
            if not binding.digest:
                raise ChangeSetError("Cannot verify a page with unresolved evidence.")
            revision = replace(revision, evidence_digest=binding.digest)
    _validate_destination_location(workspace.root, destination)
    _require_empty_destination(destination)
    _validate_copy_symlinks(workspace.wiki_dir)
    try:
        shutil.copytree(
            workspace.wiki_dir,
            destination,
            dirs_exist_ok=path_exists(destination),
            symlinks=False,
            ignore=names_of_other_programs,
        )
        bundle = read_bundle_info(destination)
        inventory = (
            Inventory.for_concepts(destination, live_documents)
            if any(d.operation is ChangeOperation.REPLACE for d in change_set.drafts)
            else None
        )
        for draft in change_set.drafts:
            target = concept_path(destination, _normalized_draft_path(draft.path))
            target.parent.mkdir(parents=True, exist_ok=True)
            # Patch the authenticated copy. A permitted internal symlink has been
            # materialized as a regular file by copytree.
            key = _normalized_draft_path(draft.path)
            if key in live_documents:
                live_documents[key] = live_documents[key].model_copy(update={"path": target})
            if context.mode == "maintenance" and revision and key == revision.key:
                target.write_text(
                    revise(live_documents[key], revision, draft.title, draft.body, occurred_at),
                    encoding="utf-8",
                )
                continue
            target.write_text(
                render_draft(
                    draft,
                    context,
                    occurred_at=occurred_at,
                    prospective_drafts=change_set.drafts,
                    bundle=bundle,
                    inventory=inventory,
                    live_documents=live_documents,
                ),
                encoding="utf-8",
            )
        regenerate_indexes(destination, preserve_custom=True)
        prepend_log_entry(destination, change_set.summary, date=occurred_at)
    except (OSError, OkfError) as exc:
        raise ChangeSetError(f"could not build prospective wiki: {exc}") from exc

    findings = lint_bundle(destination, workspace)
    if has_errors(findings):
        codes = ", ".join(sorted({item.code for item in findings if item.severity == "error"}))
        raise ChangeSetError(f"prospective wiki failed deterministic lint: {codes}")


def _normalized_draft_path(value: str) -> str:
    if _CANONICAL_DRAFT_PATH.fullmatch(value) is None:
        raise ChangeSetError(
            f"concept path must be canonical <category>/<lowercase-ascii-slug>: {value}"
        )
    try:
        concept_path(Path("/bundle"), value)
    except OkfError as exc:
        raise ChangeSetError(str(exc)) from exc
    return value


def _validate_category(concept_id: str, concept_type: ConceptType) -> None:
    parts = PurePosixPath(concept_id).parts
    expected = CATEGORY_BY_TYPE[concept_type]
    if not parts or parts[0] != expected:
        raise ChangeSetError(
            f"{concept_type.value} path must be in the {expected} category: {concept_id}"
        )
    if len(parts) < 2:
        raise ChangeSetError(
            f"{concept_type.value} path must include a concept name below {expected}: {concept_id}"
        )


def _validate_operation(
    concept_id: str,
    draft: DraftConcept,
    live_documents: dict[str, OkfDocument],
    live_ids: dict[str, str],
) -> None:
    """Check a draft against the live wiki, whose IDs are given by their case-folded form."""
    existing = live_documents.get(concept_id)
    if draft.operation is ChangeOperation.CREATE:
        collision = live_ids.get(concept_id.casefold())
        if collision is not None:
            raise ChangeSetError(f"create target already exists: {collision}")
        return
    if existing is None:
        raise ChangeSetError(f"replace target does not exist: {concept_id}")
    if existing.metadata.type == "Attested Computation":
        raise ChangeSetError("cannot edit an Attested Computation")
    if draft.base_digest != existing.digest:
        raise ChangeSetError(f"replace target has a stale base digest: {concept_id}")


def _validate_revision(
    context: ChangeValidationContext,
    drafts: dict[str, DraftConcept],
    documents: dict[str, OkfDocument],
) -> None:
    revision = context.revision
    if not revision or revision.key not in drafts or revision.key not in documents:
        raise ChangeSetError("A revision needs an existing page.")
    draft = drafts[revision.key]
    doc = documents[revision.key]
    if draft.operation != ChangeOperation.REPLACE or draft.type.value != doc.metadata.type:
        raise ChangeSetError("A revision cannot change page identity.")
    if revision.action == "version":
        source = context.source
        if (
            draft.type != ConceptType.SOURCE
            or source is None
            or revision.successor != source.concept_id
            or set(drafts) != {revision.key, source.concept_id}
            or drafts[source.concept_id].operation != ChangeOperation.CREATE
            or drafts[source.concept_id].type != ConceptType.SOURCE
        ):
            raise ChangeSetError("A source update requires a new Source.")
    elif len(drafts) != 1 or context.source is not None:
        raise ChangeSetError("Only one existing page can be revised.")
    elif revision.successor:
        target = documents.get(revision.successor)
        if (
            revision.action != "lifecycle"
            or revision.status != "deprecated"
            or not target
            or target == doc
            or (target.metadata.model_extra or {}).get("status", "stable") != "stable"
        ):
            raise ChangeSetError("Select a different stable replacement.")


def _validate_mode(
    change_set: ChangeSet,
    context: ChangeValidationContext,
    normalized_drafts: dict[str, DraftConcept],
    live_documents: dict[str, OkfDocument],
) -> None:
    if context.mode == "ingest":
        source = context.source
        if source is None:
            raise ChangeSetError("ingestion validation requires a raw source")
        if change_set.source_sha256 != source.sha256:
            raise ChangeSetError("change set source_sha256 does not match the raw source")
        source_drafts = [
            (concept_id, draft)
            for concept_id, draft in normalized_drafts.items()
            if draft.type is ConceptType.SOURCE
        ]
        if len(source_drafts) != 1:
            raise ChangeSetError("ingestion requires exactly one Source draft")
        if source_drafts[0][0] != source.concept_id:
            raise ChangeSetError(
                f"ingestion Source path must match source concept: {source.concept_id}"
            )
        if any(draft.type is ConceptType.SYNTHESIS for draft in normalized_drafts.values()):
            raise ChangeSetError("ingestion cannot create a Synthesis concept")
        return

    if context.mode != "synthesis":
        raise ChangeSetError(f"unknown change validation mode: {context.mode}")
    if context.source is not None or change_set.source_sha256 is not None:
        raise ChangeSetError("synthesis validation must not include a source")
    draft_items = list(normalized_drafts.items())
    if len(draft_items) != 1 or draft_items[0][1].type is not ConceptType.SYNTHESIS:
        raise ChangeSetError("synthesis mode requires exactly one Synthesis draft")

    concept_id, draft = draft_items[0]
    if draft.operation is ChangeOperation.REPLACE:
        existing = live_documents.get(concept_id)
        if existing is None or existing.metadata.type != ConceptType.SYNTHESIS.value:
            raise ChangeSetError("synthesis replacement target must be an existing Synthesis")


def _validate_markers(concept_id: str, draft: DraftConcept) -> None:
    citation_numbers = [citation.number for citation in draft.citations]
    markers = _claim_markers(draft.body, concept_id, frozenset(citation_numbers))
    marker_order = list(dict.fromkeys(markers))
    all_numbers = sorted(set(markers) | set(citation_numbers))
    expected = list(range(1, max(all_numbers) + 1)) if all_numbers else []
    if all_numbers != expected or (marker_order and marker_order != expected):
        raise ChangeSetError(f"citation numbers must be contiguous starting at 1: {concept_id}")
    if set(markers) != set(citation_numbers) or len(citation_numbers) != len(set(citation_numbers)):
        raise ChangeSetError(f"citation markers do not match structured citations: {concept_id}")


def _validate_citations(
    context: ChangeValidationContext,
    normalized_drafts: dict[str, DraftConcept],
    live_documents: dict[str, OkfDocument],
) -> None:
    prospective_types = {
        concept_id: draft.type.value for concept_id, draft in normalized_drafts.items()
    }
    live_types = {
        concept_id: document.metadata.type for concept_id, document in live_documents.items()
    }

    for concept_id, draft in normalized_drafts.items():
        # Maintenance patches the existing page. Its bindings live in the Markdown
        # and are protected by revise() and prospective lint, not a model draft.
        if (
            context.revision
            and context.mode == "maintenance"
            and context.revision.key == concept_id
        ):
            continue
        _validate_markers(concept_id, draft)
        for citation in draft.citations:
            live_type = live_types.get(citation.concept_id)
            if (
                context.mode == "ingest"
                and live_type is not None
                and citation.concept_id not in prospective_types
                and citation.concept_id not in context.readable_concepts
            ):
                raise ChangeSetError("ingestion citation must target a completely read concept")
            if context.mode == "synthesis":
                if draft.operation is ChangeOperation.REPLACE and citation.concept_id == concept_id:
                    raise ChangeSetError(f"synthesis replacement cannot cite itself: {concept_id}")
                if live_type is None:
                    raise ChangeSetError(
                        "synthesis citation must target an existing live concept: "
                        f"{citation.concept_id}"
                    )
                if citation.concept_id not in context.readable_concepts:
                    raise ChangeSetError(
                        f"synthesis citation target was not read: {citation.concept_id}"
                    )
                target_type = live_type
            else:
                target_type = prospective_types.get(citation.concept_id) or live_type
            if target_type is None:
                raise ChangeSetError(f"citation target does not exist: {citation.concept_id}")
            if citation.start_line is None:
                continue
            if target_type != ConceptType.SOURCE.value:
                raise ChangeSetError(
                    f"citation line range must target a Source: {citation.concept_id}"
                )
            source = context.source
            if source is not None and citation.concept_id == source.concept_id:
                assert citation.end_line is not None
                if citation.end_line > source.line_count:
                    raise ChangeSetError(
                        "citation span is outside raw source lines "
                        f"1-{source.line_count}: {citation.concept_id}"
                    )


def _claim_markers(body: str, concept_id: str, cited: frozenset[int]) -> tuple[int, ...]:
    scan = read_citations(body).claim_markers(cited)
    if scan.problem is MarkerProblem.TOO_MANY:
        raise ChangeSetError(f"too many citation markers: {concept_id}")
    if scan.problem is not None:
        raise ChangeSetError(f"citation number exceeds supported limits: {concept_id}")
    return scan.numbers


def _citation_title(
    citation: Citation,
    *,
    live_documents: Mapping[str, OkfDocument],
    prospective_drafts: dict[str, DraftConcept],
) -> str:
    prospective = prospective_drafts.get(citation.concept_id)
    existing = live_documents.get(citation.concept_id)
    if prospective is not None:
        return prospective.title
    if existing is not None:
        return existing.metadata.title or PurePosixPath(citation.concept_id).name
    raise ChangeSetError(f"citation target does not exist: {citation.concept_id}")


def _source_entry(
    citation: Citation,
    *,
    own_source_urn: str | None,
    live_documents: Mapping[str, OkfDocument],
    prospective_drafts: dict[str, DraftConcept],
) -> dict[str, object]:
    """Project one citation into an OKF ``sources`` entry keyed by its citation number.

    A Source concept derives from its raw bytes, so a citation of itself names their URN rather
    than adding a path that would point back at the concept.
    """
    entry: dict[str, object] = {
        "id": str(citation.number),
        "resource": own_source_urn or reference_target(citation),
        "title": _citation_title(
            citation,
            live_documents=live_documents,
            prospective_drafts=prospective_drafts,
        ),
    }
    if citation.start_line is not None:
        assert citation.end_line is not None
        entry[RAW_LINES_FIELD] = {"start": citation.start_line, "end": citation.end_line}
    return entry


def _render_citation(
    citation: Citation,
    *,
    live_documents: Mapping[str, OkfDocument],
    prospective_drafts: dict[str, DraftConcept],
) -> str:
    title = _citation_title(
        citation,
        live_documents=live_documents,
        prospective_drafts=prospective_drafts,
    )
    return render_reference(citation, title)


def _require_empty_destination(destination: Path) -> None:
    if path_is_symlink(destination) or (path_exists(destination) and not path_is_dir(destination)):
        raise ChangeSetError(f"prospective destination must be an empty directory: {destination}")
    if path_is_dir(destination):
        try:
            if any(destination.iterdir()):
                raise ChangeSetError(f"prospective destination must be empty: {destination}")
        except OSError as exc:
            raise ChangeSetError(
                f"could not inspect prospective destination: {destination}"
            ) from exc


def _validate_destination_location(workspace_root: Path, destination: Path) -> None:
    resolved_workspace = workspace_root.resolve(strict=False)
    resolved_destination = destination.resolve(strict=False)
    if resolved_destination.is_relative_to(resolved_workspace):
        raise ChangeSetError(
            "prospective destination must be outside the live workspace and "
            f"outside the live wiki: {destination}"
        )


def _validate_copy_symlinks(root: Path) -> None:
    resolved_root = root.resolve(strict=False)
    try:
        for path in bundle_entries(root):
            if not path_is_symlink(path):
                continue
            try:
                target = path.resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                raise ChangeSetError(f"wiki contains an unsafe symlink: {path}") from exc
            if not target.is_relative_to(resolved_root):
                raise ChangeSetError(f"wiki symlink escapes the bundle: {path}")
    except OSError as exc:
        raise ChangeSetError(f"could not inspect wiki links: {root}") from exc
