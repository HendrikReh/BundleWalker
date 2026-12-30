# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Per-run disclosure accounting, usable without importing the model library."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256

from bundlewalker.errors import AgentFailure, AgentRunError


@dataclass(frozen=True, slots=True)
class RunLimits:
    requests: int = 16
    tools: int = 48
    seconds: float = 180
    context_bytes: int = 16 * 1024 * 1024
    request_bytes: int = 4 * 1024 * 1024


def exhausted() -> AgentRunError:
    return AgentRunError("model run limit reached", reason=AgentFailure.BUDGET_EXHAUSTED)


_selection = ContextVar[dict[str, str] | None]("bundlewalker_model_id", default=None)


@contextmanager
def capture_selection() -> Generator[dict[str, str]]:
    selection: dict[str, str] = {}
    token = _selection.set(selection)
    try:
        yield selection
    finally:
        _selection.reset(token)


def selected(model: str) -> None:
    sink = _selection.get()
    if sink is not None:
        sink["model_id"] = sha256(model.encode("utf-8", "replace")).hexdigest()


_report = ContextVar[dict[str, int] | None]("bundlewalker_usage", default=None)


@contextmanager
def capture_usage() -> Generator[dict[str, int]]:
    """One local sink per adapter request. Never retain messages or provider details."""
    usage: dict[str, int] = {}
    token = _report.set(usage)
    try:
        yield usage
    finally:
        _report.reset(token)


def report_usage(**counts: int) -> None:
    sink = _report.get()
    if sink is not None:
        sink.update(counts)
