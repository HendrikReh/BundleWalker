# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import asyncio
import errno
import fcntl
import os
import stat
import sys
import threading
import time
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
from bundlewalker.errors import TransactionError, WorkspaceBusyError
from bundlewalker.workspace import initialize_workspace
from tests.locks import workspace_held_elsewhere


async def test_blocking_work_for_a_workspace_leaves_the_event_loop(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    worker = await off_event_loop(workspace, threading.get_ident)

    assert worker != threading.get_ident()


async def test_completed_work_releases_its_turn_before_the_next_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(coordination_module, "LOCK_WAIT_SECONDS", 0.0)

    def already_done(_pool: object, run: Callable[..., str], *args: object) -> asyncio.Future[str]:
        future = loop.create_future()
        future.set_result(run(*args))
        return future

    monkeypatch.setattr(loop, "run_in_executor", already_done)
    assert await off_event_loop(workspace, lambda: "first") == "first"
    # No intervening event-loop tick to run a deferred release callback.
    assert await off_event_loop(workspace, lambda: "next") == "next"


async def test_work_queued_behind_a_busy_workspace_gives_up_together(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    monkeypatch.setattr(coordination_module, "LOCK_WAIT_SECONDS", 0.4)

    def enter() -> None:
        with workspace_lock(workspace):
            pytest.fail("a busy workspace must not be entered")

    started = time.monotonic()
    with workspace_held_elsewhere(workspace.root):
        outcomes = await asyncio.gather(
            *(off_event_loop(workspace, enter) for _ in range(3)),
            return_exceptions=True,
        )
    waited = time.monotonic() - started

    assert [type(outcome) for outcome in outcomes] == [WorkspaceBusyError] * 3
    # Each request waits once. Waiting one after another would take three times as long,
    # and the last of many requests would outlast any client's own timeout.
    assert 0.4 <= waited < 0.8


async def test_a_request_gives_up_on_work_of_this_process_that_does_not_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    monkeypatch.setattr(coordination_module, "LOCK_WAIT_SECONDS", 0.05)
    working = threading.Event()
    may_end = threading.Event()

    def long_work() -> str:
        working.set()
        assert may_end.wait(timeout=5)
        return "done"

    first = asyncio.create_task(off_event_loop(workspace, long_work))
    try:
        assert await asyncio.to_thread(working.wait, 5)
        with pytest.raises(WorkspaceBusyError, match="this process"):
            await off_event_loop(workspace, lambda: pytest.fail("must wait for its turn"))
    finally:
        may_end.set()

    assert await first == "done"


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

    assert inside < longer
    assert sys.getswitchinterval() == longer


@pytest.mark.usefixtures("restored_switch_interval")
def test_a_switch_interval_that_is_already_shorter_is_left_alone() -> None:
    sys.setswitchinterval(0.00002)
    shorter = sys.getswitchinterval()

    with prompt_thread_switches():
        inside = sys.getswitchinterval()

    assert inside == shorter
    assert sys.getswitchinterval() == shorter


def _longest_short_wait() -> float:
    """Return how many seconds a wait as long as the switch interval of a server really takes."""
    held = threading.Lock()
    held.acquire()
    longest = 0.0
    for _ in range(20):
        began = time.perf_counter()
        held.acquire(timeout=0.000_05)
        longest = max(longest, time.perf_counter() - began)
    return longest


async def _pages_for_each_answer(seconds_per_page: float) -> float:
    """Let a worker read pages, and return how many it reads until this thread gets a turn."""
    finished = threading.Event()
    here = Path()
    pages = 0

    def read_pages() -> None:
        nonlocal pages
        while not finished.is_set():
            page_ends = time.perf_counter() + seconds_per_page
            while time.perf_counter() < page_ends:
                pass
            # Like every short system call, this lets go of the interpreter and takes it back
            # at once. A thread that waits for the interpreter starts to wait anew.
            here.stat()
            pages += 1

    answers = 0
    reading = asyncio.create_task(asyncio.to_thread(read_pages))
    try:
        ends = time.perf_counter() + 0.5
        while time.perf_counter() < ends:
            await asyncio.to_thread(threading.get_ident)
            answers += 1
    finally:
        finished.set()
        await reading
    return pages / answers


@pytest.mark.usefixtures("restored_switch_interval")
@pytest.mark.parametrize("milliseconds_per_page", [0.3, 0.8])
async def test_a_server_answers_while_a_worker_reads_page_after_page(
    milliseconds_per_page: float,
) -> None:
    sys.setswitchinterval(0.005)
    measured: list[float] = []

    with prompt_thread_switches():
        # A system that holds a process back also makes its short waits longer: macOS has been
        # seen to take 1.7 ms for one of 0.05 ms. An interval longer than a page helps nobody,
        # so a page takes longer there too. The system can change its mind during a measurement.
        while len(measured) < 3 and (not measured or measured[-1] > 4):
            seconds_per_page = max(milliseconds_per_page / 1_000, 2 * _longest_short_wait())
            measured.append(await _pages_for_each_answer(seconds_per_page))

    # Measured with pages of 0.3 ms or adapted ones: 1 to 2.2 with the interval of a server,
    # on a fast machine and on one that holds the process back; 6 to 550 with Python's own.
    assert measured[-1] <= 4, measured


def test_workspace_lock_creates_one_regular_private_lock(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    with workspace_lock(workspace):
        lock = workspace.root / ".bundlewalker" / "transaction.lock"
        metadata = lock.stat(follow_symlinks=False)
        assert stat.S_ISREG(metadata.st_mode)
        assert metadata.st_mode & 0o077 == 0

    assert lock.is_file()


@pytest.mark.usefixtures("impatient_for_the_workspace")
def test_workspace_lock_gives_up_on_a_workspace_that_stays_busy(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    started = time.monotonic()

    with workspace_held_elsewhere(workspace.root):
        with (
            pytest.raises(WorkspaceBusyError, match="another process still had") as raised,
            workspace_lock(workspace),
        ):
            pytest.fail("a busy workspace must not be entered")
        waited = time.monotonic() - started

    # Being busy is a kind of transaction failure, so code that handles those handles it.
    assert isinstance(raised.value, TransactionError)
    assert 0.05 <= waited < 5
    with workspace_lock(workspace):
        pass


def test_workspace_lock_waits_for_a_holder_that_lets_go(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    released_at: list[float] = []
    holding = threading.Event()

    def hold_briefly() -> None:
        with workspace_held_elsewhere(workspace.root):
            holding.set()
            time.sleep(0.1)
            released_at.append(time.monotonic())

    holder = threading.Thread(target=hold_briefly)
    holder.start()
    try:
        assert holding.wait(timeout=5)
        with workspace_lock(workspace):
            entered_at = time.monotonic()
    finally:
        holder.join()

    assert entered_at >= released_at[0]


@pytest.mark.usefixtures("impatient_for_the_workspace")
def test_workspace_lock_closes_descriptor_when_the_workspace_stays_busy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    with workspace_held_elsewhere(workspace.root):
        opened, closed, original_fstat = _track_lock_descriptor(monkeypatch)
        with pytest.raises(WorkspaceBusyError), workspace_lock(workspace):
            pytest.fail("a busy workspace must not be entered")

    _assert_lock_descriptor_closed_once(opened, closed, original_fstat)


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
            if operation == fcntl.LOCK_EX | fcntl.LOCK_NB:
                raise OSError(errno.EIO, "injected lock acquisition failure")
        original_flock(descriptor, operation)

    monkeypatch.setattr(coordination_module.fcntl, "flock", fail_lock_acquisition)

    with (
        pytest.raises(TransactionError, match="could not acquire"),
        workspace_lock(workspace),
    ):
        pytest.fail("lock acquisition failure must prevent entry")

    assert operations == [fcntl.LOCK_EX | fcntl.LOCK_NB]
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


@pytest.mark.parametrize("blocked", [True, False])
async def test_cancel_during_lock_attempt_releases_without_entering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: bool
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    started = threading.Event()
    resume = threading.Event()
    entered = threading.Event()
    real = fcntl.flock
    attempts: list[int] = []
    unlocked: list[int] = []

    def contend(fd: int, operation: int) -> None:
        if operation == fcntl.LOCK_UN:
            unlocked.append(fd)
        else:
            attempts.append(fd)
            if len(attempts) == 1:
                started.set()
                assert resume.wait(10)
                if blocked:
                    raise BlockingIOError
        real(fd, operation)

    def work() -> None:
        with workspace_lock(workspace):
            entered.set()

    monkeypatch.setattr(fcntl, "flock", contend)
    task = asyncio.create_task(off_event_loop(workspace, work))
    try:
        assert await asyncio.to_thread(started.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        resume.set()

    # The next worker can take the same local turn without another lock attempt.
    assert await asyncio.wait_for(off_event_loop(workspace, lambda: True), 2)
    assert not entered.is_set()
    assert len(attempts) == 1
    assert unlocked == ([] if blocked else attempts)
    with workspace_lock(workspace):
        pass


def test_cancelled_worker_releases_turn_when_callers_loop_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    started = threading.Event()
    resume = threading.Event()
    real = fcntl.flock

    def contend(fd: int, operation: int) -> None:
        if operation != fcntl.LOCK_UN:
            started.set()
            assert resume.wait(10)
            raise BlockingIOError
        real(fd, operation)

    monkeypatch.setattr(fcntl, "flock", contend)
    monkeypatch.setattr(coordination_module, "LOCK_WAIT_SECONDS", 1.0)

    def work() -> None:
        with workspace_lock(workspace):
            pytest.fail("entered canceled work")

    async def cancel() -> None:
        task = asyncio.create_task(off_event_loop(workspace, work))
        assert await asyncio.to_thread(started.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(cancel())
        resume.set()
        # Do not pump the first loop again before making a second request.
        assert asyncio.run(off_event_loop(workspace, lambda: True))
    finally:
        resume.set()
        loop.run_until_complete(loop.shutdown_default_executor())
        loop.close()
