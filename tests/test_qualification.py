# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path
from typing import Any

import pytest

from benchmarks import qualification as gate
from benchmarks.worker import SUITE_V1_TREE_SHA256

REV = "a" * 40


def matrix() -> list[dict[str, Any]]:
    return [
        {
            "suite": 2,
            "revision": REV,
            "run": "123-1",
            "system": os,
            "python": py + ".1",
            "machine": "arm64",
            "tree": SUITE_V1_TREE_SHA256["probe"],
            "timings": {name: [1.0] * 30 for name in gate.TIMINGS},
            "phases": dict.fromkeys(gate.PHASES, 2.0),
            "sizes": dict.fromkeys(gate.SIZES, 123),
        }
        for os, py in gate.ENVIRONMENTS
    ]


def evaluate(rows: list[dict[str, Any]]) -> list[str]:
    return gate.evaluate(rows, REV, "123-1", gate.policy())


def test_approved_suite_2_policy_matches_maintainer_decision() -> None:
    limits = gate.policy()
    assert limits.review == "https://github.com/HendrikReh/BundleWalker/pull/173"
    assert limits.p95_ms == {
        "search": 250,
        "open": 100,
        "trusted": 500,
        "library": 500,
        "lint": 5000,
    }
    assert limits.maximum_bytes == {
        "cache": 256 << 20,
        "idle_rss": (512 << 20) - 1,
        "transaction_rss": (1024 << 20) - 1,
    }
    assert not gate.evaluate(matrix(), REV, "123-1", limits)


def test_review_and_complete_independent_matrix_required() -> None:
    rows = matrix()
    assert not evaluate(rows)
    pending = gate.policy().model_copy(update={"review": None})
    assert gate.evaluate(rows, REV, "123-1", pending) == ["unreviewed policy"]
    assert evaluate(rows[:-1])
    assert evaluate([*rows, rows[0]])
    assert evaluate([*rows[:-1], rows[0]])
    rows[0]["run"] = "123-2"
    with pytest.raises(ValueError):
        evaluate(rows)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("revision", "b" * 40),
        ("tree", "wrong"),
        ("metadata", "private"),
        ("python", "3.12.0"),
        ("suite", 1),
        ("phases", {}),
        ("sizes", {}),
    ],
)
def test_unusable_or_mixed_evidence(key: str, value: object) -> None:
    rows = matrix()
    rows[0][key] = value
    with pytest.raises(ValueError):
        gate.parse(rows, REV, "123-1")


def test_recompute_nearest_rank_and_enforce_memory() -> None:
    rows = matrix()
    samples = rows[0]["timings"]["library"]
    samples[0] = 501.0
    assert not evaluate(rows)
    samples[1] = 501.0
    assert evaluate(rows)
    samples[0] = 1.0
    rows[0]["sizes"]["idle_rss"] = 512 << 20
    assert evaluate(rows)
    rows[0]["sizes"]["idle_rss"] = 1
    rows[0]["sizes"]["cache"] = (256 << 20) + 1
    assert evaluate(rows)


@pytest.mark.parametrize("samples", [[1.0] * 29, [0.0] * 30, [float("nan")] * 30, [True] * 30])
def test_missing_or_invalid_observations(samples: list[float]) -> None:
    rows = matrix()
    rows[0]["timings"]["trusted"] = samples
    with pytest.raises(ValueError):
        gate.parse(rows, REV, "123-1")


def test_cockpit_requires_whole_journey_and_private_export() -> None:
    import json

    from benchmarks.collect import browser

    rows: list[dict[str, Any]] = [{"stage": s, "ms": 42} for s in gate.BROWSER]
    rows.extend([{"stage": "library", "ms": 5, "bytes": 410}] * 30)
    rows.extend(
        [
            {"idle_rss": 100},
            {"health_requests": 1, "profile": "probe", "peak_mib": 10},
            {"checked": 21, "total": 10020},
            {"snapshots": 0},
            {"archive_bytes": 200},
            {"private": True, "disk_bytes": 456},
        ]
    )

    def read() -> list[float]:
        return browser("\n".join(map(json.dumps, rows)))[0]

    assert read() == [5] * 30
    rows[-1]["private"] = False
    with pytest.raises(ValueError):
        read()
    rows[-1]["private"] = True
    rows.pop(0)
    with pytest.raises(ValueError):
        read()


def test_acceptance_rejects_empty_failed_or_skipped_selections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess
    from unittest.mock import Mock

    from scripts.acceptance import check

    for output, expected in [(b"", False), (b"1 passed, 1 skipped", False), (b"2 passed", True)]:
        result = subprocess.CompletedProcess(["pytest"], 0, stdout=output)
        monkeypatch.setattr(subprocess, "run", Mock(return_value=result))
        assert check("A09", ["pytest"], pytest=True)["ok"] == expected


def test_gate_rejects_duplicate_fields_and_hides_bad_inputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    from benchmarks import qualification

    monkeypatch.setattr(sys, "argv", ["gate", str(tmp_path), "--revision", REV, "--run", "123-1"])
    assert qualification.main() == 1
    assert "incomplete matrix" in capsys.readouterr().out
    (tmp_path / "row.json").write_text('{"tree":"sensitive","tree":"other"}')
    assert qualification.main() == 1
    assert "sensitive" not in capsys.readouterr().out
    with pytest.raises(ValueError):
        qualification.unique([("run", "1-1"), ("run", "1-2")])


