# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Offline, sequential workspace interactions, separate from the frozen suite."""

import argparse
import asyncio
import json
import platform
import resource
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypeVar
from unittest.mock import patch

from pydantic import BaseModel

from benchmarks.evidence import materialized_bytes
from benchmarks.fixtures import generate_fixture
from benchmarks.profiles import PROFILES
from benchmarks.scenarios.mutation import prepare_ingestion_application
from bundlewalker.application.agent_access import AgentReader
from bundlewalker.application.contracts import InlineSource
from bundlewalker.okf.documents import clear_parse_cache, parse_document
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.revision import Revision, revise
from bundlewalker.workspace import AgentPolicy, Workspace

_Result = TypeVar("_Result", bound=BaseModel)
_NOW = datetime(2026, 7, 19, 12, tzinfo=UTC)


def build_evidence_graph(workspace: Workspace) -> None:
    """A twelve-page chain and a fan-out sharing the same managed original."""
    root = workspace.wiki_dir
    source = "sources/concept-000000"
    path = root / f"{source}.md"
    path.write_text(path.read_text().replace("---\n", "---\nstale_after: 2099-01-01\n", 1))
    keys = [source]

    def topic(name: str, targets: list[str]) -> str:
        key = f"topics/{name}"
        refs = "\n".join(f"[{i}] [Page](/{t}.md)" for i, t in enumerate(targets, 1))
        markers = " ".join(f"[{i}]" for i in range(1, len(targets) + 1))
        (root / f"{key}.md").write_text(
            f"---\ntype: Topic\ntitle: {name}\nstale_after: 2099-01-01\n---\n"
            f"Claim {markers}.\n\n# Citations\n\n{refs}\n"
        )
        keys.append(key)
        return key

    previous = source
    for i in range(11):
        previous = topic(f"depth-{i}", [previous])
    topic("branches", [topic(f"branch-{i}", [source]) for i in range(8)])

    docs = {k: parse_document(root / f"{k}.md", root) for k in keys}
    # The M1 baseline reproducer copies this probe into the original checkout.
    if not hasattr(Revision, "evidence_digest"):
        for key, doc in docs.items():
            revision = Revision(key, "verify", actor="bench")
            doc.path.write_text(revise(doc, revision, "", "", _NOW))
        return

    from bundlewalker.evidence import EvidenceView

    view = EvidenceView(root, docs, _NOW, workspace)
    bindings = {k: view.check(k, bind=True).digest for k in keys}
    for key, doc in docs.items():
        assert bindings[key]
        revision = Revision(key, "verify", actor="bench", evidence_digest=bindings[key])
        doc.path.write_text(revise(doc, revision, "", "", _NOW))


def run(destination: Path, profile: str) -> dict[str, dict[str, int]]:
    fixture = generate_fixture(destination, PROFILES[profile])
    app = prepare_ingestion_application(fixture)
    start = time.perf_counter_ns()
    status = subprocess.run(
        [sys.executable, "-m", "bundlewalker", "workspace", "status", str(fixture.workspace.root)],
        capture_output=True,
        check=True,
    )
    samples: dict[str, dict[str, int]] = {
        "startup": {
            "duration_ns": time.perf_counter_ns() - start,
            "response_bytes": len(status.stdout),
        }
    }

    def measure(name: str, operation: Callable[[], _Result]) -> _Result:
        with (
            patch.object(
                OkfRepository, "scan", autospec=True, side_effect=OkfRepository.scan
            ) as full,
            patch.object(
                OkfRepository,
                "scan_readable",
                autospec=True,
                side_effect=OkfRepository.scan_readable,
            ) as readable,
        ):
            start = time.perf_counter_ns()
            result = operation()
            duration = time.perf_counter_ns() - start
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        samples[name] = {
            "duration_ns": duration,
            "scans": full.call_count + readable.call_count,
            "response_bytes": len(result.model_dump_json().encode()),
            "disk_bytes": materialized_bytes(destination),
            "rss_bytes": peak if sys.platform == "darwin" else peak * 1024,
        }
        return result

    def search(name: str, term: str, expected: set[str]) -> None:
        result = measure(name, lambda: asyncio.run(app.search_concepts(term)))
        assert {item.concept_id for item in result.items} == expected

    clear_parse_cache()
    for name in ("cold_search", "warm_search"):
        search(name, fixture.present_query, {fixture.read_concept_id})

    root = fixture.workspace.wiki_dir
    for name, count in (("one_edit", 1), ("bulk_edit", 10)):
        keys = fixture.concept_ids[1 : count + 1]
        for key in keys:
            with (root / f"{key}.md").open("a") as out:
                out.write(f"\n{name}\n")
        search(name, name, set(keys))

    prepared = asyncio.run(
        app.prepare_ingestion(
            InlineSource(source_name="benchmark-source.txt", content=fixture.ingestion_content),
            explicit_model="benchmark:deterministic",
        )
    )
    assert prepared.review
    asyncio.run(app.apply_review(prepared.review.review_id))
    search("after_swap", "claim", set(prepared.review.changed_paths))

    build_evidence_graph(fixture.workspace)
    reader = AgentReader(app, AgentPolicy())
    deep = measure("deep_evidence", lambda: asyncio.run(reader.read("topics/depth-10")))
    assert len(deep.evidence) == 1 and len(deep.evidence[0].path) == 12
    branches = measure("branching_evidence", lambda: asyncio.run(reader.read("topics/branches")))
    assert len(branches.evidence) == 8
    return samples


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES, default="smoke")
    args = parser.parse_args()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    with TemporaryDirectory() as tmp:
        samples = run(Path(tmp) / "knowledge", args.profile)
    print(
        json.dumps(
            {
                "revision": revision,
                "platform": platform.system(),
                "machine": platform.machine(),
                "python": platform.python_version(),
                "profile": args.profile,
                "cache": "parser cleared before first query, reused thereafter",
                "samples": samples,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
