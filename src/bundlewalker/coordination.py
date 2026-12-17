# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import asyncio
import fcntl
import os
import stat
import sys
import threading
import time
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from weakref import WeakValueDictionary

from bundlewalker.errors import TransactionError, WorkspaceBusyError
from bundlewalker.files import flush_directory, open_directory_below
from bundlewalker.workspace import PRIVATE_DIRECTORY, Workspace

LOCK_NAME = "transaction.lock"
LOCK_WAIT_SECONDS = 30.0
"""How long one piece of work waits for a workspace that is in use, before it gives up."""

_FIRST_LOCK_PAUSE = 0.005
_LONGEST_LOCK_PAUSE = 0.05


@dataclass(slots=True)
class _Patience:
    """The seconds one piece of work will still wait for its workspace.

    A piece of work in a server may wait for an earlier piece of that server, and then for
    another process each time it enters the workspace. Every wait takes from one allowance.
    Requests that queue up behind a workspace that stays busy therefore all give up after
    one allowance, and not one allowance after another.
    """

    seconds: float

    def spend(self, seconds: float) -> None:
        self.seconds = max(self.seconds - seconds, 0.0)


_TURNS: WeakValueDictionary[str, threading.Lock] = WeakValueDictionary()
_TURNS_GUARD = threading.Lock()
_ON_THIS_THREAD: ContextVar[bool] = ContextVar("bundlewalker_blocking_work_on_this_thread")
_PATIENCE: ContextVar[_Patience] = ContextVar("bundlewalker_patience_for_the_workspace")
_SERVER_SWITCH_INTERVAL = 0.00005


async def off_event_loop[ResultT](workspace: Workspace, work: Callable[[], ResultT]) -> ResultT:
    """Do blocking work for a workspace on a worker thread and wait for its result.

    Reading or writing a workspace takes as long as its wiki is large. A server answers every
    request on one event loop, so that work must not run there: nothing else would be answered
    until it is done.

    The pieces of work for one workspace still run one after another, exactly as they did
    when each of them ran on the event loop itself. Nothing in this process therefore sees a
    wiki that another piece of work in this process is halfway through changing. Other
    processes are kept apart by ``workspace_lock``.

    A piece waits ``LOCK_WAIT_SECONDS`` at most, for its turn and for other processes taken
    together, and then gives up with ``WorkspaceBusyError``.

    If the caller is cancelled, the piece that is running finishes; its result is dropped.
    """
    if _ON_THIS_THREAD.get(False):
        return work()

    def in_turn() -> ResultT:
        with _a_turn(workspace):
            return work()

    return await asyncio.to_thread(in_turn)


@contextmanager
def blocking_work_on_this_thread() -> Generator[None]:
    """Keep blocking work on the thread that awaits it, for a program that does one thing.

    A command runs one use case on an event loop of its own and exits. Nothing else waits on
    that loop, so there is nothing to keep it free for, and only the main thread is told
    about Ctrl-C: work that stays there can be interrupted, work on a worker thread cannot.
    """
    token = _ON_THIS_THREAD.set(True)
    try:
        yield
    finally:
        _ON_THIS_THREAD.reset(token)


@contextmanager
def prompt_thread_switches() -> Generator[None]:
    """Have Python pass the interpreter on after 0.05 ms instead of 5, while a server runs.

    A worker thread that is busy with a wiki keeps the interpreter. Python asks it to pass
    the interpreter on only once another thread has waited a whole switch interval without
    being woken, and every short system call of the worker, and every hash of a longer text,
    wakes the waiting thread just to find the interpreter taken again. A worker that makes
    such a call more than once per interval passes the interpreter on only by chance.

    Wiki work makes at least one such call for each page, and a page of ordinary length is
    read in a few tenths of a millisecond. The interval has to be shorter than that. During
    a lint of 2,000 such pages the thread that answers requests waited 2.4 seconds with the
    default and 1.9 seconds with 1 ms; with 0.05 ms it waits 0.05 seconds. The work itself
    takes no longer, because the interval only counts while another thread is waiting.

    This sets the whole interpreter, so it belongs to the program that owns the process and
    is put back when the server ends.
    """
    previous = sys.getswitchinterval()
    if previous <= _SERVER_SWITCH_INTERVAL:
        yield
        return
    sys.setswitchinterval(_SERVER_SWITCH_INTERVAL)
    try:
        yield
    finally:
        # Python keeps whole microseconds and cuts the rest off; half of one more makes
        # the value it handed out come back as the same number.
        sys.setswitchinterval(previous + 5e-7)


