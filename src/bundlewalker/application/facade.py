# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Workspace-bound async use cases shared by delivery adapters.

Every use case is a coroutine, and none of them reads or writes the workspace on the event
loop: that work runs on a worker thread (``off_event_loop``), so a server keeps answering
other requests while one of them is busy with a large wiki.
"""

import binascii
from base64 import b64decode, urlsafe_b64encode
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Literal, NoReturn
from urllib.parse import quote

from bundlewalker.application import maintenance
from bundlewalker.application.contracts import (
    MAX_CONCEPT_PAGE_SIZE,
    MAX_QUESTION_CHARACTERS,
    MAX_SEARCH_CHARACTERS,
    AnswerResult,
    ConceptContent,
    ConceptPage,
    ConceptSearchResult,
    ConceptSummaryResult,
    EvidenceItem,
    EvidenceResult,
    IngestionResult,
    InlineSource,
    LintResult,
    MutationResult,
    PendingReviewSummary,
    RefreshResult,
    Relationship,
    RelationshipResult,
    ReviewResult,
    SynthesisResult,
    WorkspaceStatus,
)
from bundlewalker.application.errors import (
    ApplicationError,
    ApplicationErrorCode,
    translate_error,
)
from bundlewalker.coordination import off_event_loop, workspace_lock
from bundlewalker.domain import CitedAnswer, OkfDocument, is_concept_id
from bundlewalker.errors import BundleWalkerError, TransactionError
from bundlewalker.okf.attribution import read_attribution
from bundlewalker.okf.bundle import read_bundle_info
from bundlewalker.okf.computations import computation_state
from bundlewalker.okf.current import current_target
from bundlewalker.okf.fields import normalize_fields
from bundlewalker.okf.graph import edges_for
from bundlewalker.okf.lint import verified_line_counts
from bundlewalker.okf.provenance import format_timestamp
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.repository import ConceptSummary, OkfRepository, SkippedDocument
from bundlewalker.okf.signals import evaluate
from bundlewalker.retrieval import search_documents
from bundlewalker.transactions import (
    TransactionReview,
    apply_pending_review,
    discard_pending_review,
    ensure_no_pending_review,
    get_pending_review,
    recover_transactions,
)
from bundlewalker.workflows import ask as ask_workflow
from bundlewalker.workflows import ingest as ingest_workflow
from bundlewalker.workflows import lint as lint_workflow
from bundlewalker.workspace import RawSource, Workspace, load_inline_source

_INVALID_CONCEPT_ID_MESSAGE = "concept ID must be a normalized relative path"
_INVALID_CURSOR_MESSAGE = "concept cursor is invalid"


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class ApplicationDependencies:
    environment: Mapping[str, str] | None = None
    ingestion_runner: ingest_workflow.IngestionRunner | None = None
    query_runner: ask_workflow.QueryRunner | None = None
    refresh_runner: ask_workflow.RefreshQueryRunner | None = None
    semantic_lint_runner: lint_workflow.SemanticLintRunner | None = None
    clock: Callable[[], datetime] = _utc_now


class WorkspaceApplication:
    """Adapter-neutral, asynchronous use cases bound to one workspace."""

    def __init__(
        self,
        workspace: Workspace,
        dependencies: ApplicationDependencies | None = None,
    ) -> None:
        self.workspace = workspace
        self.dependencies = dependencies or ApplicationDependencies()

    async def status(self) -> WorkspaceStatus:
        def read() -> WorkspaceStatus:
            recover_transactions(self.workspace)
            bundle = OkfRepository(self.workspace.wiki_dir).scan_readable()
            counts = Counter(document.metadata.type for document in bundle.documents.values())
            pending = get_pending_review(self.workspace)
            return WorkspaceStatus(
                display_name=self.workspace.root.name,
                config_version=self.workspace.config.version,
                concept_counts=dict(sorted(counts.items())),
                pending_review=_to_review_summary(pending),
                invalid_documents=len(bundle.skipped),
            )

        try:
            return await off_event_loop(self.workspace, read)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def list_concepts(
        self,
        *,
        cursor: str | None = None,
        limit: int = MAX_CONCEPT_PAGE_SIZE,
    ) -> ConceptPage:
        if not 1 <= limit <= MAX_CONCEPT_PAGE_SIZE:
            raise ApplicationError(
                ApplicationErrorCode.INVALID_INPUT,
                f"concept page limit must be between 1 and {MAX_CONCEPT_PAGE_SIZE}",
            )

        def read() -> ConceptPage:
            recover_transactions(self.workspace)
            documents = OkfRepository(self.workspace.wiki_dir).scan_readable().documents
            ordered_ids = sorted(documents)
            start = _cursor_start(ordered_ids, cursor)
            selected = ordered_ids[start : start + limit]
            next_cursor = (
                _encode_cursor(selected[-1])
                if selected and start + limit < len(ordered_ids)
                else None
            )
            return ConceptPage(
                items=tuple(_concept_summary(documents[concept_id]) for concept_id in selected),
                next_cursor=next_cursor,
            )

        try:
            return await off_event_loop(self.workspace, read)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def relationships(self, concept_id: str) -> RelationshipResult:
        _validate_public_concept_id(concept_id)

        def read() -> RelationshipResult:
            recover_transactions(self.workspace)
            root = self.workspace.wiki_dir
            docs = OkfRepository(root).scan_readable().documents
            doc = docs.get(concept_id)
            if doc is None:
                raise ApplicationError(
                    ApplicationErrorCode.CONCEPT_NOT_FOUND, "concept unavailable"
                )
            bundle = read_bundle_info(root)
            inventory = Inventory.scan(root, (key + ".md" for key in docs))
            edges = edges_for(doc, bundle=bundle, inventory=inventory)
            attribution = read_attribution(doc)
            bindings = attribution.bindings if not attribution.issues else ()
            targets = {edge.target for edge in edges if edge.field == "sources.resource"}
            counts = (
                verified_line_counts(root, self.workspace, [docs[k] for k in targets])
                if any(b.end for b in bindings)
                else {}
            )
            result: dict[Relationship, None] = {}
            for edge in edges:
                if not is_concept_id(edge.target):
                    continue
                target = docs[edge.target]
                matched = (
                    [b for b in bindings if b.resource == edge.href]
                    if edge.field == "sources.resource"
                    else []
                )
                for item in matched or [None]:
                    valid = item and item.end and counts.get(edge.target, 0) >= item.end
                    result[
                        Relationship(
                            target=edge.target,
                            title=(target.metadata.title or edge.target)[:512],
                            field=edge.field,
                            href=edge.href if edge.field == "body" else None,
                            fragment=edge.fragment,
                            label=item.label if item else None,
                            start=item.start if item and valid else None,
                            end=item.end if item and valid else None,
                        )
                    ] = None
                    if len(result) >= 1000:
                        return RelationshipResult(digest=doc.digest, items=tuple(result))
            return RelationshipResult(digest=doc.digest, items=tuple(result))

        try:
            return await off_event_loop(self.workspace, read)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc
        except OSError as exc:
            raise ApplicationError(
                ApplicationErrorCode.OKF_ERROR, "cannot inspect relationships"
            ) from exc

    async def evidence(self, concept_ids: tuple[str, ...]) -> EvidenceResult:
        if not 1 <= len(concept_ids) <= 100:
            raise ApplicationError(ApplicationErrorCode.INVALID_INPUT, "request 1 to 100 concepts")
        for key in concept_ids:
            _validate_public_concept_id(key)

        def read() -> EvidenceResult:
            recover_transactions(self.workspace)
            now = self.dependencies.clock()
            root = self.workspace.wiki_dir
            docs = OkfRepository(root).scan_readable().documents
            bundle = read_bundle_info(root)
            inventory = Inventory.scan(root, (name + ".md" for name in docs))
            result: list[EvidenceItem] = []
            for key in dict.fromkeys(concept_ids):
                doc = docs.get(key)
                if doc is None:
                    raise ApplicationError(
                        ApplicationErrorCode.CONCEPT_NOT_FOUND, "concept unavailable"
                    )
                signals = evaluate(normalize_fields(doc.metadata.model_extra or {}), now=now)
                successor = current_target(key, documents=docs, bundle=bundle, inventory=inventory)
                computation = computation_state(doc, bundle=bundle, inventory=inventory)
                result.append(
                    EvidenceItem(
                        concept_id=key,
                        digest=doc.digest,
                        as_of=format_timestamp(now),
                        trust=signals.trust,
                        freshness=signals.freshness,
                        status=signals.status,
                        raw_status=signals.raw_status[:128] if signals.raw_status else None,
                        current=signals.current,
                        historical=signals.historical,
                        computation=computation.state,
                        successor=successor
                        if successor != key and successor and is_concept_id(successor)
                        else None,
                    )
                )
            return EvidenceResult(items=tuple(result))

        try:
            return await off_event_loop(self.workspace, read)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc
        except OSError as exc:
            raise ApplicationError(
                ApplicationErrorCode.OKF_ERROR, "cannot inspect evidence"
            ) from exc

    async def read_concept(self, concept_id: str) -> ConceptContent:
        _validate_public_concept_id(concept_id)

        def read() -> ConceptContent:
            recover_transactions(self.workspace)
            document = OkfRepository(self.workspace.wiki_dir).find_readable(concept_id)
            if document is None:
                raise ApplicationError(
                    ApplicationErrorCode.CONCEPT_NOT_FOUND,
                    f"concept does not exist: {concept_id}",
                )
            if isinstance(document, SkippedDocument):
                raise ApplicationError(
                    ApplicationErrorCode.OKF_ERROR,
                    "concept is not a valid OKF document; run lint for the reason",
                    detail=f"{document.reason}: {self.workspace.wiki_dir.joinpath(document.path)}",
                )
            summary = _concept_summary(document)
            markdown = document.path.read_text(encoding="utf-8")
            return ConceptContent(
                **summary.model_dump(),
                markdown=markdown,
                digest=document.digest,
            )

        try:
            return await off_event_loop(self.workspace, read)
        except ApplicationError:
            raise
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc
        except OSError as exc:
            raise ApplicationError(
                ApplicationErrorCode.OKF_ERROR,
                "concept could not be read",
            ) from exc

    async def search_concepts(
        self,
        query: str,
        *,
        concept_type: str | None = None,
        limit: int = 10,
        current_only: bool = False,
    ) -> ConceptSearchResult:
        if not query.strip() or len(query) > MAX_SEARCH_CHARACTERS:
            raise ApplicationError(
                ApplicationErrorCode.INVALID_INPUT,
                "search query must be non-empty and within the supported limit",
            )

        def search() -> ConceptSearchResult:
            recover_transactions(self.workspace)
            bundle = OkfRepository(self.workspace.wiki_dir).scan_readable()
            matches = search_documents(
                bundle.documents.values(),
                query,
                concept_type,
                limit,
                current_only=current_only,
                bundle=read_bundle_info(self.workspace.wiki_dir) if current_only else None,
                inventory=Inventory.for_concepts(self.workspace.wiki_dir, bundle.documents)
                if current_only
                else None,
            )
            return ConceptSearchResult(
                items=tuple(_concept_summary_result(item) for item in matches)
            )

        try:
            return await off_event_loop(self.workspace, search)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def ask(
        self, question: str, *, explicit_model: str | None, current_only: bool = False
    ) -> AnswerResult:
        if len(question) > MAX_QUESTION_CHARACTERS:
            raise ApplicationError(
                ApplicationErrorCode.INVALID_INPUT,
                "question exceeds the supported limit",
            )
        try:
            occurred_at = self.dependencies.clock()
            answered = await ask_workflow.answer_question(
                self.workspace,
                question,
                explicit_model=explicit_model,
                current_only=current_only,
                as_of=occurred_at,
                environment=self.dependencies.environment,
                runner=self.dependencies.query_runner,
            )
            return await off_event_loop(
                self.workspace,
                partial(_answer_result, self.workspace, answered.answer),
            )
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def lint(
        self,
        *,
        semantic: bool,
        explicit_model: str | None,
        profile: Literal["workspace", "okf"] = "workspace",
    ) -> LintResult:
        try:
            result = await lint_workflow.run_lint(
                self.workspace,
                semantic=semantic,
                explicit_model=explicit_model,
                environment=self.dependencies.environment,
                runner=self.dependencies.semantic_lint_runner,
                profile=profile,
            )
            return LintResult(
                findings=result.findings,
                deterministic_has_errors=result.deterministic_has_errors,
            )
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def inspect_bundle[T](self, read: Callable[[Workspace], T]) -> T:
        """Read a consistent managed bundle, including any associated originals."""

        def inspect() -> T:
            recover_transactions(self.workspace)
            with workspace_lock(self.workspace):
                return read(self.workspace)

        try:
            return await off_event_loop(self.workspace, inspect)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def prepare_revision(self, request: maintenance.Maintenance) -> ReviewResult:
        def stage() -> ReviewResult:
            review_id = maintenance.prepare(self.workspace, request, self.dependencies.clock())
            result = _required_review_result(self.workspace)
            if result.review_id != review_id:
                raise TransactionError("pending review changed")
            return result

        try:
            return await off_event_loop(self.workspace, stage)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def get_pending_review(self) -> ReviewResult | None:
        try:
            review = await off_event_loop(
                self.workspace,
                partial(get_pending_review, self.workspace),
            )
            return _to_review_result(review)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def prepare_file_ingestion(
        self,
        source_path: Path,
        *,
        explicit_model: str | None,
    ) -> IngestionResult:
        try:
            outcome = await ingest_workflow.prepare_ingestion(
                self.workspace,
                source_path,
                explicit_model=explicit_model,
                environment=self.dependencies.environment,
                runner=self.dependencies.ingestion_runner,
                occurred_at=self.dependencies.clock(),
            )
            return await off_event_loop(
                self.workspace,
                partial(_ingestion_result, self.workspace, outcome),
            )
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def prepare_ingestion(
        self,
        source: InlineSource,
        *,
        explicit_model: str | None,
    ) -> IngestionResult:

        def load() -> RawSource:
            recover_transactions(self.workspace)
            return load_inline_source(source.source_name, source.content, self.workspace)

        try:
            raw_source = await off_event_loop(self.workspace, load)
            outcome = await ingest_workflow.prepare_raw_ingestion(
                self.workspace,
                raw_source,
                explicit_model=explicit_model,
                environment=self.dependencies.environment,
                runner=self.dependencies.ingestion_runner,
                occurred_at=self.dependencies.clock(),
            )
            return await off_event_loop(
                self.workspace,
                partial(_ingestion_result, self.workspace, outcome),
            )
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def prepare_synthesis(
        self,
        question: str,
        *,
        explicit_model: str | None,
        current_only: bool = False,
    ) -> SynthesisResult:
        try:
            occurred_at = self.dependencies.clock()
            await off_event_loop(
                self.workspace,
                partial(ensure_no_pending_review, self.workspace),
            )
            answered = await ask_workflow.answer_question(
                self.workspace,
                question,
                explicit_model=explicit_model,
                current_only=current_only,
                as_of=occurred_at,
                environment=self.dependencies.environment,
                runner=self.dependencies.query_runner,
            )

            def prepare() -> SynthesisResult:
                ask_workflow.prepare_synthesis(self.workspace, answered, occurred_at=occurred_at)
                review = _required_review_result(self.workspace)
                return SynthesisResult(
                    answer=_answer_result(self.workspace, answered.answer),
                    review=review,
                )

            return await off_event_loop(self.workspace, prepare)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def prepare_refresh(
        self,
        instruction: str,
        concept_id: str,
        *,
        explicit_model: str | None,
        current_only: bool = False,
    ) -> RefreshResult:
        if not instruction.strip():
            raise ApplicationError(
                ApplicationErrorCode.INVALID_INPUT,
                "question must not be empty",
            )
        if len(instruction) > MAX_QUESTION_CHARACTERS:
            raise ApplicationError(
                ApplicationErrorCode.INVALID_INPUT,
                "refresh instruction exceeds the supported limit",
            )
        try:
            occurred_at = self.dependencies.clock()
            refreshed = await ask_workflow.answer_synthesis_refresh(
                self.workspace,
                instruction,
                concept_id,
                explicit_model=explicit_model,
                current_only=current_only,
                as_of=occurred_at,
                environment=self.dependencies.environment,
                runner=self.dependencies.refresh_runner,
            )

            def prepare() -> RefreshResult:
                answer = _answer_result(self.workspace, refreshed.answer)
                outcome = ask_workflow.prepare_synthesis_refresh(
                    self.workspace,
                    refreshed,
                    occurred_at=occurred_at,
                )
                if isinstance(outcome, ask_workflow.SynthesisAlreadyCurrent):
                    return RefreshResult(
                        status="current",
                        concept_id=outcome.concept_id,
                        answer=answer,
                        review=None,
                    )
                return RefreshResult(
                    status="pending",
                    concept_id=refreshed.target.concept_id,
                    answer=answer,
                    review=_required_review_result(self.workspace),
                )

            return await off_event_loop(self.workspace, prepare)
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def apply_review(self, review_id: str) -> MutationResult:
        try:
            await off_event_loop(
                self.workspace,
                partial(apply_pending_review, self.workspace, review_id),
            )
            return MutationResult(review_id=review_id, status="applied")
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc

    async def discard_review(self, review_id: str) -> MutationResult:
        try:
            await off_event_loop(
                self.workspace,
                partial(discard_pending_review, self.workspace, review_id),
            )
            return MutationResult(review_id=review_id, status="discarded")
        except BundleWalkerError as exc:
            raise translate_error(exc) from exc


def _answer_result(workspace: Workspace, answer: CitedAnswer) -> AnswerResult:
    rendered = ask_workflow.render_cited_answer(answer, OkfRepository(workspace.wiki_dir))
    return AnswerResult(answer=answer, markdown=rendered)


def _concept_summary(document: OkfDocument) -> ConceptSummaryResult:
    return _concept_summary_result(ConceptSummary.from_document(document))


def _concept_summary_result(summary: ConceptSummary) -> ConceptSummaryResult:
    return ConceptSummaryResult(
        concept_id=summary.concept_id,
        type=summary.type,
        title=summary.title or PurePosixPath(summary.concept_id).name,
        description=summary.description or "",
        tags=summary.tags,
        resource_uri=f"bundlewalker://concept/{quote(summary.concept_id, safe='/')}",
    )


def _to_review_summary(review: TransactionReview | None) -> PendingReviewSummary | None:
    if review is None:
        return None
    return PendingReviewSummary(
        review_id=review.review_id,
        kind=review.kind,
        status=review.status,
        summary=review.summary,
    )


def _to_review_result(review: TransactionReview | None) -> ReviewResult | None:
    if review is None:
        return None
    return ReviewResult(
        review_id=review.review_id,
        kind=review.kind,
        status=review.status,
        summary=review.summary,
        diff=review.diff,
        changed_paths=review.changed_paths,
        created_at=review.created_at,
        resource_uri="bundlewalker://review/pending",
    )


def _required_review_result(workspace: Workspace) -> ReviewResult:
    review = _to_review_result(get_pending_review(workspace))
    if review is None:
        raise TransactionError("workflow preparation returned without a pending review")
    return review


def _ingestion_result(
    workspace: Workspace,
    outcome: ingest_workflow.IngestionOutcome,
) -> IngestionResult:
    if isinstance(outcome, ingest_workflow.DuplicateIngestion):
        return IngestionResult(status="duplicate", review=None)
    return IngestionResult(status="pending", review=_required_review_result(workspace))


def _encode_cursor(concept_id: str) -> str:
    return urlsafe_b64encode(concept_id.encode("utf-8")).decode("ascii").rstrip("=")


def _cursor_start(ordered_ids: list[str], cursor: str | None) -> int:
    if cursor is None:
        return 0
    if not cursor:
        _raise_invalid_cursor()
    try:
        padding = "=" * (-len(cursor) % 4)
        concept_id = b64decode(cursor + padding, altchars=b"-_", validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError, binascii.Error):
        _raise_invalid_cursor()
    if _encode_cursor(concept_id) != cursor:
        _raise_invalid_cursor()
    try:
        _validate_public_concept_id(concept_id)
    except ApplicationError:
        _raise_invalid_cursor()
    for index, candidate in enumerate(ordered_ids):
        if candidate > concept_id:
            return index
    return len(ordered_ids)


def _validate_public_concept_id(concept_id: str) -> None:
    if not is_concept_id(concept_id):
        raise ApplicationError(ApplicationErrorCode.INVALID_INPUT, _INVALID_CONCEPT_ID_MESSAGE)


def _raise_invalid_cursor() -> NoReturn:
    raise ApplicationError(ApplicationErrorCode.INVALID_INPUT, _INVALID_CURSOR_MESSAGE)
