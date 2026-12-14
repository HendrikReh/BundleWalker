# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import errno
import fcntl
import os
import stat
import sys
import threading
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest

import bundlewalker.coordination as coordination_module
from bundlewalker.coordination import (
    LOCK_NAME,
    blocking_work_on_this_thread,
    off_event_loop,
    prompt_thread_switches,
    workspace_lock,
)
from bundlewalker.errors import TransactionError
from bundlewalker.workspace import initialize_workspace


async def test_blocking_work_for_a_workspace_leaves_the_event_loop(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    worker = await off_event_loop(workspace, threading.get_ident)

    assert worker != threading.get_ident()


async def test_blocking_work_reports_its_failure_to_the_caller(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    def fail() -> None:
        raise TransactionError("injected failure")

    with pytest.raises(TransactionError, match="injected failure"):
        await off_event_loop(workspace, fail)

    # A failed piece of work must not keep the next one waiting.
    assert await off_event_loop(workspace, lambda: "next") == "next"


async def test_a_program_that_does_one_thing_keeps_its_work_on_its_own_thread(
    tmp_path: Path,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    with blocking_work_on_this_thread():
        inside = await off_event_loop(workspace, threading.get_ident)
    after = await off_event_loop(workspace, threading.get_ident)

    assert inside == threading.get_ident()
    assert after != threading.get_ident()


@pytest.fixture
def restored_switch_interval() -> Generator[None]:
    before = sys.getswitchinterval()
    try:
        yield
    finally:
        sys.setswitchinterval(before)


@pytest.mark.usefixtures("restored_switch_interval")
def test_a_server_has_python_switch_threads_sooner_and_puts_the_setting_back() -> None:
    sys.setswitchinterval(0.0037)
    longer = sys.getswitchinterval()

    with prompt_thread_switches():
        inside = sys.getswitchinterval()

    assert inside == pytest.approx(0.001)
    assert sys.getswitchinterval() == longer


@pytest.mark.usefixtures("restored_switch_interval")
def test_a_switch_interval_that_is_already_shorter_is_left_alone() -> None:
    sys.setswitchinterval(0.0002)
    shorter = sys.getswitchinterval()

    with prompt_thread_switches():
        inside = sys.getswitchinterval()

    assert inside == shorter
    assert sys.getswitchinterval() == shorter


def test_workspace_lock_creates_one_regular_private_lock(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    with workspace_lock(workspace):
        lock = workspace.root / ".bundlewalker" / "transaction.lock"
        metadata = lock.stat(follow_symlinks=False)
        assert stat.S_ISREG(metadata.st_mode)
        assert metadata.st_mode & 0o077 == 0

    assert lock.is_file()


def test_workspace_lock_closes_descriptor_when_fstat_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    opened, closed, original_fstat = _track_lock_descriptor(monkeypatch)

    def fail_lock_fstat(descriptor: int) -> os.stat_result:
        if descriptor in opened:
            raise OSError(errno.EIO, "injected lock fstat failure")
        return original_fstat(descriptor)

    monkeypatch.setattr(coordination_module.os, "fstat", fail_lock_fstat)

    with (
        pytest.raises(TransactionError, match="could not acquire"),
        workspace_lock(workspace),
    ):
        pytest.fail("lock metadata failure must prevent entry")

    _assert_lock_descriptor_closed_once(opened, closed, original_fstat)


def test_workspace_lock_closes_descriptor_when_flock_fails_without_unlocking(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    opened, closed, original_fstat = _track_lock_descriptor(monkeypatch)
    original_flock = fcntl.flock
    operations: list[int] = []

    def fail_lock_acquisition(descriptor: int, operation: int) -> None:
        if descriptor in opened:
            operations.append(operation)
            if operation == fcntl.LOCK_EX:
                raise OSError(errno.EIO, "injected lock acquisition failure")
        original_flock(descriptor, operation)

    monkeypatch.setattr(coordination_module.fcntl, "flock", fail_lock_acquisition)

    with (
        pytest.raises(TransactionError, match="could not acquire"),
        workspace_lock(workspace),
    ):
        pytest.fail("lock acquisition failure must prevent entry")

    assert operations == [fcntl.LOCK_EX]
    _assert_lock_descriptor_closed_once(opened, closed, original_fstat)


def test_workspace_lock_closes_descriptor_for_non_regular_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    opened, closed, original_fstat = _track_lock_descriptor(monkeypatch)

    def report_fifo_metadata(descriptor: int) -> os.stat_result:
        metadata = original_fstat(descriptor)
        if descriptor not in opened:
            return metadata
        return os.stat_result((stat.S_IFIFO | 0o600, *metadata[1:]))

    monkeypatch.setattr(coordination_module.os, "fstat", report_fifo_metadata)

    with (
        pytest.raises(TransactionError, match="not a regular file"),
        workspace_lock(workspace),
    ):
        pytest.fail("non-regular lock metadata must prevent entry")

    _assert_lock_descriptor_closed_once(opened, closed, original_fstat)


def _track_lock_descriptor(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[int], list[int], Callable[[int], os.stat_result]]:
    original_open = os.open
    original_close = os.close
    original_fstat = os.fstat
    opened: list[int] = []
    closed: list[int] = []

    def track_open(
        path: Any,
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        descriptor = original_open(path, flags, mode, dir_fd=dir_fd)
        if path == LOCK_NAME:
            opened.append(descriptor)
        return descriptor

    def track_close(descriptor: int) -> None:
        if descriptor in opened:
            closed.append(descriptor)
        original_close(descriptor)

    monkeypatch.setattr(coordination_module.os, "open", track_open)
    monkeypatch.setattr(coordination_module.os, "close", track_close)
    return opened, closed, original_fstat


def _assert_lock_descriptor_closed_once(
    opened: list[int],
    closed: list[int],
    original_fstat: Callable[[int], os.stat_result],
) -> None:
    assert len(opened) == 1
    assert closed == opened
    with pytest.raises(OSError) as raised:
        original_fstat(opened[0])
    assert raised.value.errno == errno.EBADF
