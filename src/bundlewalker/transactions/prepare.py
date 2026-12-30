# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Staging a validated change set as a durable review."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path, PurePosixPath

from pydantic import ValidationError

from bundlewalker.cancellation import checkpoint
from bundlewalker.changes import (
    ChangeValidationContext,
    build_prospective_wiki,
    require_unchanged_reads,
)
from bundlewalker.domain import ChangeSet, ReviewKind
from bundlewalker.errors import AgentFailure, AgentRunError, TransactionError
from bundlewalker.files import path_exists, path_is_dir, path_is_file, path_is_symlink
from bundlewalker.okf.derived import tree_diff
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.snapshot import consistent_tree
from bundlewalker.transactions import disk, journal, live_wiki, raw_files, storage
from bundlewalker.transactions.journal import DraftRecord, Identity, Manifest, ReviewRecord
from bundlewalker.transactions.reviews import eligible_roots
from bundlewalker.workspace import RawSource, Workspace

_VALIDATION_WORKSPACE_NAME = "validation-workspace"


@dataclass(frozen=True, slots=True)
class PreparedTransaction:
    """Where a review that was just prepared is stored, and what it proposes.

    To apply or discard it takes its workspace and its ID, nothing that only this object has.
    """

    transaction_id: str
    workspace: Workspace
    transaction_dir: Path
    prospective_wiki: Path
    backup_wiki: Path
    summary: str
    diff: str


def _recheck_evidence(
    workspace: Workspace,
    context: ChangeValidationContext,
    prospective: Path,
    drafts: tuple[DraftRecord, ...],
    base_wiki_digest: str,
) -> None:
    """Copying and linting can outlast a deadline or overlap an external edit."""
    if not context.current_roots:
        if context.read_revisions:
            with consistent_tree(workspace.wiki_dir):
                require_unchanged_reads(context.read_revisions, context.repository.get)
        return
    if not eligible_roots(
        workspace,
        context.current_roots,
        context.clock,
        prospective,
        drafts,
        expected_base=base_wiki_digest,
        read_revisions=context.read_revisions,
        resolutions=context.resolutions,
    ):
        raise AgentRunError("query citation is not current", reason=AgentFailure.EVIDENCE_CHANGED)


