# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Cooperative cancellation for disposable work on a worker thread."""

import asyncio
from contextvars import ContextVar
from threading import Event

stop_requested = ContextVar[Event | None]("bundlewalker_stop_requested", default=None)


def checkpoint() -> None:
    signal = stop_requested.get()
    if signal is not None and signal.is_set():
        raise asyncio.CancelledError