@contextmanager
def _a_turn(workspace: Workspace) -> Generator[None]:
    """Let the earlier pieces of work for this workspace end, then run one piece."""
    patience = _Patience(LOCK_WAIT_SECONDS)
    turn = _turn(workspace)
    began = time.monotonic()
    if not turn.acquire(timeout=patience.seconds):
        raise WorkspaceBusyError(
            "this process was still working on the workspace after "
            f"{LOCK_WAIT_SECONDS:g} seconds of waiting"
        )
    try:
        patience.spend(time.monotonic() - began)
        token = _PATIENCE.set(patience)
        try:
            yield
        finally:
            _PATIENCE.reset(token)
    finally:
        turn.release()


def _turn(workspace: Workspace) -> threading.Lock:
    key = os.path.realpath(workspace.root)
    with _TURNS_GUARD:
        turn = _TURNS.get(key)
        if turn is None:
            turn = threading.Lock()
            _TURNS[key] = turn
        return turn


def open_workspace_directory(
    workspace: Workspace,
    parts: tuple[str, ...],
    *,
    label: str,
    create_from: int | None = None,
) -> AbstractContextManager[int]:
    """Open a directory of the workspace through no link, for its descriptor."""
    if any(not part or part in {".", ".."} or "/" in part for part in parts):
        raise TransactionError(f"{label} is not a safe workspace-relative directory")
    return open_directory_below(
        workspace.root,
        parts,
        lambda reason: TransactionError(f"{label} {reason}"),
        create_from=create_from,
    )


@contextmanager
def workspace_lock(workspace: Workspace) -> Generator[None]:
    """Keep every other BundleWalker process out of the workspace for the length of the block.

    Waits up to ``LOCK_WAIT_SECONDS`` for a process that is already in, then gives up with
    ``WorkspaceBusyError`` and leaves everything as it is. Inside ``off_event_loop`` the
    piece of work has that long for all of its waits together.
    """
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    with open_workspace_directory(
        workspace,
        (PRIVATE_DIRECTORY,),
        label="transaction lock parent",
        create_from=0,
    ) as parent_descriptor:
        descriptor: int | None = None
        locked = False
        try:
            try:
                try:
                    descriptor = os.open(
                        LOCK_NAME,
                        flags | os.O_CREAT | os.O_EXCL,
                        0o600,
                        dir_fd=parent_descriptor,
                    )
                    flush_directory(parent_descriptor)
                except FileExistsError:
                    descriptor = os.open(LOCK_NAME, flags, dir_fd=parent_descriptor)
                metadata = os.fstat(descriptor)
                if not stat.S_ISREG(metadata.st_mode):
                    raise TransactionError("workspace transaction lock is not a regular file")
                _lock_patiently(descriptor, _PATIENCE.get(None) or _Patience(LOCK_WAIT_SECONDS))
                locked = True
            except OSError as exc:
                raise TransactionError("could not acquire workspace transaction lock") from exc
            yield
        finally:
            if descriptor is not None:
                try:
                    if locked:
                        fcntl.flock(descriptor, fcntl.LOCK_UN)
                finally:
                    os.close(descriptor)


def _lock_patiently(descriptor: int, patience: _Patience) -> None:
    """Take the exclusive lock, asking again and again until it is free or patience is spent.

    Asking once and waiting would wait for as long as the other process keeps the lock, and
    a process that hangs keeps it forever. A server would then hold one request, and at its
    shutdown one thread, for just as long.
    """
    began = time.monotonic()
    pause = _FIRST_LOCK_PAUSE
    try:
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                remaining = patience.seconds - (time.monotonic() - began)
                if remaining <= 0:
                    raise WorkspaceBusyError(
                        "another process still had the workspace after "
                        f"{LOCK_WAIT_SECONDS:g} seconds of waiting"
                    ) from None
                time.sleep(min(pause, remaining))
                pause = min(pause * 2, _LONGEST_LOCK_PAUSE)
            else:
                return
    finally:
        patience.spend(time.monotonic() - began)
