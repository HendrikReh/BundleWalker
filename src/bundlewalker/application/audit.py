# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Optional, account-local operational history. Never consulted by transactions."""

import asyncio
import fcntl
import os
import secrets
import stat
import sys
import threading
import time
from collections.abc import Callable, Coroutine, Generator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from bundlewalker.agents.budget import capture_selection
from bundlewalker.files import DIRECTORY_FLAGS, path_exists
from bundlewalker.workspace import CONFIG_FILENAME

MAX_BYTES = 10 * 1024 * 1024
_MAX_AGE = 30 * 86400
_LOG = "operations.jsonl"
_LOCAL = threading.Lock()
type Interface = Literal["cli", "web", "mcp"]
type Operation = Literal[
    "ask",
    "lint",
    "prepare_ingestion",
    "prepare_synthesis",
    "prepare_refresh",
    "prepare_revision",
    "apply_review",
    "discard_review",
    "request_review_decision",
    "denied",
]
_DECISIONS: dict[Operation, Literal["apply", "discard"]] = {
    "apply_review": "apply",
    "discard_review": "discard",
}
_origin = ContextVar[Interface]("audit_interface", default="cli")


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    at: int
    operation: Operation
    interface: Interface
    outcome: Literal["ok", "failed", "cancelled", "denied"]
    review_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    decision: Literal["apply", "discard"] | None = None
    model_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def _storage() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not base.is_absolute():
        base = Path.home() / ".local/state"
    folder = base.resolve() / "bundlewalker" / "audit"
    if folder.resolve() != folder or any(
        path_exists(p / CONFIG_FILENAME, follow_symlinks=False) for p in (folder, *folder.parents)
    ):
        raise ValueError("unsafe audit location")
    return folder


def _private(fd: int, *, directory: bool = False) -> None:
    info = os.fstat(fd)
    valid = (
        stat.S_ISDIR(info.st_mode)
        if directory
        else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    )
    if not valid or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("unsafe audit storage")


@contextmanager
def _locked(folder: Path) -> Generator[int]:
    with _LOCAL, _file_lock(folder) as fd:
        yield fd


@contextmanager
def _file_lock(folder: Path) -> Generator[int]:
    fd = os.open(folder, DIRECTORY_FLAGS)
    try:
        _private(fd, directory=True)
        lock = os.open(
            "lock", os.O_RDWR | os.O_NOFOLLOW | os.O_CREAT | os.O_NONBLOCK, 0o600, dir_fd=fd
        )
        try:
            _private(lock)
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield fd
        finally:
            os.close(lock)
    finally:
        os.close(fd)


def _read(fd: int) -> bytes:
    try:
        log = os.open(_LOG, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return b""
    with os.fdopen(log, "rb") as stream:
        _private(log)
        if os.fstat(log).st_size > MAX_BYTES:
            stream.seek(-MAX_BYTES, os.SEEK_END)
            stream.readline(MAX_BYTES)
        return stream.read(MAX_BYTES)


def _replace(fd: int, data: bytes) -> None:
    if not data:
        with suppress(FileNotFoundError):
            os.unlink(_LOG, dir_fd=fd)
        return
    temp = secrets.token_hex(16)
    out = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
    try:
        with os.fdopen(out, "wb") as stream:
            stream.write(data)
        os.replace(temp, _LOG, src_dir_fd=fd, dst_dir_fd=fd)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(temp, dir_fd=fd)


def _update(event: Event | None, now: int | None) -> list[Event]:
    folder = _storage()
    if event:
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    elif not path_exists(folder):
        return []
    with _locked(folder) as fd:
        cutoff = (int(time.time()) if now is None else now) - _MAX_AGE
        previous = _read(fd)
        lines = previous.splitlines()
        if event:
            lines.append(event.model_dump_json().encode())
        kept: list[bytes] = []
        events: list[Event] = []
        size = 0
        for line in reversed(lines):
            item = Event.model_validate_json(line)
            if item.at <= cutoff:
                continue
            size += len(line) + 1
            if size > MAX_BYTES:
                break
            kept.append(line + b"\n")
            events.append(item)
        data = b"".join(reversed(kept))
        if event or data != previous:
            _replace(fd, data)
        return list(reversed(events))


def append(event: Event, *, now: int | None = None) -> None:
    _update(event, now)


def history(*, now: int | None = None) -> list[Event]:
    return _update(None, now)


def clear() -> None:
    folder = _storage()
    if path_exists(folder):
        with _locked(folder) as fd:
            _replace(fd, b"")


@contextmanager
def via(interface: Interface) -> Generator[None]:
    token = _origin.set(interface)
    try:
        yield
    finally:
        _origin.reset(token)


async def record(
    operation: Operation,
    outcome: Literal["ok", "failed", "cancelled", "denied"],
    review_id: str | None = None,
    model_id: str | None = None,
) -> None:
    if os.environ.get("BUNDLEWALKER_AUDIT") != "1":
        return
    try:
        event = Event(
            at=int(time.time()),
            operation=operation,
            interface=_origin.get(),
            outcome=outcome,
            review_id=review_id,
            decision=_DECISIONS.get(operation),
            model_id=model_id,
        )
        await asyncio.to_thread(append, event)
    except (OSError, ValueError, RuntimeError, OverflowError):
        # Even a failed audit write must leave an owner decision authoritative.
        with suppress(OSError, ValueError):
            print("Warning: local audit history could not be updated.", file=sys.stderr)


def observed[**P, T](
    operation: Operation,
) -> Callable[[Callable[P, Coroutine[Any, Any, T]]], Callable[P, Coroutine[Any, Any, T]]]:
    def decorate(fn: Callable[P, Coroutine[Any, Any, T]]) -> Callable[P, Coroutine[Any, Any, T]]:
        @wraps(fn)
        async def run(*args: P.args, **kwargs: P.kwargs) -> T:
            if os.environ.get("BUNDLEWALKER_AUDIT") != "1":
                return await fn(*args, **kwargs)
            raw_id: object = None
            if operation in _DECISIONS:
                raw_id = args[1] if len(args) > 1 else kwargs.get("review_id")
            elif operation == "request_review_decision":
                raw_id = getattr(args[1], "review_id", None)
            identifier = raw_id if isinstance(raw_id, str) else None
            with capture_selection() as selection:
                try:
                    result = await fn(*args, **kwargs)
                except asyncio.CancelledError:
                    await record(operation, "cancelled", identifier, selection.get("model_id"))
                    raise
                except Exception:
                    await record(operation, "failed", identifier, selection.get("model_id"))
                    raise
            review = getattr(result, "review", result)
            await record(
                operation, "ok", getattr(review, "review_id", identifier), selection.get("model_id")
            )
            return result

        return run

    return decorate
