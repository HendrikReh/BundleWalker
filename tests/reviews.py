# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Build a small workspace and bring a proposal to review in it, without a model."""

from datetime import UTC, datetime
from pathlib import Path

from bundlewalker.changes import ChangeValidationContext
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    ConceptType,
    DraftConcept,
    OkfMetadata,
    ReviewKind,
)
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import PreparedTransaction, prepare_transaction
from bundlewalker.workspace import Workspace, initialize_workspace, load_raw_source

NOW = datetime(2026, 7, 20, 9, 0, tzinfo=UTC)


def workspace_with_agents(root: Path) -> Workspace:
    workspace = initialize_workspace(root, occurred_at=NOW)
    (workspace.wiki_dir / "topics" / "agents.md").write_text(
        render_document(
            OkfMetadata(
                type="Topic",
                title="Agents",
                description="Knowledge about agents.",
                timestamp=NOW,
            ),
            "# Agents\n\nAgents can use tools.\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)
    return workspace


def prepare_ingestion(workspace: Workspace, name: str = "notes") -> PreparedTransaction:
    source_path = workspace.root.parent / f"{workspace.root.name}-{name}.txt"
    source_path.write_bytes(f"{name} first line\n{name} second line\n".encode())
    source = load_raw_source(source_path, workspace)
    draft = DraftConcept(
        operation=ChangeOperation.CREATE,
        path=source.concept_id,
        type=ConceptType.SOURCE,
        title=f"Source {name}",
        description=f"Knowledge about {name}.",
        tags=["test"],
        body=f"# Source {name}\n\nA grounded claim [1].\n",
        citations=[Citation(number=1, concept_id=source.concept_id, start_line=1, end_line=2)],
    )
    return prepare_transaction(
        workspace,
        ChangeSet(
            summary=f"Integrated {name}.",
            source_sha256=source.sha256,
            drafts=[draft],
        ),
        ChangeValidationContext(
            mode="ingest",
            repository=OkfRepository(workspace.wiki_dir),
            readable_concepts=frozenset(),
            source=source,
        ),
        source,
        NOW,
        kind=ReviewKind.INGESTION,
    )
