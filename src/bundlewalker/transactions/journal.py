# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What a transaction records about itself, and how far one record vouches for another.

An entry of the journal is a directory. It holds three records: the manifest, which carries
the phase and is replaced at every step, and the identity and the review, which are written
once. Next to them it holds what the transaction works with: the raw source, the staged wiki
and, during the swap, the old wiki.

The records are strict models: they are read as they were written, without converting a
value. Files that BundleWalker did not write in this form do not become a record.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    ValidationError,
    model_validator,
)

from bundlewalker.domain import (
    MAX_CHANGESET_DRAFTS,
    MAX_CHANGESET_SUMMARY_CHARACTERS,
    ChangeOperation,
    ReviewKind,
    is_concept_id,
)
from bundlewalker.errors import TransactionError
from bundlewalker.files import path_is_symlink
from bundlewalker.paths import relative_parts
from bundlewalker.transactions import disk
from bundlewalker.transactions.plan import Phase
from bundlewalker.workspace import PRIVATE_DIRECTORY, Workspace

SCHEMA_VERSION = 2
REVIEW_SCHEMA_VERSION = 2
TRANSACTIONS_PATH = PurePosixPath(PRIVATE_DIRECTORY, "transactions")
MANIFEST_NAME = "manifest.json"
IDENTITY_NAME = "identity.json"
REVIEW_NAME = "review.json"
PROSPECTIVE_NAME = "prospective-wiki"
BACKUP_NAME = "backup-wiki"
RAW_PAYLOAD_NAME = "raw-source"
REVIEW_ID = re.compile(r"^[0-9a-f]{32}$")
# The errors of Pydantic that mean a wrong value in what is otherwise a record.
_WRONG_VALUE = frozenset({"literal_error", "string_pattern_mismatch", "value_error"})


class IncompleteManifestError(Exception):
    """A record is missing, or the file in its place is none."""


def _concept_id(value: str) -> str:
    """Return the concept ID that a draft path of a manifest names, or fail if it names none.

    A manifest has always been read leniently here: a ``.md`` suffix and doubled or trailing
    slashes are dropped. What comes out has to be a concept ID by the rule of the package.
    """
    without_suffix = value.removesuffix(".md")
    relative = PurePosixPath(without_suffix)
    if (
        not without_suffix
        or relative.is_absolute()
        or any(part in {".", ".."} for part in without_suffix.split("/"))
        or not is_concept_id(relative.as_posix())
    ):
        raise ValueError(f"unsafe draft path: {value!r}")
    return relative.as_posix()


def _unique_concept_ids(values: tuple[str, ...]) -> tuple[str, ...]:
    if any(_concept_id(value) != value for value in values):
        raise ValueError("a changed path is not a concept ID")
    if len(set(values)) != len(values):
        raise ValueError("changed paths are not unique")
    return values


Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class DraftRecord(BaseModel):
    """What a review does to one document."""

    model_config = ConfigDict(frozen=True, strict=True)

    path: Annotated[str, AfterValidator(_concept_id)]
    operation: ChangeOperation
    base_digest: str | None = None


class Manifest(BaseModel):
    """What a transaction is about, and how far it has come."""

    model_config = ConfigDict(frozen=True, strict=True)

    schema_version: Literal[1, 2]
    transaction_id: str
    phase: Phase
    prospective_path: str
    backup_path: str
    raw_path: str | None = None
    raw_sha256: Sha256 | None = None
    summary: str
    drafts: tuple[DraftRecord, ...]
    prospective_digest: Sha256 | None = None
    base_wiki_digest: Sha256 | None = None

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.schema_version == 1 and self.phase == "accepted":
            raise ValueError("schema version 1 has no phase 'accepted'")
        if (
            not self.transaction_id
            or PurePosixPath(self.transaction_id).name != self.transaction_id
        ):
            raise ValueError("transaction ID is not safe")
        entry = TRANSACTIONS_PATH / self.transaction_id
        if self.prospective_path != (entry / PROSPECTIVE_NAME).as_posix():
            raise ValueError("prospective path is not a safe workspace-relative path")
        if self.backup_path != (entry / BACKUP_NAME).as_posix():
            raise ValueError("backup path is not a safe workspace-relative path")
        if (self.raw_path is None) != (self.raw_sha256 is None):
            raise ValueError("raw identity is incomplete")
        return self

    def in_phase(self, phase: Phase) -> Self:
        return self.model_copy(update={"phase": phase})


