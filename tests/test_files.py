# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import errno
import fcntl
import os
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from bundlewalker.files import flush_directory, flush_drive

FLUSHES: list[Callable[[Path], None]] = [flush_directory, flush_drive]


def _fail_for_directories(monkeypatch: pytest.MonkeyPatch, code: int) -> list[int]:
    real_fsync = os.fsync
    refused: list[int] = []

    def fsync(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            refused.append(descriptor)
            raise OSError(code, os.strerror(code))
        real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", fsync)
    return refused


@pytest.mark.parametrize("flush", FLUSHES)
@pytest.mark.parametrize("code", [errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP])
def test_a_volume_that_cannot_flush_a_directory_is_left_alone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flush: Callable[[Path], None],
    code: int,
) -> None:
    refused = _fail_for_directories(monkeypatch, code)

    flush(tmp_path)

    assert refused


@pytest.mark.parametrize("flush", FLUSHES)
def test_a_drive_that_fails_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flush: Callable[[Path], None],
) -> None:
    _fail_for_directories(monkeypatch, errno.EIO)

    with pytest.raises(OSError, match=os.strerror(errno.EIO)):
        flush(tmp_path)


@pytest.mark.parametrize("flush", FLUSHES)
@pytest.mark.parametrize("fails", [False, True])
def test_no_descriptor_is_left_open(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flush: Callable[[Path], None],
    fails: bool,
) -> None:
    opened: list[int] = []
    real_open = os.open

    def recording_open(path: Path, flags: int) -> int:
        opened.append(real_open(path, flags))
        return opened[-1]

    monkeypatch.setattr(os, "open", recording_open)
    if fails:
        _fail_for_directories(monkeypatch, errno.EIO)
        with pytest.raises(OSError, match=os.strerror(errno.EIO)):
            flush(tmp_path)
    else:
        flush(tmp_path)

    (descriptor,) = opened
    with pytest.raises(OSError, match=os.strerror(errno.EBADF)):
        os.fstat(descriptor)


def test_a_descriptor_of_the_caller_stays_open(tmp_path: Path) -> None:
    descriptor = os.open(tmp_path, os.O_RDONLY)
    try:
        flush_directory(descriptor)
        assert stat.S_ISDIR(os.fstat(descriptor).st_mode)
    finally:
        os.close(descriptor)


@pytest.mark.skipif(not hasattr(fcntl, "F_FULLFSYNC"), reason="only macOS has this request")
@pytest.mark.parametrize("refusal", [None, errno.ENOTSUP, errno.ENOTTY])
def test_the_drive_is_asked_to_write_its_cache_down(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refusal: int | None,
) -> None:
    requests: list[int] = []

    def recording_fcntl(_descriptor: int, request: int) -> int:
        requests.append(request)
        if refusal is not None:
            raise OSError(refusal, os.strerror(refusal))
        return 0

    monkeypatch.setattr(fcntl, "fcntl", recording_fcntl)

    flush_drive(tmp_path)

    assert requests == [getattr(fcntl, "F_FULLFSYNC", None)]