def test_collector_reports_only_numeric_lag_and_inventory_diagnostics() -> None:
    from benchmarks import collect

    log = '{"stage":"first","ms":42}\n{"inventory_wait_ms":123,"unrelated":"ignore"}'
    assert collect.diagnostics({"max_loop_lag_ms": 3.5}, log) == {
        "max_loop_lag_ms": 3.5,
        "inventory_wait_ms": [123],
        "server_ms": {},
        "after_response_ms": {},
    }


def test_host_samples_report_load_and_storage_without_paths(tmp_path: Path) -> None:
    from benchmarks import collect

    sample = collect.host_sample(tmp_path)
    assert set(sample) == {"logical_cpus", "load_1m", "block_bytes", "available_bytes"}
    assert sample["logical_cpus"] >= 1
    assert sample["load_1m"] >= 0
    assert sample["available_bytes"] >= sample["block_bytes"] > 0


def test_browser_diagnostics_distinguish_server_and_ready_times() -> None:
    from benchmarks import collect

    log = "\n".join(
        [
            '{"stage":"health","after_response_ms":13,"ms":100}',
            '{"stage":"edit","after_response_ms":21,"ms":210}',
            '{"health_ms":80.5,"unrelated":"ignore"}',
            '{"edit_ms":132.0}',
            '{"status_ms":100.0}',
            '{"status_ms":12.5}',
        ]
    )
    report = collect.diagnostics({"max_loop_lag_ms": 3.5}, log)
    assert report["server_ms"] == {"health": [80.5], "edit": [132.0], "status": [100.0, 12.5]}
    assert report["after_response_ms"] == {"health": 13, "edit": 21}


@pytest.mark.parametrize("record", [None, "b" * 40, REV + "-dirty", REV, "editable"])
@pytest.mark.parametrize("command", ["collect", "acceptance"])
def test_candidate_requires_exact_installation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, record: str | None, command: str
) -> None:
    import subprocess
    import sys
    from unittest.mock import Mock

    import bundlewalker
    from benchmarks import collect
    from scripts import acceptance

    prefix = tmp_path / "venv"
    package = (tmp_path / "src" if record == "editable" else prefix) / "bundlewalker"
    package.mkdir(parents=True)
    if record:
        (package / "_commit.txt").write_text(REV if record == "editable" else record)
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(bundlewalker, "__file__", str(package / "__init__.py"))

    def git(args: list[str], *, text: bool = False) -> str:
        return REV if "rev-parse" in args else ""

    monkeypatch.setattr(subprocess, "check_output", git)
    if command == "collect":
        if record == REV:
            collect.verify(REV)
        else:
            with pytest.raises(ValueError, match="installed candidate"):
                collect.verify(REV)
    else:
        monkeypatch.setattr(sys, "argv", ["acceptance", str(tmp_path), "--run", "local"])
        monkeypatch.setattr(
            acceptance, "fingerprint", Mock(side_effect=RuntimeError("measurement"))
        )
        if record == REV:
            with pytest.raises(RuntimeError, match="measurement"):
                acceptance.main()
        else:
            with pytest.raises(SystemExit) as exc:
                acceptance.main()
            assert exc.value.code == 2


@pytest.mark.parametrize("event", ["dirty-start", "dirty-end", "new-head"])
def test_acceptance_rejects_checkout_drift(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, event: str
) -> None:
    import subprocess
    import sys
    from unittest.mock import Mock

    import bundlewalker
    from scripts import acceptance

    (tmp_path / "_commit.txt").write_text(REV)
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(bundlewalker, "__file__", str(tmp_path / "__init__.py"))
    monkeypatch.setattr(sys, "argv", ["acceptance", str(tmp_path), "--run", "local"])
    checks = Mock(return_value={"ok": True})
    monkeypatch.setattr(acceptance, "check", checks)
    monkeypatch.setattr(acceptance, "fingerprint", lambda: "unchanged")

    def git(args: list[str], *, text: bool = False) -> str:
        if "rev-parse" in args:
            return "b" * 40 if event == "new-head" and checks.called else REV
        assert "status" in args
        return (
            " M tests/test_qualification.py"
            if event == "dirty-start" or (event == "dirty-end" and checks.called)
            else ""
        )

    monkeypatch.setattr(subprocess, "check_output", git)
    with pytest.raises(SystemExit) as exc:
        acceptance.main()
    assert exc.value.code == 2
    assert checks.called == (event != "dirty-start")


def test_collect_warm_reload_milestones_without_resource_names() -> None:
    import json

    from benchmarks import collect

    metrics = {
        "minimal_ms": 50,
        "roster_ms": 120,
        "rows_ms": 135,
        "focus_ms": 136,
        "render_ms": 15,
        "assertion_ms": 8,
    }
    log = "\n".join(
        [
            json.dumps(dict(stage="first", **metrics)),
            '{"roster_ms":90}',
            json.dumps(dict(stage="library", url="private", **metrics)),
        ]
    )
    values = collect.diagnostics({"max_loop_lag_ms": 1}, log)
    assert values["library_ms"] == [metrics]
    assert values["server_ms"] == {"roster": [90]}
