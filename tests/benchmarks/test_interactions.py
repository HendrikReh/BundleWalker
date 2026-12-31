# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

from benchmarks.interactions import run


def test_interactions_observe_edits_swaps_and_evidence(tmp_path: Path) -> None:
    samples = run(tmp_path / "workspace", "smoke")
    startup = samples.pop("startup")
    assert startup["duration_ns"] > 0
    assert startup["response_bytes"] > 0
    assert set(samples) == {
        "cold_search",
        "warm_search",
        "one_edit",
        "bulk_edit",
        "after_swap",
        "deep_evidence",
        "branching_evidence",
    }
    for sample in samples.values():
        assert sample["response_bytes"] > 0
        assert sample["disk_bytes"] > 0
        assert sample["rss_bytes"] > 0
        assert sample["duration_ns"] > 0
        assert 0 <= sample["scans"] <= 1


def test_snapshot_matrix_exercises_direct_and_warm_paths(tmp_path: Path) -> None:
    from benchmarks.snapshots import run_matrix

    result = run_matrix("smoke", repeat_warm=True)
    assert result["samples"]["warm"]["scans"] == 0
    assert result["samples"]["single_page"]["scans"] == 0
    assert result["samples"]["disabled"]["cache_bytes"] == 0
    assert result["samples"]["swap"]["response_bytes"] > 0
    assert result["samples"]["trusted"]["response_bytes"] > 0
    assert result["max_loop_lag_ms"] >= 0
    repeated = result["warm_ms"]
    assert set(repeated) == {"search", "open", "trusted"}
    for series in repeated.values():
        assert len(series) == 30
        assert all(ms >= 0 for ms in series)
