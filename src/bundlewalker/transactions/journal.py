# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""What a transaction records about itself, and how far one record vouches for another.

An entry of the journal is a directory. It holds three records: the manifest, which carries
the phase and is replaced at every step, and the identity and the review, which are written
once. Next to them it holds what the transaction works with: the raw source, the staged wiki
and, during the swap, the old wiki.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import cast

from bundlewalker.domain import (
    MAX_CHANGESET_DRAFTS,
    MAX_CHANGESET_SUMMARY_CHARACTERS,
    ChangeOperation,
    ReviewKind,
    is_concept_id,
)
from bundlewalker.errors import TransactionError
from bundlewalker.paths import relative_parts
from bundlewalker.transactions import disk
from bundlewalker.transactions.plan import Phase
from bundlewalker.workspace import Workspace

SCHEMA_VERSION = 2
MANIFEST_NAME = "manifest.json"
IDENTITY_NAME = "identity.json"
REVIEW_NAME = "review.json"
REVIEW_SCHEMA_VERSION = 1
PROSPECTIVE_NAME = "prospective-wiki"
BACKUP_NAME = "backup-wiki"
RAW_PAYLOAD_NAME = "raw-source"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
REVIEW_ID = re.compile(r"^[0-9a-f]{32}$")
_SCHEMA_V1_PHASES = frozenset({"prepared", "raw-persisted", "swapping", "new-live"})
_SCHEMA_V2_PHASES = frozenset({"prepared", "accepted", "raw-persisted", "swapping", "new-live"})


