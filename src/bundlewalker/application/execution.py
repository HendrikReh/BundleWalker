# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Per-call dependencies, workspace admission and worker dispatch for application services."""

from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from bundlewalker.application.contracts import EvidenceResult
from bundlewalker.application.errors import public_errors
from bundlewalker.coordination import expensive_operation, off_event_loop, workspace_lock
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.snapshot import Snapshot, read_snapshot
from bundlewalker.originals import consistent_originals
from bundlewalker.transactions import recover_transactions
from bundlewalker.workflows import ask as ask_workflow
from bundlewalker.workflows import ingest as ingest_workflow
from bundlewalker.workflows import lint as lint_workflow
from bundlewalker.workspace import Workspace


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
    answer_evidence: Callable[[EvidenceResult], None] | None = None


@dataclass(frozen=True, slots=True)
class WorkspaceContext:
    workspace: Workspace
    dependencies: ApplicationDependencies

    @asynccontextmanager
    async def operation(self) -> AsyncGenerator[None]:
        with public_errors():
            async with expensive_operation(self.workspace):
                yield

    async def run[T](self, work: Callable[[], T], *, unreadable: str | None = None) -> T:
        """Do one piece of work off the event loop and report its failures as public errors."""
        with public_errors(unreadable):
            return await off_event_loop(self.workspace, work)

    async def locked_read[T](self, read: Callable[[Workspace], T]) -> T:
        """Capture a consistent input. Do CPU work on detached data after returning."""

        def inspect() -> T:
            recover_transactions(self.workspace)
            with workspace_lock(self.workspace):
                return read(self.workspace)

        async with self.operation():
            return await off_event_loop(self.workspace, inspect)

    async def browse[T](
        self, work: Callable[[Snapshot], T], *, unreadable: str | None = None, point: bool = False
    ) -> T:
        def read() -> T:
            recover_transactions(self.workspace)
            repository = OkfRepository(self.workspace.wiki_dir)
            with (
                consistent_originals(),
                read_snapshot(
                    repository, self.dependencies.clock(), readable=True, point=point
                ) as snapshot,
            ):
                return work(snapshot)

        return await self.run(read, unreadable=unreadable)
