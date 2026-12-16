# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""An in-memory cache that never holds more than a fixed budget."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable
from threading import Lock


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