def prepare_transaction_locked(
    workspace: Workspace,
    change_set: ChangeSet,
    context: ChangeValidationContext,
    raw_source: RawSource | None,
    occurred_at: datetime,
    *,
    kind: ReviewKind,
    transactions_root: Path,
) -> PreparedTransaction:
    _validate_source_pair(context, raw_source)
    live_wiki.validate_configured_wiki(workspace)
    transaction_id = uuid.uuid4().hex
    transaction_dir = transactions_root / transaction_id
    prospective_wiki = transaction_dir / journal.PROSPECTIVE_NAME
    backup_wiki = transaction_dir / journal.BACKUP_NAME
    if path_exists(transaction_dir) or path_is_symlink(transaction_dir):
        raise TransactionError(f"transaction ID is already in use: {transaction_id}")

    # Staging takes many steps and is not atomic, so it happens in scratch storage. The
    # journal only ever gains a complete, authenticated entry, in one rename; an interrupted
    # preparation leaves nothing behind that recovery would have to interpret.
    scratch_root = storage.ensure_scratch_root(workspace)
    staging_dir = scratch_root / f"{storage.STAGING_PREFIX}{transaction_id}"
    staged_prospective = staging_dir / journal.PROSPECTIVE_NAME
    validation_root = staging_dir / _VALIDATION_WORKSPACE_NAME
    owns_staging_dir = False

    try:
        staging_dir.mkdir()
        owns_staging_dir = True
        disk.sync_directory(scratch_root)
        validation_workspace = Workspace(root=validation_root, config=workspace.config)
        checkpoint()
        links = _stage_validation_workspace(workspace, validation_workspace, raw_source)
        checkpoint()
        build_prospective_wiki(
            validation_workspace,
            change_set,
            replace(context, repository=OkfRepository(validation_workspace.wiki_dir)),
            staged_prospective,
            occurred_at,
        )
        checkpoint()
        # The owner must see the difference from the same base the journal binds.
        # Neither materialized tree alone identifies links replaced during Apply.
        diff = "".join(f"Materialize symlink {'wiki/' + name!a}\n" for name in links)
        diff += tree_diff(validation_workspace.wiki_dir, staged_prospective)
        prospective_digest = disk.tree_digest(staged_prospective)
        base_wiki_digest = disk.tree_digest(validation_workspace.wiki_dir)
        drafts = tuple(
            DraftRecord(path=draft.path, operation=draft.operation, base_digest=draft.base_digest)
            for draft in change_set.drafts
        )
        review = ReviewRecord(
            schema_version=journal.REVIEW_SCHEMA_VERSION,
            current_roots=context.current_roots,
            transaction_id=transaction_id,
            kind=kind,
            summary=change_set.summary,
            diff=diff,
            changed_paths=tuple(draft.path for draft in drafts),
            created_at=occurred_at,
        )
        entry = journal.TRANSACTIONS_PATH / transaction_id
        manifest = Manifest(
            schema_version=journal.SCHEMA_VERSION,
            transaction_id=transaction_id,
            phase="prepared",
            prospective_path=(entry / journal.PROSPECTIVE_NAME).as_posix(),
            backup_path=(entry / journal.BACKUP_NAME).as_posix(),
            raw_path=(
                raw_files.validated_raw_relative(workspace, raw_source.stored_relative_path)
                if raw_source is not None
                else None
            ),
            raw_sha256=raw_source.sha256 if raw_source is not None else None,
            summary=change_set.summary,
            drafts=drafts,
            prospective_digest=prospective_digest,
            base_wiki_digest=base_wiki_digest,
        )
        raw_files.write_raw_payload(staging_dir, raw_source)
        disk.remove_tree(validation_root)
        review_digest = journal.write_review(staging_dir, review)
        identity = Identity(
            base_wiki_digest=base_wiki_digest,
            prospective_digest=prospective_digest,
            review_digest=review_digest,
        )
        journal.write_identity(staging_dir, identity)
        journal.write_manifest(staging_dir, manifest)
        _recheck_evidence(workspace, context, staged_prospective, drafts, base_wiki_digest)
        checkpoint()
        storage.publish_staged_transaction(staging_dir, transaction_dir)
        owns_staging_dir = False
    except (OSError, ValidationError) as exc:
        if owns_staging_dir:
            storage.remove_scratch_entry(staging_dir)
        raise TransactionError("could not prepare transaction staging") from exc
    except BaseException:
        if owns_staging_dir:
            storage.remove_scratch_entry(staging_dir)
        raise

    return PreparedTransaction(
        transaction_id=transaction_id,
        workspace=workspace,
        transaction_dir=transaction_dir,
        prospective_wiki=prospective_wiki,
        backup_wiki=backup_wiki,
        summary=change_set.summary,
        diff=diff,
    )


def _stage_validation_workspace(
    workspace: Workspace,
    validation_workspace: Workspace,
    raw_source: RawSource | None,
) -> tuple[str, ...]:
    validation_workspace.root.mkdir(parents=True)
    links = disk.copy_tree_materialized(workspace.wiki_dir, validation_workspace.wiki_dir)
    if path_is_dir(workspace.raw_dir) and not path_is_symlink(workspace.raw_dir):
        disk.copy_tree_materialized(workspace.raw_dir, validation_workspace.raw_dir)
    else:
        validation_workspace.raw_dir.mkdir(parents=True)

    if raw_source is None:
        return links
    relative = raw_files.validated_raw_relative(workspace, raw_source.stored_relative_path)
    destination = validation_workspace.root.joinpath(*PurePosixPath(relative).parts)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if path_exists(destination):
        if path_is_symlink(destination) or not path_is_file(destination):
            raise TransactionError(f"staged raw destination is occupied: {relative}")
        if disk.file_digest(destination) != raw_source.sha256:
            raise TransactionError(f"staged raw destination has a different digest: {relative}")
    else:
        destination.write_bytes(raw_source.content)
    return links


def _validate_source_pair(
    context: ChangeValidationContext,
    raw_source: RawSource | None,
) -> None:
    if context.source != raw_source:
        raise TransactionError("transaction raw source does not match validation context")
    if raw_source is None:
        return
    digest = hashlib.sha256(raw_source.content).hexdigest()
    if digest != raw_source.sha256:
        raise TransactionError("raw source content does not match its SHA-256 digest")