class Identity(BaseModel):
    """What the two wiki trees and the review of a transaction are recognized by."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    base_wiki_digest: Sha256
    prospective_digest: Sha256
    review_digest: Sha256 | None = None


class ReviewRecord(BaseModel):
    """What the user reviews."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal[1, 2]
    current_roots: Annotated[tuple[str, ...], AfterValidator(_unique_concept_ids)] = ()
    transaction_id: Annotated[str, Field(pattern=REVIEW_ID.pattern)]
    kind: ReviewKind
    summary: Annotated[str, Field(min_length=1, max_length=MAX_CHANGESET_SUMMARY_CHARACTERS)]
    diff: str
    changed_paths: Annotated[
        tuple[str, ...],
        Field(min_length=1, max_length=MAX_CHANGESET_DRAFTS),
        AfterValidator(_unique_concept_ids),
    ]
    created_at: Annotated[datetime, PlainSerializer(datetime.isoformat)]

    @model_validator(mode="after")
    def check_schema(self) -> Self:
        if self.schema_version == 1:
            if "current_roots" in self.model_fields_set or self.kind not in (
                ReviewKind.INGESTION,
                ReviewKind.SYNTHESIS,
                ReviewKind.REFRESH,
            ):
                raise ValueError("invalid legacy review")
        elif "current_roots" not in self.model_fields_set or (
            self.current_roots and self.kind not in (ReviewKind.SYNTHESIS, ReviewKind.REFRESH)
        ):
            raise ValueError("invalid review prerequisites")
        return self


def authenticated_review_records(
    transaction_dir: Path,
    manifest: Manifest,
) -> tuple[Identity, ReviewRecord]:
    """Load the identity and review record that the manifest and each other vouch for."""
    try:
        identity = load_identity(transaction_dir)
    except IncompleteManifestError as exc:
        raise TransactionError("transaction review identity is unavailable") from exc
    if (
        manifest.base_wiki_digest != identity.base_wiki_digest
        or manifest.prospective_digest != identity.prospective_digest
    ):
        raise TransactionError("manifest identities do not match transaction review identity")
    return identity, load_matching_review(transaction_dir, manifest, identity)


def wiki_paths(transaction_dir: Path) -> tuple[Path, Path]:
    """Return where an entry stages the new wiki, and where it puts the old one."""
    prospective = transaction_dir / PROSPECTIVE_NAME
    backup = transaction_dir / BACKUP_NAME
    if path_is_symlink(prospective) or path_is_symlink(backup):
        raise TransactionError("transaction wiki paths must not be symlinks")
    return prospective, backup


def load_manifest(workspace: Workspace, transaction_dir: Path) -> Manifest:
    try:
        content = (transaction_dir / MANIFEST_NAME).read_bytes()
    except OSError as exc:
        raise IncompleteManifestError from exc
    manifest = parse_manifest(content)
    require_own_manifest(workspace, transaction_dir.name, manifest)
    wiki_paths(transaction_dir)
    return manifest


def parse_manifest(content: bytes) -> Manifest:
    """Read a manifest from the content of its file.

    The entry of an early version can be recovered without its manifest, which is for a file
    that is none. A manifest with a value that it must not have is something else: it says
    that the entry is not what it seems, and so it is an error of its own.
    """
    try:
        return Manifest.model_validate_json(content)
    except ValidationError as exc:
        if all(error["type"] in _WRONG_VALUE for error in exc.errors()):
            raise TransactionError(f"transaction manifest is invalid: {_reason(exc)}") from exc
        raise IncompleteManifestError from exc


