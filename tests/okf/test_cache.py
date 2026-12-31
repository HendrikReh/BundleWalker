# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from bundlewalker.okf.cache import BoundedCache


def test_a_value_is_remembered_by_its_key() -> None:
    cache = BoundedCache[str, int](budget=10)

    cache.put("a", 1, cost=4)

    assert cache.get("a") == 1
    assert cache.get("b") is None
    assert cache.cost == 4


def test_the_value_used_longest_ago_is_forgotten_first() -> None:
    cache = BoundedCache[str, int](budget=10)
    cache.put("a", 1, cost=4)
    cache.put("b", 2, cost=4)
    assert cache.get("a") == 1

    cache.put("c", 3, cost=4)

    assert cache.get("b") is None
    assert (cache.get("a"), cache.get("c")) == (1, 3)
    assert cache.cost == 8


def test_as_many_values_are_forgotten_as_a_new_one_needs() -> None:
    cache = BoundedCache[str, int](budget=10)
    for key in ("a", "b", "c", "d", "e"):
        cache.put(key, 0, cost=2)

    cache.put("f", 1, cost=7)

    assert [key for key in ("a", "b", "c", "d", "e", "f") if cache.get(key) is not None] == [
        "e",
        "f",
    ]
    assert cache.cost == 9


def test_a_value_that_costs_more_than_the_budget_is_not_kept() -> None:
    cache = BoundedCache[str, int](budget=10)
    cache.put("a", 1, cost=4)

    cache.put("b", 2, cost=11)

    assert cache.get("b") is None
    assert cache.get("a") == 1
    assert cache.cost == 4


def test_a_value_that_costs_exactly_the_budget_is_kept() -> None:
    cache = BoundedCache[str, int](budget=10)
    cache.put("a", 1, cost=4)

    cache.put("b", 2, cost=10)

    assert cache.get("a") is None
    assert cache.get("b") == 2
    assert cache.cost == 10


def test_putting_a_key_again_replaces_its_value_and_its_cost() -> None:
    cache = BoundedCache[str, int](budget=10)
    cache.put("a", 1, cost=4)
    cache.put("b", 2, cost=4)

    cache.put("a", 3, cost=6)

    assert (cache.get("a"), cache.get("b")) == (3, 2)
    assert cache.cost == 10


def test_replacing_a_value_with_one_that_is_too_costly_forgets_the_key() -> None:
    cache = BoundedCache[str, int](budget=10)
    cache.put("a", 1, cost=4)

    cache.put("a", 2, cost=11)

    assert cache.get("a") is None
    assert cache.cost == 0


def test_clear_forgets_everything() -> None:
    cache = BoundedCache[str, int](budget=10)
    cache.put("a", 1, cost=4)
    cache.put("b", 2, cost=4)

    cache.clear()

    assert (cache.get("a"), cache.get("b")) == (None, None)
    assert cache.cost == 0
    cache.put("c", 3, cost=10)
    assert cache.get("c") == 3


def test_several_threads_can_use_one_cache() -> None:
    cache = BoundedCache[int, int](budget=64)

    def work(seed: int) -> int:
        seen = 0
        for step in range(2_000):
            key = (seed * 31 + step * 7) % 97
            if (value := cache.get(key)) is not None:
                assert value == key * 2
                seen += 1
            cache.put(key, key * 2, cost=1 + key % 5)
            assert 0 <= cache.cost <= 64
        return seen

    with ThreadPoolExecutor(max_workers=8) as executor:
        hits = list(executor.map(work, range(8)))

    assert sum(hits) > 0
    assert 0 < cache.cost <= 64


def test_namespaces_share_one_budget_and_bypass_does_not_replace_hot_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bundlewalker.okf import cache

    monkeypatch.setattr(cache, "_shared", BoundedCache[tuple[object, object], object](300))
    left = cache.DerivedCache[str, int]()
    right = cache.DerivedCache[str, int]()
    left.put("same", 1, 50)
    assert right.get("same") is None
    right.put("same", 2, 50)
    assert left.get("same") is None and right.get("same") == 2
    assert 0 < cache.derived_bytes() <= cache.derived_limit() == 300
    with cache.uncached():
        assert cache.derived_limit() == 0
        assert right.get("same") is None
        right.put("same", 3, 10)
    assert right.get("same") == 2
    cache.clear_derived()
    assert cache.derived_bytes() == 0


@pytest.mark.parametrize(
    ("setting", "expected"), [(None, 256), ("7", 7), ("999", 256), ("0", 0), ("-1", 0), ("x", 0)]
)
def test_process_limit(setting: str | None, expected: int, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    import sys

    if setting is None:
        monkeypatch.delenv("BUNDLEWALKER_CACHE_MIB", raising=False)
    else:
        monkeypatch.setenv("BUNDLEWALKER_CACHE_MIB", setting)
    read_limit = "from bundlewalker.okf.cache import derived_limit; print(derived_limit())"
    actual = subprocess.check_output([sys.executable, "-c", read_limit], text=True)
    assert int(actual) == expected * 1024**2