@dataclass(frozen=True, slots=True)
class ReviewRecord:
    schema_version: int
    transaction_id: str
    kind: ReviewKind
    summary: str
    diff: str
    changed_paths: tuple[str, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class DraftRecord:
    path: str
    operation: ChangeOperation
    base_digest: str | None


@dataclass(frozen=True, slots=True)
class Manifest:
    schema_version: int
    transaction_id: str
    phase: Phase
    prospective_path: str
    backup_path: str
    raw_path: str | None
    raw_sha256: str | None
    summary: str
    drafts: tuple[DraftRecord, ...]
    prospective_digest: str | None = None
    base_wiki_digest: str | None = None


@dataclass(frozen=True, slots=True)
class Identity:
    base_wiki_digest: str
    prospective_digest: str
    review_digest: str | None = None


class IncompleteManifestError(Exception):
    pass


def load_authenticated_identity(
    transaction_dir: Path,
    manifest: Manifest,
) -> Identity:
    identity, _review = authenticated_review_records(transaction_dir, manifest)
    return identity


def authenticated_review_records(
    transaction_dir: Path,
    manifest: Manifest,
) -> tuple[Identity, ReviewRecord]:
    """Load the identity and review record that the manifest and each other vouch for."""
    try:
        identity = load_identity(transaction_dir)
    except IncompleteManifestError as exc:
        raise TransactionError("transaction review identity is unavailable") from exc
    if identity.review_digest is None:
        raise TransactionError("transaction review identity is missing its review digest")
    if (
        manifest.base_wiki_digest != identity.base_wiki_digest
        or manifest.prospective_digest != identity.prospective_digest
    ):
        raise TransactionError("manifest identities do not match transaction review identity")
    review = validate_manifest_review(transaction_dir, manifest)
    if review is None:
        raise TransactionError("pending transaction does not contain a durable review")
    return identity, review


def manifest_paths(
    workspace: Workspace,
    transaction_dir: Path,
    manifest: Manifest,
) -> tuple[Path, Path]:
    prospective = _resolve_workspace_relative(workspace, manifest.prospective_path)
    backup = _resolve_workspace_relative(workspace, manifest.backup_path)
    expected_dir = workspace.root / ".bundlewalker" / "transactions" / manifest.transaction_id
    if transaction_dir.resolve(strict=False) != expected_dir.resolve(strict=False):
        raise TransactionError("transaction directory does not match manifest ID")
    if prospective.resolve(strict=False) != (expected_dir / PROSPECTIVE_NAME).resolve(strict=False):
        raise TransactionError("prospective path is not a safe workspace-relative path")
    if backup.resolve(strict=False) != (expected_dir / BACKUP_NAME).resolve(strict=False):
        raise TransactionError("backup path is not a safe workspace-relative path")
    if prospective.is_symlink() or backup.is_symlink():
        raise TransactionError("transaction wiki paths must not be symlinks")
    if manifest.raw_path is not None:
        validated_raw_manifest_relative(workspace, Path(manifest.raw_path))
    return prospective, backup


def load_manifest(workspace: Workspace, transaction_dir: Path) -> Manifest:
    path = transaction_dir / MANIFEST_NAME
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise IncompleteManifestError from exc
    manifest = parse_manifest_bytes(content)
    manifest_paths(workspace, transaction_dir, manifest)
    return manifest


def parse_manifest_bytes(content: bytes) -> Manifest:
    try:
        parsed: object = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IncompleteManifestError from exc
    if not isinstance(parsed, dict):
        raise IncompleteManifestError
    untyped_values = cast(dict[object, object], parsed)
    if not all(isinstance(key, str) for key in untyped_values):
        raise IncompleteManifestError
    raw_values = cast(dict[str, object], untyped_values)

    try:
        schema_version = _required_int(raw_values, "schema_version")
        transaction_id = _required_string(raw_values, "transaction_id")
        phase_value = _required_string(raw_values, "phase")
        prospective_path = _required_string(raw_values, "prospective_path")
        backup_path = _required_string(raw_values, "backup_path")
        summary = _required_string(raw_values, "summary")
        raw_path = _optional_string(raw_values, "raw_path")
        raw_sha256 = _optional_string(raw_values, "raw_sha256")
        prospective_digest = _optional_string(raw_values, "prospective_digest")
        base_wiki_digest = _optional_string(raw_values, "base_wiki_digest")
        drafts_value = raw_values["drafts"]
    except (KeyError, TypeError, ValueError) as exc:
        raise IncompleteManifestError from exc
    if schema_version not in {1, SCHEMA_VERSION}:
        raise TransactionError(f"unsupported transaction schema version: {schema_version}")
    valid_phases = _SCHEMA_V1_PHASES if schema_version == 1 else _SCHEMA_V2_PHASES
    if phase_value not in valid_phases:
        raise TransactionError(f"invalid transaction phase: {phase_value}")
    if not isinstance(drafts_value, list):
        raise IncompleteManifestError
    drafts: list[DraftRecord] = []
    try:
        for untyped_value in cast(list[object], drafts_value):
            if not isinstance(untyped_value, dict):
                raise TypeError
            untyped_mapping = cast(dict[object, object], untyped_value)
            if not all(isinstance(key, str) for key in untyped_mapping):
                raise TypeError
            value = cast(dict[str, object], untyped_mapping)
            operation_value = _required_string(value, "operation")
            drafts.append(
                DraftRecord(
                    path=canonical_concept_id(_required_string(value, "path")),
                    operation=ChangeOperation(operation_value),
                    base_digest=_optional_string(value, "base_digest"),
                )
            )
    except (TypeError, ValueError) as exc:
        raise IncompleteManifestError from exc

    if not transaction_id or PurePosixPath(transaction_id).name != transaction_id:
        raise TransactionError("transaction ID is not safe")
    if (raw_path is None) != (raw_sha256 is None):
        raise TransactionError("transaction raw identity is incomplete")
    if raw_sha256 is not None and SHA256.fullmatch(raw_sha256) is None:
        raise TransactionError("transaction raw digest is invalid")
    if prospective_digest is not None and SHA256.fullmatch(prospective_digest) is None:
        raise TransactionError("transaction prospective digest is invalid")
    if base_wiki_digest is not None and SHA256.fullmatch(base_wiki_digest) is None:
        raise TransactionError("transaction base wiki digest is invalid")

    manifest = Manifest(
        schema_version=schema_version,
        transaction_id=transaction_id,
        phase=cast(Phase, phase_value),
        prospective_path=prospective_path,
        backup_path=backup_path,
        raw_path=raw_path,
        raw_sha256=raw_sha256,
        summary=summary,
        drafts=tuple(drafts),
        prospective_digest=prospective_digest,
        base_wiki_digest=base_wiki_digest,
    )
    return manifest


def write_manifest(transaction_dir: Path, manifest: Manifest) -> None:
    path = transaction_dir / MANIFEST_NAME
    values: dict[str, object] = {
        "schema_version": manifest.schema_version,
        "transaction_id": manifest.transaction_id,
        "phase": manifest.phase,
        "prospective_path": manifest.prospective_path,
        "backup_path": manifest.backup_path,
        "raw_path": manifest.raw_path,
        "raw_sha256": manifest.raw_sha256,
        "summary": manifest.summary,
        "drafts": [
            {
                "path": draft.path,
                "operation": draft.operation.value,
                "base_digest": draft.base_digest,
            }
            for draft in manifest.drafts
        ],
        "prospective_digest": manifest.prospective_digest,
        "base_wiki_digest": manifest.base_wiki_digest,
    }
    content = (json.dumps(values, indent=2, sort_keys=True) + "\n").encode()
    temporary: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".manifest-",
            dir=transaction_dir,
        )
        temporary = Path(temporary_name)
        with os.fdopen(descriptor, "wb") as manifest_file:
            manifest_file.write(content)
            manifest_file.flush()
            os.fsync(manifest_file.fileno())
        os.replace(temporary, path)
        temporary = None
        disk.sync_directory(transaction_dir)
    except OSError as exc:
        raise TransactionError("could not persist transaction manifest") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_identity(transaction_dir: Path, identity: Identity) -> None:
    path = transaction_dir / IDENTITY_NAME
    values: dict[str, object] = {
        "base_wiki_digest": identity.base_wiki_digest,
        "prospective_digest": identity.prospective_digest,
    }
    if identity.review_digest is not None:
        values["review_digest"] = identity.review_digest
    content = (json.dumps(values, indent=2, sort_keys=True) + "\n").encode()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as identity_file:
            identity_file.write(content)
            identity_file.flush()
            os.fsync(identity_file.fileno())
        disk.sync_directory(transaction_dir)
    except OSError as exc:
        raise TransactionError("could not persist transaction identity") from exc


