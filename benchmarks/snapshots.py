# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Offline snapshot diagnostics. Run each profile in a fresh process."""

import argparse
import asyncio
import json
import platform
import resource
import shutil
import sys
import time
from collections.abc import Awaitable
from contextvars import ContextVar
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

from pydantic import BaseModel

from benchmarks.evidence import materialized_bytes
from benchmarks.fixtures import generate_fixture, tree_sha256
from benchmarks.interactions import build_evidence_graph
from benchmarks.profiles import PROFILES
from benchmarks.worker import SUITE_V1_TREE_SHA256, require_safe_fixture_tree
from bundlewalker.application import WorkspaceApplication
from bundlewalker.application.agent_access import AgentReader
from bundlewalker.coordination import prompt_thread_switches
from bundlewalker.okf.cache import clear_derived, derived_bytes, uncached
from bundlewalker.okf.repository import OkfRepository, ReadableBundle
from bundlewalker.workspace import AgentPolicy, Workspace, discover_workspace

_scans: ContextVar[list[int] | None] = ContextVar("benchmark_scans", default=None)


async def _exercise(ws: Workspace, profile: str, *, repeat_warm: bool) -> dict[str, Any]:
    app = WorkspaceApplication(ws)
    samples: dict[str, dict[str, int | float]] = {}

    async def measure[T: BaseModel](name: str, work: Awaitable[T]) -> T:
        scans = [0]
        token = _scans.set(scans)
        try:
            start = time.perf_counter_ns()
            result = await work
            elapsed = time.perf_counter_ns() - start
        finally:
            _scans.reset(token)
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        samples[name] = {
            "ms": round(elapsed / 1e6, 2),
            "scans": scans[0],
            "cache_bytes": derived_bytes(),
            "peak_rss_bytes": peak if sys.platform == "darwin" else peak * 1024,
            "response_bytes": len(result.model_dump_json().encode()),
        }
        return result

    async def lookup(name: str, query: str, expected: set[str]) -> None:
        result = await measure(name, app.search_concepts(query))
        if {hit.concept_id for hit in result.items} != expected:
            raise ValueError(f"unexpected results for {name}")

    target = f"syntheses/concept-{PROFILES[profile].document_count - 1:06d}"
    root = ws.wiki_dir
    clear_derived()
    for name in ("cold", "warm"):
        await lookup(name, "benchmark-needle", {target})
    await measure("single_page", app.read_concept(target))

    for count, name in [(1, "edit"), (10, "bulk")]:
        keys = [f"topics/concept-{i * 10 + 1:06d}" for i in range(count)]
        if profile == "smoke":
            keys = keys[:5]
        for key in keys:
            with (root / f"{key}.md").open("a") as out:
                out.write(f"\nprobe-{name}\n")
        await lookup(name, "probe-" + name, set(keys))

    replacement = ws.root.parent / "replacement"
    shutil.copytree(root, replacement)
    path = replacement / f"{target}.md"
    path.write_text(path.read_text().replace("benchmark-needle", "replacement-needle"))
    root.rename(ws.root.parent / "previous")
    replacement.rename(root)
    await lookup("swap", "replacement-needle", {target})

    build_evidence_graph(ws)
    reader = AgentReader(app, AgentPolicy())
    checked = await measure("trusted", reader.read("topics/branches"))
    if len(checked.evidence) != 8:
        raise ValueError("unexpected evidence graph")

    # Measure lag while an independent narrow read overlaps a full search.
    start = time.monotonic()
    work = asyncio.create_task(lookup("contended", "replacement-needle", {target}))
    await asyncio.sleep(0.01)
    page = asyncio.create_task(measure("during_scan", app.read_concept(target)))
    worst = 0.0
    while True:
        instant = time.monotonic()
        worst = max(worst, instant - start - 0.01)
        if work.done():
            break
        start = instant
        await asyncio.sleep(0.01)
    await asyncio.gather(work, page)
    clear_derived()
    with uncached():
        await lookup("disabled", "replacement-needle", {target})
    result: dict[str, Any] = {
        "platform": platform.system(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "profile": profile,
        "tree": SUITE_V1_TREE_SHA256[profile],
        "max_loop_lag_ms": round(worst * 1000, 2),
        "workspace_disk_bytes": materialized_bytes(ws.root),
        "samples": samples,
    }

    if repeat_warm:
        # Keep the original matrix and its RSS measurements independent of this
        # optional series. Prime each path once after the cache-disabled run.
        series: dict[str, list[float]] = {"search": [], "open": [], "trusted": []}

        async def timed[T](name: str, work: Awaitable[T]) -> T:
            start = time.perf_counter_ns()
            value = await work
            series[name].append(round((time.perf_counter_ns() - start) / 1e6, 3))
            return value

        for _ in range(31):
            found = await timed("search", app.search_concepts("replacement-needle"))
            opened = await timed("open", app.read_concept(target))
            trusted = await timed("trusted", reader.read("topics/branches"))
            if (
                [hit.concept_id for hit in found.items] != [target]
                or opened.concept_id != target
                or trusted.evidence != checked.evidence
            ):
                raise ValueError("unexpected warm result")
        result["warm_ms"] = {name: values[1:] for name, values in series.items()}
    return result


def run_matrix(
    profile: str, fixture: Path | None = None, *, repeat_warm: bool = False
) -> dict[str, Any]:
    with TemporaryDirectory() as temp:
        destination = Path(temp) / "workspace"
        if fixture is None:
            generate_fixture(destination, PROFILES[profile])
        else:
            require_safe_fixture_tree(fixture)
            shutil.copytree(fixture, destination, symlinks=True)
        require_safe_fixture_tree(destination)
        if tree_sha256(destination) != SUITE_V1_TREE_SHA256[profile]:
            raise ValueError("expected an unmodified suite-v1 fixture")
        original = OkfRepository.scan_readable

        def counted(repository: OkfRepository) -> ReadableBundle:
            counter = _scans.get()
            if counter is not None:
                counter[0] += 1
            return original(repository)

        with prompt_thread_switches(), patch.object(OkfRepository, "scan_readable", counted):
            return asyncio.run(
                _exercise(discover_workspace(destination), profile, repeat_warm=repeat_warm)
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=["smoke", "large", "probe"], default="smoke")
    parser.add_argument("--fixture", type=Path, help="Reuse a generated fixture via a private copy")
    parser.add_argument(
        "--repeat-warm", action="store_true", help="Collect 30 warm reads per path after priming"
    )
    args = parser.parse_args()
    matrix = run_matrix(args.profile, args.fixture, repeat_warm=args.repeat_warm)
    print(json.dumps(matrix, indent=2))
