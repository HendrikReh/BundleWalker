# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Rehearse the managed cockpit on a disposable suite-v1 fixture and production assets."""

import argparse
import asyncio
import json
import os
import resource
import shutil
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import BinaryIO
from unittest.mock import patch

from benchmarks.fixtures import generate_fixture, tree_sha256
from benchmarks.interactions import build_evidence_graph
from benchmarks.profiles import PROFILES
from benchmarks.worker import SUITE_V1_TREE_SHA256, require_safe_fixture_tree
from bundlewalker.application import administration, exchange, knowledge, maintenance, managed
from bundlewalker.application.bookmarks import WorkspaceManager
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.workspace import Workspace, discover_workspace, initialize_workspace
from scripts.run_web_smoke import run_smoke


def _timed[**P, T](label: str, operation: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    async def run(*args: P.args, **kwargs: P.kwargs) -> T:
        start = time.perf_counter()
        result = await operation(*args, **kwargs)
        print(json.dumps({label: round(1000 * (time.perf_counter() - start), 2)}), flush=True)
        return result

    return run


def _peak_mib() -> float:
    return round(
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        / (1024**2 if sys.platform == "darwin" else 1024),
        1,
    )


def rehearsal(profile: str, fixture: Path | None, *, series: bool = False) -> int:
    def create(root: Path) -> Workspace:
        if fixture is None:
            ws = generate_fixture(root, PROFILES[profile]).workspace
        else:
            require_safe_fixture_tree(fixture)
            shutil.copytree(fixture, root, symlinks=True)
            require_safe_fixture_tree(root)
            ws = discover_workspace(root)
        if tree_sha256(root) != SUITE_V1_TREE_SHA256[profile]:
            raise ValueError("Expected unmodified suite-v1 fixture")
        build_evidence_graph(ws)
        regenerate_indexes(ws.wiki_dir)
        (ws.wiki_dir / "example.bin").write_bytes(b"synthetic asset")
        second = initialize_workspace(root.parent / "companion")
        (second.wiki_dir / "item.md").write_text(
            "---\ntype: Topic\ntitle: Companion\n---\nbenchmark-needle\n"
        )
        manager = WorkspaceManager()
        manager.add(second.root, name="Companion", favorite=True)
        manager.add(ws.root, name="Benchmark", favorite=True)
        return ws

    archive = exchange.write_archive

    def export(ws: Workspace, output: BinaryIO) -> None:
        start = time.perf_counter()
        archive(ws, output)
        meta = os.fstat(output.fileno())
        print(
            json.dumps(
                {
                    "archive_ms": round(1000 * (time.perf_counter() - start)),
                    "disk_bytes": meta.st_blocks * 512,
                    "private": not meta.st_mode & 0o077,
                    "peak_mib": _peak_mib(),
                }
            ),
            flush=True,
        )

    checks: list[int] = []
    original = managed.health

    def measure(ws: Workspace, now: datetime, cursor: str | None) -> managed.Health:
        start = time.perf_counter()
        result = original(ws, now, cursor)
        checks.append(result.total)
        print(
            json.dumps(
                {
                    "health_ms": round(1000 * (time.perf_counter() - start)),
                    "peak_mib": _peak_mib(),
                    "checked": result.checked,
                    "total": result.total,
                }
            ),
            flush=True,
        )
        return result

    with (
        patch.object(managed, "health", measure),
        patch.object(exchange, "write_archive", export),
        patch.object(knowledge, "library", _timed("roster_ms", knowledge.library)),
        patch.object(administration, "status", _timed("status_ms", administration.status)),
        patch.object(
            maintenance, "prepare_revision", _timed("edit_ms", maintenance.prepare_revision)
        ),
    ):
        status = asyncio.run(
            run_smoke(
                ["node", "frontend/large-cockpit.mjs", *(["--series"] if series else [])], create
            )
        )
    print(json.dumps({"health_requests": len(checks), "peak_mib": _peak_mib(), "profile": profile}))
    return status or int(len(checks) != 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=["large", "probe"], default="probe")
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--series", action="store_true")
    args = parser.parse_args()
    raise SystemExit(rehearsal(args.profile, args.fixture, series=args.series))
