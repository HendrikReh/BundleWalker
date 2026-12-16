# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""A damaged archive is refused, or the damage makes no difference to what is in it.

What an archive announces about itself is read before anything in it has been checked. So any
value can be there, and none may end the verification in an error that it does not expect.
"""

from __future__ import annotations

import os
import struct
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bundlewalker.backups import create_workspace_backup, verify_backup_archive
from bundlewalker.errors import BackupVerificationError
from bundlewalker.workspace import initialize_workspace

NOW = datetime(2026, 7, 18, 12, 0, tzinfo=UTC)
_END = struct.Struct("<4sHHHHIIH")
_ZIP64_END = struct.Struct("<4sQHHIIQQQQ")
_ZIP64_LOCATOR = struct.Struct("<4sIQI")


@pytest.fixture
def archive(tmp_path: Path) -> Path:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    path = tmp_path / "backup.zip"
    create_workspace_backup(workspace, path, clock=lambda: NOW)
    return path


def _directory_offset(content: bytes) -> int:
    return _END.unpack(content[-_END.size :])[6]


def _with_zip64_directory(content: bytes) -> bytes:
    """Return the same archive with the records that one beyond the old limits has."""
    members = content[: -_END.size]
    _, _, _, _, count, size, offset, _ = _END.unpack(content[-_END.size :])
    return b"".join(
        (
            members,
            _ZIP64_END.pack(b"PK\x06\x06", 44, 45, 45, 0, 0, count, count, size, offset),
            _ZIP64_LOCATOR.pack(b"PK\x06\x07", 0, len(members), 1),
            _END.pack(b"PK\x05\x06", 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0),
        )
    )


@pytest.mark.parametrize("zip64", [False, True], ids=["zip", "zip64"])
def test_a_damaged_directory_is_refused_or_makes_no_difference(archive: Path, zip64: bool) -> None:
    content = archive.read_bytes()
    directory = _directory_offset(content)
    if zip64:
        content = _with_zip64_directory(content)
        archive.write_bytes(content)
    intact = verify_backup_archive(archive).manifest
    refused: set[int] = set()

    with archive.open("r+b", buffering=0) as file:
        for position in range(directory, len(content)):
            byte = content[position]
            for damaged in {byte ^ 0x01, byte ^ 0x80, 0xFF} - {byte}:
                os.pwrite(file.fileno(), bytes([damaged]), position)
                try:
                    assert verify_backup_archive(archive).manifest == intact, position
                except BackupVerificationError:
                    refused.add(position)
            os.pwrite(file.fileno(), bytes([byte]), position)

    assert archive.read_bytes() == content
    assert len(refused) > (len(content) - directory) / 2


def test_no_part_of_an_archive_is_taken_for_the_whole(archive: Path) -> None:
    for length in reversed(range(archive.stat().st_size)):
        os.truncate(archive, length)
        with pytest.raises(BackupVerificationError):
            verify_backup_archive(archive)
