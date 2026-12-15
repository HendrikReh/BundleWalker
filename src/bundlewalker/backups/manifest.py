# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""What a backup says about itself: the manifest of an archive, and the paths in it."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from bundlewalker.compatibility import CURRENT_WORKSPACE_FORMAT

ARCHIVE_FORMAT = "bundlewalker-workspace-backup"
ARCHIVE_SCHEMA_VERSION = 1
MANIFEST_NAME = "bundlewalker-backup.json"
PAYLOAD_PREFIX = "workspace/"
MAX_MANIFEST_BYTES = 32 * 1024 * 1024
MAX_BACKUP_ENTRIES = 100_000
MAX_BACKUP_PATH_CHARACTERS = 4_096
MAX_BACKUP_PATH_COMPONENTS = 128
_SHA256_PATTERN = r"^[0-9a-f]{64}$"


class BackupFileRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    path: str = Field(min_length=1, max_length=MAX_BACKUP_PATH_CHARACTERS)
    size: int = Field(ge=0)
    sha256: str = Field(pattern=_SHA256_PATTERN)

    @model_validator(mode="after")
    def validate_path(self) -> Self:
        if canonical_relative_path(self.path) != self.path:
            raise ValueError("backup file path is not canonical")
        return self


class BackupManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    archive_format: Literal["bundlewalker-workspace-backup"]
    schema_version: Literal[1]
    created_at: datetime
    bundlewalker_version: str = Field(min_length=1, max_length=128)
    workspace_format_version: int
    directories: tuple[str, ...] = Field(max_length=MAX_BACKUP_ENTRIES)
    files: tuple[BackupFileRecord, ...] = Field(max_length=MAX_BACKUP_ENTRIES)

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        if self.created_at.utcoffset() != timedelta(0):
            raise ValueError("backup timestamp must be UTC")
        if self.workspace_format_version != CURRENT_WORKSPACE_FORMAT:
            raise ValueError("unsupported backup workspace format")
        if len(self.directories) + len(self.files) > MAX_BACKUP_ENTRIES:
            raise ValueError("backup contains too many entries")
        canonical_directories = tuple(canonical_relative_path(path) for path in self.directories)
        if canonical_directories != self.directories:
            raise ValueError("backup directory paths must be canonical and sorted")
        if tuple(sorted(self.directories)) != self.directories:
            raise ValueError("backup directory paths must be canonical and sorted")
        file_paths = tuple(record.path for record in self.files)
        if tuple(sorted(file_paths)) != file_paths:
            raise ValueError("backup file paths must be canonical and sorted")
        if len(set(self.directories)) != len(self.directories):
            raise ValueError("backup contains duplicate directory paths")
        if len(set(file_paths)) != len(file_paths):
            raise ValueError("backup contains duplicate file paths")
        if set(self.directories) & set(file_paths):
            raise ValueError("backup path is both a file and a directory")
        directories = {"", *self.directories}
        for path in (*self.directories, *file_paths):
            if path.rpartition("/")[0] not in directories:
                raise ValueError("backup entry is not in a directory of the backup")
        return self


@dataclass(frozen=True, slots=True)
class VerifiedBackup:
    archive_path: Path
    archive_sha256: str
    manifest: BackupManifest

    @property
    def file_count(self) -> int:
        return len(self.manifest.files)

    @property
    def byte_count(self) -> int:
        return sum(record.size for record in self.manifest.files)


def canonical_relative_path(value: str) -> str:
    if (
        not value
        or len(value) > MAX_BACKUP_PATH_CHARACTERS
        or "\\" in value
        or "\x00" in value
        or value.endswith("/")
    ):
        raise ValueError("backup path is unsafe")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or path == PurePosixPath(".")
        or len(path.parts) > MAX_BACKUP_PATH_COMPONENTS
        or any(part in {"", ".", ".."} for part in path.parts)
        or any(
            len(part) >= 2 and part[0].isascii() and part[0].isalpha() and part[1] == ":"
            for part in path.parts
        )
        or path.as_posix() != value
    ):
        raise ValueError("backup path is unsafe")
    return value


def portable_path_component(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()
