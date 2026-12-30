# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Workspace-bound async use cases shared by delivery adapters.

Every use case is a coroutine, and none of them reads or writes the workspace on the event
loop: that work runs on a worker thread (``off_event_loop``), so a server keeps answering
other requests while one of them is busy with a large wiki.
"""

from pathlib import Path
from typing import BinaryIO, Literal

from bundlewalker.application import (
    administration,
    audit,
    explorer,
    inspection,
    knowledge,
    maintenance,
    managed,
    model_operations,
    reviews,
)
from bundlewalker.application.administration import Workspace
from bundlewalker.application.contracts import (
    MAX_CONCEPT_PAGE_SIZE,
    AnswerResult,
    ConceptContent,
    ConceptPage,
    ConceptSearchResult,
    EvidenceResult,
    IngestionResult,
    InlineSource,
    LintResult,
    MutationResult,
    PendingReviewSummary,
    RefreshResult,
    RelationshipResult,
    ReviewResult,
    SynthesisResult,
    WorkspaceStatus,
)
from bundlewalker.application.execution import ApplicationDependencies, WorkspaceContext
from bundlewalker.application.knowledge import (
    concept_summary,
    cursor_start,
    encode_cursor,
    validate_public_concept_id,
)

__all__ = [
    "ApplicationDependencies",
    "WorkspaceApplication",
    "concept_summary",
    "cursor_start",
    "encode_cursor",
    "validate_public_concept_id",
]


class WorkspaceApplication:
    """Adapter-neutral, asynchronous use cases bound to one workspace."""

    def __init__(
        self,
        workspace: Workspace,
        dependencies: ApplicationDependencies | None = None,
    ) -> None:
        self.workspace = workspace
        self.dependencies = dependencies or ApplicationDependencies()

    @property
    def _context(self) -> WorkspaceContext:
        return WorkspaceContext(self.workspace, self.dependencies)

    async def library(
        self, selection: managed.Selection, limit: int, cursor: str | None
    ) -> ConceptPage:
        return await knowledge.library(self._context, selection, limit, cursor)

    async def health(self, cursor: str | None) -> managed.Health:
        return await knowledge.health(self._context, cursor)

    async def neighborhood(self, key: str, digest: str, view: managed.View) -> managed.Neighborhood:
        return await knowledge.neighborhood(self._context, key, digest, view)

    async def status(self) -> WorkspaceStatus:
        return await administration.status(self._context)

    async def list_concepts(
        self,
        *,
        cursor: str | None = None,
        limit: int = MAX_CONCEPT_PAGE_SIZE,
    ) -> ConceptPage:
        return await knowledge.list_concepts(self._context, cursor=cursor, limit=limit)

    async def relationships(self, concept_id: str) -> RelationshipResult:
        return await knowledge.relationships(self._context, concept_id)

    async def evidence(self, concept_ids: tuple[str, ...]) -> EvidenceResult:
        return await knowledge.evidence(self._context, concept_ids)

    async def read_concept(self, concept_id: str) -> ConceptContent:
        return await knowledge.read_concept(self._context, concept_id)

    async def search_concepts(
        self,
        query: str,
        *,
        concept_type: str | None = None,
        limit: int = 10,
        current_only: bool = False,
    ) -> ConceptSearchResult:
        return await knowledge.search_concepts(
            self._context, query, concept_type=concept_type, limit=limit, current_only=current_only
        )

    @audit.observed("ask")
    async def ask(
        self, question: str, *, explicit_model: str | None, current_only: bool = False
    ) -> AnswerResult:
        return await model_operations.ask(
            self._context, question, explicit_model=explicit_model, current_only=current_only
        )

    @audit.observed("lint")
    async def lint(
        self,
        *,
        semantic: bool,
        explicit_model: str | None,
        profile: Literal["workspace", "okf"] = "workspace",
    ) -> LintResult:
        return await model_operations.lint(
            self._context, semantic=semantic, explicit_model=explicit_model, profile=profile
        )

    async def export_archive(self, output: BinaryIO) -> None:
        await inspection.export_archive(self._context, output)

    async def export_bundle(self) -> str:
        return await inspection.export_bundle(self._context)

    async def explore_bundle(self) -> explorer.BundleView:
        return await inspection.explore_bundle(self._context)

    async def read_passage(
        self, concept_id: str, digest: str, start: int, end: int | None
    ) -> explorer.Passage:
        return await inspection.read_passage(self._context, concept_id, digest, start, end)

    async def compare_source(self, request: maintenance.Maintenance) -> str:
        return await maintenance.compare_source(self._context, request)

    @audit.observed("prepare_revision")
    async def prepare_revision(self, request: maintenance.Maintenance) -> ReviewResult:
        return await maintenance.prepare_revision(self._context, request)

    async def pending_summary(self) -> PendingReviewSummary | None:
        """Recover and check the current proposal without loading the entire Library."""
        return await self._context.run(
            lambda: reviews.summary(self.workspace, self.dependencies.clock)
        )

    async def get_pending_review(self) -> ReviewResult | None:
        return await reviews.pending(self._context)

    @audit.observed("prepare_ingestion")
    async def prepare_file_ingestion(
        self,
        source_path: Path,
        *,
        explicit_model: str | None,
    ) -> IngestionResult:
        return await model_operations.prepare_file_ingestion(
            self._context, source_path, explicit_model=explicit_model
        )

    @audit.observed("prepare_ingestion")
    async def prepare_ingestion(
        self,
        source: InlineSource,
        *,
        explicit_model: str | None,
    ) -> IngestionResult:
        return await model_operations.prepare_ingestion(
            self._context, source, explicit_model=explicit_model
        )

    @audit.observed("prepare_synthesis")
    async def prepare_synthesis(
        self,
        question: str,
        *,
        explicit_model: str | None,
        current_only: bool = False,
    ) -> SynthesisResult:
        return await model_operations.prepare_synthesis(
            self._context, question, explicit_model=explicit_model, current_only=current_only
        )

    @audit.observed("prepare_refresh")
    async def prepare_refresh(
        self,
        instruction: str,
        concept_id: str,
        *,
        explicit_model: str | None,
        current_only: bool = False,
    ) -> RefreshResult:
        return await model_operations.prepare_refresh(
            self._context,
            instruction,
            concept_id,
            explicit_model=explicit_model,
            current_only=current_only,
        )

    @audit.observed("apply_review")
    async def apply_review(self, review_id: str) -> MutationResult:
        return await reviews.apply(self._context, review_id)

    @audit.observed("discard_review")
    async def discard_review(self, review_id: str) -> MutationResult:
        return await reviews.discard(self._context, review_id)