def load_identity(transaction_dir: Path) -> Identity:
    path = transaction_dir / IDENTITY_NAME
    try:
        parsed: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IncompleteManifestError from exc
    if not isinstance(parsed, dict):
        raise IncompleteManifestError
    values = cast(dict[object, object], parsed)
    base = values.get("base_wiki_digest")
    prospective = values.get("prospective_digest")
    review_digest = values.get("review_digest")
    if (
        not isinstance(base, str)
        or SHA256.fullmatch(base) is None
        or not isinstance(prospective, str)
        or SHA256.fullmatch(prospective) is None
        or (
            "review_digest" in values
            and (not isinstance(review_digest, str) or SHA256.fullmatch(review_digest) is None)
        )
    ):
        raise IncompleteManifestError
    validated_review_digest = review_digest if isinstance(review_digest, str) else None
    return Identity(
        base_wiki_digest=base,
        prospective_digest=prospective,
        review_digest=validated_review_digest,
    )


def validate_manifest_review(
    transaction_dir: Path,
    manifest: Manifest,
) -> ReviewRecord | None:
    if manifest.schema_version == 1:
        return None
    identity = load_identity(transaction_dir)
    if identity.review_digest is None:
        raise TransactionError("schema-v2 transaction identity is missing its review digest")
    review = load_review(transaction_dir, identity.review_digest)
    if review.transaction_id != manifest.transaction_id:
        raise TransactionError("transaction review ID does not match its manifest")
    if review.summary != manifest.summary:
        raise TransactionError("transaction review summary does not match its manifest")
    if review.changed_paths != tuple(draft.path for draft in manifest.drafts):
        raise TransactionError("transaction review paths do not match its manifest")
    return review


def _review_values(record: ReviewRecord) -> dict[str, object]:
    return {
        "changed_paths": list(record.changed_paths),
        "created_at": record.created_at.isoformat(),
        "diff": record.diff,
        "kind": record.kind.value,
        "schema_version": record.schema_version,
        "summary": record.summary,
        "transaction_id": record.transaction_id,
    }


def digest_of_review(transaction_dir: Path) -> str:
    return disk.file_digest(transaction_dir / REVIEW_NAME)


def write_review(transaction_dir: Path, record: ReviewRecord) -> None:
    path = transaction_dir / REVIEW_NAME
    content = (json.dumps(_review_values(record), indent=2, sort_keys=True) + "\n").encode()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as review_file:
            review_file.write(content)
            review_file.flush()
            os.fsync(review_file.fileno())
        disk.sync_directory(transaction_dir)
    except OSError as exc:
        raise TransactionError("could not persist transaction review") from exc


