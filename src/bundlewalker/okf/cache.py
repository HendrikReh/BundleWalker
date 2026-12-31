# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""An in-memory cache that never holds more than a fixed budget."""

from __future__ import annotations

import os
from collections import OrderedDict
from collections.abc import Callable, Generator, Hashable
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from typing import cast


class BoundedCache[K: Hashable, V]:
    """Remember values by key and forget the ones used longest ago once the budget is spent.

    Each value comes with a cost, in whatever unit the caller counts in. The values held
    never cost more than ``budget`` together, and a value that alone costs more than the
    budget is not kept. Several threads may use one cache.
    """

    def __init__(self, budget: int) -> None:
        self._budget = budget
        self._entries: OrderedDict[K, tuple[V, int]] = OrderedDict()
        self._cost = 0
        self._lock = Lock()

    @property
    def budget(self) -> int:
        return self._budget

    @property
    def cost(self) -> int:
        """What the values held cost together."""
        with self._lock:
            return self._cost

    def get(self, key: K) -> V | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            self._entries.move_to_end(key)
            return entry[0]

    def put(self, key: K, value: V, cost: int) -> None:
        with self._lock:
            replaced = self._entries.pop(key, None)
            if replaced is not None:
                self._cost -= replaced[1]
            if cost > self._budget:
                return
            self._entries[key] = (value, cost)
            self._cost += cost
            while self._cost > self._budget:
                _, (_, forgotten_cost) = self._entries.popitem(last=False)
                self._cost -= forgotten_cost

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._cost = 0

    def forget(self, matches: Callable[[K], bool]) -> None:
        with self._lock:
            for key in [key for key in self._entries if matches(key)]:
                self._cost -= self._entries.pop(key)[1]


def _capacity() -> int:
    try:
        mib = int(os.environ.get("BUNDLEWALKER_CACHE_MIB", "256"))
    except ValueError:
        return 0
    return max(0, min(mib, 256)) * 1024 * 1024


# One process-wide LRU. A namespace token separates unrelated typed keys, including
# identical Markdown text used by two different parsers. Costs are estimates, not RSS.
_shared = BoundedCache[tuple[object, Hashable], object](_capacity())


_bypass = ContextVar("bundlewalker_no_cache", default=False)


@contextmanager
def uncached() -> Generator[None]:
    """Bypass derived state for this caller, including its worker threads."""
    token = _bypass.set(True)
    try:
        yield
    finally:
        _bypass.reset(token)


def derived_limit() -> int:
    return 0 if _bypass.get() else _shared.budget


def derived_bytes() -> int:
    return _shared.cost


def clear_derived() -> None:
    _shared.clear()


class DerivedCache[K: Hashable, V]:
    """Disposable content-derived facts. Never store authorization or mutable workspaces."""

    def __init__(self) -> None:
        self._namespace = object()

    def get(self, key: K) -> V | None:
        if _bypass.get():
            return None
        return cast(V | None, _shared.get((self._namespace, key)))

    def put(self, key: K, value: V, cost: int) -> None:
        if not _bypass.get():
            _shared.put((self._namespace, key), value, max(1, cost) + 128)

    def clear(self) -> None:
        _shared.forget(lambda pair: pair[0] is self._namespace)
