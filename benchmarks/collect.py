# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Collect an isolated suite 2 row from the checked-out candidate."""

import argparse
import json
import math
import os
import platform
import subprocess
import sys
from pathlib import Path
from tempfile import gettempdir
from typing import Any

from benchmarks.qualification import BROWSER, PHASES, Record, parse, verify_installation

Data = dict[str, Any]


def host_sample(directory: Path) -> dict[str, int | float]:
    """Describe the temporary fixture volume and load without recording local paths."""
    disk = os.statvfs(directory)
    return {
        "logical_cpus": os.cpu_count() or 1,
        "load_1m": os.getloadavg()[0],
        "block_bytes": disk.f_frsize,
        "available_bytes": disk.f_bavail * disk.f_frsize,
    }


def run(module: str, *args: str) -> str:
    print(json.dumps({"before": module, **host_sample(Path(gettempdir()))}), flush=True)
    result = subprocess.run(
        [sys.executable, "-m", "benchmarks." + module, *args],
        capture_output=True,
        text=True,
        timeout=3600,
    )
    print(json.dumps({"after": module, **host_sample(Path(gettempdir()))}), flush=True)
    if result.returncode:
        raise ValueError(f"{module} failed")
    return result.stdout


def browser(log: str) -> tuple[list[float], Data, Data]:
    lines = [json.loads(line) for line in log.splitlines() if line.startswith("{")]

    def one(name: str) -> Data:
        (match,) = (row for row in lines if name in row)
        return match

    library = [row for row in lines if row.get("stage") == "library"]
    stages = [row for row in lines if "stage" in row and row["stage"] != "library"]
    if (
        one("snapshots")["snapshots"] != 0
        or one("private")["private"] is not True
        or one("health_requests")["health_requests"] != 1
        or one("profile")["profile"] != "probe"
        or not 0 < one("checked")["checked"] <= one("total")["total"]
        or one("total")["total"] != 10020
        or len(library) != 30
        or len(stages) != len(BROWSER)
        or {s["stage"] for s in stages} != BROWSER
    ):
        raise ValueError("incomplete cockpit")
    return (
        [r["ms"] for r in library],
        {"browser_" + r["stage"]: r["ms"] for r in stages},
        {
            "idle_rss": one("idle_rss")["idle_rss"],
            "browser_rss": round(one("profile")["peak_mib"] * (1 << 20)),
            "archive": one("archive_bytes")["archive_bytes"],
            "archive_disk": one("private")["disk_bytes"],
            "library_payload": max(r["bytes"] for r in library),
        },
    )


def diagnostics(snapshot: Data, log: str) -> Data:
    """Retain the probe's scheduling and deferred inventory costs outside the gate."""
    reloads: list[dict[str, float]] = []
    waits: list[int] = []
    server: dict[str, list[float]] = {}
    ready: dict[str, int] = {}
    for line in log.splitlines():
        if line.startswith("{"):
            row = json.loads(line)
            if "inventory_wait_ms" in row:
                waits.append(int(row["inventory_wait_ms"]))
            if row.get("stage") == "library":
                names = (
                    "minimal_ms",
                    "roster_ms",
                    "rows_ms",
                    "focus_ms",
                    "render_ms",
                    "assertion_ms",
                )
                metrics = {name: float(row[name]) for name in names}
                if not all(math.isfinite(value) and value >= 0 for value in metrics.values()):
                    raise ValueError("invalid Library timing")
                reloads.append(metrics)
                continue
            if "stage" not in row:
                for name in ("status", "roster", "health", "edit"):
                    if name + "_ms" in row:
                        server.setdefault(name, []).append(float(row[name + "_ms"]))
            if row.get("stage") in ("health", "edit") and "after_response_ms" in row:
                ready[row["stage"]] = int(row["after_response_ms"])
    return {
        "max_loop_lag_ms": float(snapshot["max_loop_lag_ms"]),
        "inventory_wait_ms": waits,
        **({"library_ms": reloads} if reloads else {}),
        "server_ms": server,
        "after_response_ms": ready,
    }


def combine(snapshot: Data, transaction: Data, log: str, revision: str, attempt: str) -> Record:
    library, phases, sizes = browser(log)
    samples = snapshot["samples"]
    warm = snapshot["warm_ms"]
    phases.update({k: v["ms"] for k, v in samples.items() if k in PHASES})
    phases.update(transaction["phases"])
    sizes.update(
        {k: transaction[k] for k in ("transaction_rss", "transaction_disk", "trusted_payload")}
    )
    sizes.update(
        cache=max(transaction["cache"], max(s["cache_bytes"] for s in samples.values())),
        snapshot_rss=max(s["peak_rss_bytes"] for s in samples.values()),
        workspace_disk=snapshot["workspace_disk_bytes"],
        search_payload=samples["warm"]["response_bytes"],
    )
    row = {
        "suite": 2,
        "revision": revision,
        "run": attempt,
        "tree": snapshot["tree"],
        "system": platform.system(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "phases": phases,
        "sizes": sizes,
        "timings": {
            "library": library,
            "lint": transaction["lint"],
            "trusted": transaction["trusted"],
            "reader": warm["trusted"],
            "search": warm["search"],
            "open": warm["open"],
        },
    }
    return parse([row], revision, attempt)[0]


def verify(revision: str) -> None:
    if subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True
    ).strip() != revision or subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=normal"]
    ):
        raise ValueError("expected a clean candidate checkout")
    verify_installation(revision)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--run", required=True)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    verify(args.revision)
    snapshot = json.loads(run("snapshots", "--profile", "probe", "--repeat-warm"))
    transaction = json.loads(run("maintenance"))
    log = run("cockpit", "--profile", "probe", "--series")
    verify(args.revision)
    record = combine(snapshot, transaction, log, args.revision, args.run)
    print(json.dumps(diagnostics(snapshot, log), allow_nan=False))
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as f:
        f.write(record.model_dump_json(indent=2) + "\n")


if __name__ == "__main__":
    main()
