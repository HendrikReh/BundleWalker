# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Measure the local transaction and installed trusted MCP server on a disposable fixture."""

import asyncio
import json
import os
import resource
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from benchmarks.evidence import materialized_bytes
from benchmarks.fixtures import generate_fixture, tree_sha256
from benchmarks.interactions import build_evidence_graph
from benchmarks.profiles import PROFILES
from benchmarks.worker import SUITE_V1_TREE_SHA256, require_safe_fixture_tree
from bundlewalker.application import WorkspaceApplication
from bundlewalker.application.maintenance import Maintenance
from bundlewalker.okf.cache import derived_bytes
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.workspace import discover_workspace

KEY = "topics/branches"


def elapsed(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 3)


async def _exercise(root: Path) -> dict[str, Any]:
    require_safe_fixture_tree(root)
    if tree_sha256(root) != SUITE_V1_TREE_SHA256["probe"]:
        raise ValueError("unexpected fixture")
    ws = discover_workspace(root)
    build_evidence_graph(ws)
    regenerate_indexes(ws.wiki_dir)
    app = WorkspaceApplication(ws)
    phases: dict[str, float] = {}
    trusted: list[float] = []
    payload = 0
    params = StdioServerParameters(
        command=str(Path(sys.executable).parent / "bundlewalker-mcp"),
        args=["--workspace", str(ws.root), "--trusted"],
    )
    with open(os.devnull, "w") as log:
        async with (
            stdio_client(params, errlog=log) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            for key in ["topics/depth-10"] + [KEY] * 31:
                start = time.perf_counter()
                response = await session.call_tool("read_concept", {"concept_id": key})
                ms = elapsed(start)
                data = response.structuredContent
                if response.isError or not data or data["status"] != "ok" or not data["markdown"]:
                    raise ValueError("trusted read failed")
                if key == KEY:
                    if len(data["evidence"]) != 8:
                        raise ValueError("incorrect fan-out")
                    trusted.append(ms)
                    payload = max(payload, len(response.model_dump_json().encode()))
                else:
                    if len(data["evidence"][0]["path"]) != 12:
                        raise ValueError("incorrect chain")
                    phases["deep"] = ms
    lint: list[float] = []
    cache = derived_bytes()
    for _ in range(31):
        start = time.perf_counter()
        report = await app.lint(semantic=False, explicit_model=None)
        lint.append(elapsed(start))
        if report.deterministic_has_errors:
            raise ValueError("unexpected lint failure")
        cache = max(cache, derived_bytes())
    request = Maintenance(
        id=KEY,
        digest=(await app.read_concept(KEY)).digest,
        action="edit",
        actor="benchmark",
        title="Branches revised",
        body=OkfRepository(ws.wiki_dir).get(KEY).body,
    )
    start = time.perf_counter()
    pending = await app.prepare_revision(request)
    phases["prepare"] = elapsed(start)
    start = time.perf_counter()
    await app.apply_review(pending.review_id)
    phases["apply"] = elapsed(start)
    start = time.perf_counter()
    actual = await app.read_concept(KEY)
    phases["post_apply"] = elapsed(start)
    if actual.title != request.title:
        raise ValueError("post-apply mismatch")
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "phases": phases,
        "trusted": trusted[1:],
        "lint": lint[1:],
        "transaction_rss": peak if sys.platform == "darwin" else peak * 1024,
        "cache": max(cache, derived_bytes()),
        "transaction_disk": materialized_bytes(root),
        "trusted_payload": payload,
    }


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        destination = Path(temp) / "workspace"
        generate_fixture(destination, PROFILES["probe"])
        print(json.dumps(asyncio.run(_exercise(destination))))