def require_own_manifest(workspace: Workspace, entry_name: str, manifest: Manifest) -> None:
    """Refuse a manifest of another entry, and one that stores outside the raw directory."""
    if manifest.transaction_id != entry_name:
        raise TransactionError("transaction directory does not match manifest ID")
    if manifest.raw_path is not None:
        validated_raw_manifest_relative(workspace, Path(manifest.raw_path))


def write_manifest(transaction_dir: Path, manifest: Manifest) -> None:
    """Replace the manifest of an entry in one step."""
    temporary: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(prefix=".manifest-", dir=transaction_dir)
        temporary = Path(temporary_name)
        with os.fdopen(descriptor, "wb") as manifest_file:
            manifest_file.write(_content(manifest))
            manifest_file.flush()
            os.fsync(manifest_file.fileno())
        # The phase counts from the next line on. What it says was done has to be on the
        # drive by then, and not only on its way there.
        disk.sync_drive(transaction_dir)
        os.replace(temporary, transaction_dir / MANIFEST_NAME)
        temporary = None
        disk.sync_directory(transaction_dir)
    except OSError as exc:
        raise TransactionError("could not persist transaction manifest") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_identity(transaction_dir: Path) -> Identity:
    try:
        content = (transaction_dir / IDENTITY_NAME).read_bytes()
    except OSError as exc:
        raise IncompleteManifestError from exc
    return parse_identity(content)


def parse_identity(content: bytes) -> Identity:
    try:
        return Identity.model_validate_json(content)
    except ValidationError as exc:
        raise IncompleteManifestError from exc


def write_identity(transaction_dir: Path, identity: Identity) -> None:
    _write_once(transaction_dir / IDENTITY_NAME, _content(identity))


def load_matching_review(
    transaction_dir: Path,
    manifest: Manifest,
    identity: Identity,
) -> ReviewRecord:
    """Load the review record that the identity of an entry names and its manifest matches."""
    if identity.review_digest is None:
        raise TransactionError("transaction identity is missing its review digest")
    review = load_review(transaction_dir, identity.review_digest)
    if review.transaction_id != manifest.transaction_id:
        raise TransactionError("transaction review ID does not match its manifest")
    if review.summary != manifest.summary:
        raise TransactionError("transaction review summary does not match its manifest")
    if review.changed_paths != tuple(draft.path for draft in manifest.drafts):
        raise TransactionError("transaction review paths do not match its manifest")
    return review


def load_review(transaction_dir: Path, expected_digest: str) -> ReviewRecord:
    try:
        content = (transaction_dir / REVIEW_NAME).read_bytes()
    except OSError as exc:
        raise TransactionError("transaction review is unavailable") from exc
    if hashlib.sha256(content).hexdigest() != expected_digest:
        raise TransactionError("transaction review identity digest does not match")
    try:
        return ReviewRecord.model_validate_json(content)
    except ValidationError as exc:
        raise TransactionError(f"transaction review is invalid: {_reason(exc)}") from exc


def write_review(transaction_dir: Path, record: ReviewRecord) -> str:
    """Write the review record, and return the digest that the identity names it by."""
    content = _content(record)
    _write_once(transaction_dir / REVIEW_NAME, content)
    return hashlib.sha256(content).hexdigest()


def _write_once(path: Path, content: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as record_file:
            record_file.write(content)
            record_file.flush()
            os.fsync(record_file.fileno())
        disk.sync_directory(path.parent)
    except OSError as exc:
        raise TransactionError(f"could not persist transaction record: {path.name}") from exc


def _content(record: BaseModel) -> bytes:
    values = record.model_dump(mode="json")
    return (json.dumps(values, indent=2, sort_keys=True) + "\n").encode()


def _reason(error: ValidationError) -> str:
    """Name the first thing that is wrong with a record, without repeating its value."""
    first = error.errors(include_input=False, include_url=False)[0]
    field = ".".join(str(part) for part in first["loc"])
    message = first["msg"].removeprefix("Value error, ")
    return f"{field}: {message}" if field else message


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
