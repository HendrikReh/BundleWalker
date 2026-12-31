# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Prepare human revisions and new immutable source versions for normal review."""

import asyncio
from datetime import datetime
from difflib import unified_diff
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from bundlewalker.application import reviews
from bundlewalker.application.contracts import ReviewResult
from bundlewalker.application.execution import WorkspaceContext
from bundlewalker.application.explorer import invalid, original
from bundlewalker.changes import ChangeValidationContext
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    ConceptType,
    DraftConcept,
    ReviewKind,
)
from bundlewalker.errors import OkfError
from bundlewalker.okf.derived import terminate_diff_chunk
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.revision import Revision
from bundlewalker.transactions import ensure_no_pending_review, prepare_transaction
from bundlewalker.workspace import Workspace, load_inline_source


class Maintenance(BaseModel):
    """A request to change one page. The web interface has the same fields in its request."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    id: str
    digest: str
    action: Literal["edit", "verify", "lifecycle", "version"]
    actor: str = ""
    title: str = ""
    body: str = ""
    status: str = ""
    deadline: str | None = None
    successor: str = ""
    source_name: str = ""
    content: str = ""

    @property
    def revision(self) -> Revision:
        return Revision(
            self.id,
            self.action,
            actor=self.actor,
            status=self.status,
            deadline=self.deadline,
            successor=self.successor,
        )


def source_versions(workspace: Workspace, request: Maintenance) -> tuple[list[str], list[str]]:
    """Return the lines of the accepted source and of the one to replace it with."""
    if request.action != "version" or not request.content.strip():
        raise invalid("Select a replacement text source.")
    old, _ = original(workspace, request.id, request.digest)
    if old == request.content:
        raise invalid("The selected bytes are already current.")
    # Bound very long diffs and preserve the distinction between line endings.
    accepted = old.splitlines(keepends=True)
    proposed = request.content.splitlines(keepends=True)
    if len(accepted) + len(proposed) > 40000:
        raise invalid("Compare sources of up to 40,000 combined lines.")
    return accepted, proposed


def compare(accepted: list[str], proposed: list[str]) -> str:
    """Return the difference. It can take seconds, so do not hold a workspace meanwhile."""
    chunks = unified_diff(accepted, proposed, fromfile="accepted", tofile="proposed")
    return "".join(terminate_diff_chunk(chunk) for chunk in chunks)


def prepare(workspace: Workspace, request: Maintenance, now: datetime) -> str:
    ensure_no_pending_review(workspace)
    revision = request.revision
    repository = OkfRepository(workspace.wiki_dir)
    # Only source replacement needs all existing digests up front. The transaction
    # still validates the entire bundle after taking its lock.
    documents = repository.scan() if revision.action == "version" else None
    try:
        page = (
            documents.get(revision.key) if documents is not None else repository.get(revision.key)
        )
    except OkfError as exc:
        raise invalid("Page changed or unavailable. Reload the explorer.") from exc
    if page is None or page.digest != request.digest:
        raise invalid("Page changed or unavailable. Reload the explorer.")
    source = None
    title = page.metadata.title or page.concept_id
    try:
        editing = revision.action == "edit"
        draft = DraftConcept(
            operation=ChangeOperation.REPLACE,
            path=page.concept_id,
            base_digest=page.digest,
            type=ConceptType(page.metadata.type),
            title=request.title if editing else title,
            body=request.body if editing else page.body or "\n",
            description=page.metadata.description or title,
        )
        drafts = [draft]
        if documents is not None:
            if (page.metadata.model_extra or {}).get("status") == "deprecated":
                raise invalid("Update the current version of this source instead.")
            source_versions(workspace, request)
            source = load_inline_source(request.source_name, request.content, workspace)
            if any(
                (d.metadata.model_extra or {}).get("source_sha256") == source.sha256
                for d in documents.values()
            ):
                raise invalid("This source has already been accepted.")
            revision = Revision(
                page.concept_id, "version", status="deprecated", successor=source.concept_id
            )
            drafts.append(
                DraftConcept(
                    operation=ChangeOperation.CREATE,
                    path=source.concept_id,
                    type=ConceptType.SOURCE,
                    title=request.source_name,
                    description=f"Updated source for {page.concept_id}",
                    body="# Updated source\n\n"
                    f"New version of [{page.concept_id}](/{page.concept_id}.md) [1].",
                    citations=[
                        Citation(
                            number=1,
                            concept_id=source.concept_id,
                            start_line=1,
                            end_line=source.line_count,
                        )
                    ],
                )
            )
        verbs = {
            "verify": "Verify",
            "version": "Replace source",
            "lifecycle": "Update lifecycle for",
            "edit": "Edit",
        }
        changes = ChangeSet(
            summary=f"{verbs[revision.action]} {page.concept_id}",
            drafts=drafts,
            source_sha256=source.sha256 if source else None,
        )
    except (ValidationError, ValueError) as error:
        raise invalid("Check the page type, title, size and proposed content.") from error
    context = ChangeValidationContext("maintenance", repository, frozenset(), source, revision)
    return prepare_transaction(
        workspace,
        changes,
        context,
        source,
        now,
        kind=ReviewKind.SOURCE_REPLACEMENT if source else ReviewKind(revision.action),
    ).transaction_id


async def compare_source(ctx: WorkspaceContext, request: Maintenance) -> str:
    versions = await ctx.locked_read(lambda ws: source_versions(ws, request))
    # Neither the file lock nor the workspace turn is needed for detached lines.
    return await asyncio.to_thread(compare, *versions)


async def prepare_revision(ctx: WorkspaceContext, request: Maintenance) -> ReviewResult:
    def stage() -> ReviewResult:
        clock = ctx.dependencies.clock
        review_id = prepare(ctx.workspace, request, clock())
        return reviews.handoff(ctx.workspace, review_id, clock)

    async with ctx.operation():
        return await ctx.run(stage)
