# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""The directory of a ZIP file, looked at before the ZIP library builds anything from it.

The library makes an object of every entry, and a small file can announce millions.
"""

from __future__ import annotations

import struct
from typing import IO

from bundlewalker.backups.manifest import MAX_BACKUP_ENTRIES, MAX_MANIFEST_BYTES
from bundlewalker.errors import BackupVerificationError

_EOCD_SIGNATURE = b"PK\x05\x06"
_ZIP64_EOCD_SIGNATURE = b"PK\x06\x06"
_ZIP64_LOCATOR_SIGNATURE = b"PK\x06\x07"
_CENTRAL_DIRECTORY_SIGNATURE = b"PK\x01\x02"
_EOCD_SIZE = 22
_ZIP64_EOCD_SIZE = 56
_ZIP64_LOCATOR_SIZE = 20
_CENTRAL_DIRECTORY_HEADER_SIZE = 46
_MAX_ZIP_COMMENT_BYTES = 65_535
_MAX_CENTRAL_DIRECTORY_BYTES = MAX_MANIFEST_BYTES + MAX_BACKUP_ENTRIES * 128


def preflight_archive(source: IO[bytes]) -> None:
    source.seek(0, 2)
    archive_size = source.tell()
    if archive_size < _EOCD_SIZE:
        raise BackupVerificationError("backup archive is not a valid ZIP")
    tail_size = min(archive_size, _EOCD_SIZE + _MAX_ZIP_COMMENT_BYTES)
    source.seek(archive_size - tail_size)
    tail = _read_exact(source, tail_size)
    eocd_position = _find_eocd(tail)
    eocd_offset = archive_size - tail_size + eocd_position
    (
        _,
        disk_number,
        directory_disk,
        disk_entries,
        total_entries,
        directory_size,
        directory_offset,
        _,
    ) = struct.unpack_from("<4sHHHHIIH", tail, eocd_position)
    directory_end = eocd_offset
    if (
        directory_size == 0xFFFFFFFF
        or directory_offset == 0xFFFFFFFF
        or _has_zip64_locator(source, eocd_offset)
    ):
        (
            disk_entries,
            total_entries,
            directory_size,
            directory_offset,
            directory_end,
        ) = _read_zip64_directory_metadata(source, eocd_offset)
    elif disk_number != 0 or directory_disk != 0 or disk_entries != total_entries:
        raise BackupVerificationError("multi-disk backup archives are unsupported")
    _preflight_central_directory(
        source,
        directory_offset=directory_offset,
        directory_size=directory_size,
        directory_end=directory_end,
        declared_entries=total_entries,
    )


def _find_eocd(tail: bytes) -> int:
    search_end = len(tail)
    while True:
        position = tail.rfind(_EOCD_SIGNATURE, 0, search_end)
        if position < 0:
            raise BackupVerificationError("backup archive is not a valid ZIP")
        if position + _EOCD_SIZE <= len(tail):
            comment_size = struct.unpack_from("<H", tail, position + 20)[0]
            if position + _EOCD_SIZE + comment_size == len(tail):
                return position
        search_end = position


def _has_zip64_locator(source: IO[bytes], eocd_offset: int) -> bool:
    locator_offset = eocd_offset - _ZIP64_LOCATOR_SIZE
    if locator_offset < 0:
        return False
    source.seek(locator_offset)
    return source.read(len(_ZIP64_LOCATOR_SIGNATURE)) == _ZIP64_LOCATOR_SIGNATURE


def _read_zip64_directory_metadata(
    source: IO[bytes],
    eocd_offset: int,
) -> tuple[int, int, int, int, int]:
    locator_offset = eocd_offset - _ZIP64_LOCATOR_SIZE
    if locator_offset < 0:
        raise BackupVerificationError("backup ZIP64 metadata is invalid")
    source.seek(locator_offset)
    locator = _read_exact(source, _ZIP64_LOCATOR_SIZE)
    signature, directory_disk, zip64_offset, disk_count = struct.unpack(
        "<4sIQI",
        locator,
    )
    if (
        signature != _ZIP64_LOCATOR_SIGNATURE
        or directory_disk != 0
        or disk_count != 1
        # Compared before it is used: the field has room for an offset that no file can have.
        or zip64_offset + _ZIP64_EOCD_SIZE != locator_offset
    ):
        raise BackupVerificationError("backup ZIP64 metadata is invalid")
    source.seek(zip64_offset)
    record = _read_exact(source, _ZIP64_EOCD_SIZE)
    (
        signature,
        record_size,
        _,
        _,
        disk_number,
        central_directory_disk,
        disk_entries,
        total_entries,
        directory_size,
        directory_offset,
    ) = struct.unpack("<4sQHHIIQQQQ", record)
    if (
        signature != _ZIP64_EOCD_SIGNATURE
        or record_size != 44
        or disk_number != 0
        or central_directory_disk != 0
        or disk_entries != total_entries
    ):
        raise BackupVerificationError("backup ZIP64 metadata is invalid")
    return disk_entries, total_entries, directory_size, directory_offset, zip64_offset


def _preflight_central_directory(
    source: IO[bytes],
    *,
    directory_offset: int,
    directory_size: int,
    directory_end: int,
    declared_entries: int,
) -> None:
    if declared_entries - 1 > MAX_BACKUP_ENTRIES:
        raise BackupVerificationError("backup contains too many entries")
    if directory_size > _MAX_CENTRAL_DIRECTORY_BYTES:
        raise BackupVerificationError("backup central directory is too large")
    if directory_offset + directory_size != directory_end:
        raise BackupVerificationError("backup central directory is invalid")
    source.seek(directory_offset)
    remaining = directory_size
    actual_entries = 0
    while remaining:
        if remaining < _CENTRAL_DIRECTORY_HEADER_SIZE:
            raise BackupVerificationError("backup central directory is invalid")
        header = _read_exact(source, _CENTRAL_DIRECTORY_HEADER_SIZE)
        if header[:4] != _CENTRAL_DIRECTORY_SIGNATURE:
            raise BackupVerificationError("backup central directory is invalid")
        name_size, extra_size, comment_size = struct.unpack_from("<HHH", header, 28)
        disk_number = struct.unpack_from("<H", header, 34)[0]
        variable_size = name_size + extra_size + comment_size
        record_size = _CENTRAL_DIRECTORY_HEADER_SIZE + variable_size
        if disk_number != 0 or record_size > remaining:
            raise BackupVerificationError("backup central directory is invalid")
        source.seek(variable_size, 1)
        remaining -= record_size
        actual_entries += 1
        if actual_entries - 1 > MAX_BACKUP_ENTRIES:
            raise BackupVerificationError("backup contains too many entries")
    if actual_entries != declared_entries:
        raise BackupVerificationError("backup central directory entry count is invalid")


def _read_exact(source: IO[bytes], size: int) -> bytes:
    content = source.read(size)
    if len(content) != size:
        raise BackupVerificationError("backup archive is truncated")
    return content