def load_review(transaction_dir: Path, expected_digest: str) -> ReviewRecord:
    if SHA256.fullmatch(expected_digest) is None:
        raise TransactionError("transaction review digest is invalid")
    path = transaction_dir / REVIEW_NAME
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise TransactionError("transaction review is unavailable") from exc
    if hashlib.sha256(content).hexdigest() != expected_digest:
        raise TransactionError("transaction review identity digest does not match")
    try:
        parsed: object = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TransactionError("transaction review is unavailable") from exc
    if not isinstance(parsed, dict):
        raise TransactionError("transaction review is malformed")
    untyped_values = cast(dict[object, object], parsed)
    if not all(isinstance(key, str) for key in untyped_values):
        raise TransactionError("transaction review is malformed")
    values = cast(dict[str, object], untyped_values)
    expected_keys = {
        "changed_paths",
        "created_at",
        "diff",
        "kind",
        "schema_version",
        "summary",
        "transaction_id",
    }
    if set(values) != expected_keys:
        raise TransactionError("transaction review has unexpected fields")
    try:
        schema_version = _required_int(values, "schema_version")
        transaction_id = _required_string(values, "transaction_id")
        kind = ReviewKind(_required_string(values, "kind"))
        summary = _required_string(values, "summary")
        diff = _required_string(values, "diff")
        created_at = datetime.fromisoformat(_required_string(values, "created_at"))
        changed_paths_value = values["changed_paths"]
    except (TypeError, ValueError) as exc:
        raise TransactionError("transaction review is malformed") from exc
    if schema_version != REVIEW_SCHEMA_VERSION:
        raise TransactionError(f"unsupported review schema version: {schema_version}")
    try:
        parsed_uuid = uuid.UUID(transaction_id)
    except ValueError as exc:
        raise TransactionError("transaction review ID is not UUID-safe") from exc
    if parsed_uuid.hex != transaction_id:
        raise TransactionError("transaction review ID is not UUID-safe")
    if not 1 <= len(summary) <= MAX_CHANGESET_SUMMARY_CHARACTERS:
        raise TransactionError("transaction review summary is outside supported bounds")
    if not isinstance(changed_paths_value, list):
        raise TransactionError("transaction review changed paths are malformed")
    changed_paths_values = cast(list[object], changed_paths_value)
    if not 1 <= len(changed_paths_values) <= MAX_CHANGESET_DRAFTS:
        raise TransactionError("transaction review changed paths are outside supported bounds")
    try:
        changed_paths = tuple(_canonical_review_concept_id(value) for value in changed_paths_values)
    except (TypeError, TransactionError) as exc:
        raise TransactionError("transaction review changed paths are malformed") from exc
    if len(changed_paths) != len(set(changed_paths)):
        raise TransactionError("transaction review changed paths are not unique")
    return ReviewRecord(
        schema_version=schema_version,
        transaction_id=transaction_id,
        kind=kind,
        summary=summary,
        diff=diff,
        changed_paths=changed_paths,
        created_at=created_at,
    )


def _canonical_review_concept_id(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("review changed path")
    canonical = canonical_concept_id(value)
    if canonical != value:
        raise TransactionError("review changed path is not canonical")
    return canonical


def _required_string(values: dict[str, object], key: str) -> str:
    value = values[key]
    if not isinstance(value, str):
        raise TypeError(key)
    return value


def _optional_string(values: dict[str, object], key: str) -> str | None:
    value = values.get(key)
    if value is not None and not isinstance(value, str):
        raise TypeError(key)
    return value


def _required_int(values: dict[str, object], key: str) -> int:
    value = values[key]
    if type(value) is not int:
        raise TypeError(key)
    return value


def canonical_concept_id(value: str) -> str:
    """Return the concept ID that a draft path of a manifest names, or fail if it names none.

    A manifest has always been read leniently here: a ``.md`` suffix and doubled or trailing
    slashes are dropped. What comes out has to be a concept ID by the rule of the package.
    """
    without_suffix = value[:-3] if value.endswith(".md") else value
    relative = PurePosixPath(without_suffix)
    if (
        not without_suffix
        or relative.is_absolute()
        or any(part in {".", ".."} for part in without_suffix.split("/"))
        or not is_concept_id(relative.as_posix())
    ):
        raise TransactionError(f"unsafe draft path in transaction manifest: {value!r}")
    return relative.as_posix()


def validated_raw_manifest_relative(workspace: Workspace, value: Path) -> str:
    relative = PurePosixPath(value.as_posix())
    configured_raw = PurePosixPath(workspace.config.raw_dir)
    if (
        relative_parts(workspace.config.raw_dir) is None
        or relative_parts(value.as_posix()) is None
        or not relative.is_relative_to(configured_raw)
        or relative == configured_raw
    ):
        raise TransactionError("raw path is not a safe workspace-relative path")
    return relative.as_posix()


def _resolve_workspace_relative(workspace: Workspace, value: str) -> Path:
    parts = relative_parts(value)
    if parts is None:
        raise TransactionError(f"path is not a safe workspace-relative path: {value!r}")
    resolved_root = workspace.root.resolve(strict=False)
    candidate = workspace.root.joinpath(*parts)
    if not candidate.resolve(strict=False).is_relative_to(resolved_root):
        raise TransactionError(f"path is not a safe workspace-relative path: {value}")
    return candidate
