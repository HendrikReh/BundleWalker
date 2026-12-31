# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Check suite 2 evidence independently of the frozen suite 1 report."""

import argparse
import json
import math
import sys
from pathlib import Path
from statistics import median
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

import bundlewalker
from benchmarks.worker import SUITE_V1_TREE_SHA256
from bundlewalker.build import COMMIT_FILE, Commit, read_commit

ENVIRONMENTS = {(os, py) for os in ("Darwin", "Linux") for py in ("3.13", "3.14")}
TIMINGS = {"search", "open", "trusted", "library", "lint", "reader"}
BROWSER = {
    "first",
    "next",
    "search",
    "evidence",
    "connections",
    "edit",
    "discard",
    "health",
    "narrow",
    "export",
    "cross-submit",
}
PHASES = {
    "cold",
    "single_page",
    "edit",
    "bulk",
    "swap",
    "disabled",
    "contended",
    "during_scan",
    "deep",
    "prepare",
    "apply",
    "post_apply",
} | {"browser_" + stage for stage in BROWSER}
SIZES = {
    "idle_rss",
    "transaction_rss",
    "browser_rss",
    "snapshot_rss",
    "cache",
    "workspace_disk",
    "transaction_disk",
    "archive",
    "archive_disk",
    "library_payload",
    "trusted_payload",
    "search_payload",
}
Duration = Annotated[float, Field(gt=0)]
Size = Annotated[int, Field(gt=0)]


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Record(Strict):
    suite: Literal[2]
    revision: str = Field(pattern="^[0-9a-f]{40}$")
    run: str = Field(pattern="^[1-9][0-9]*-[1-9][0-9]*$")
    system: Literal["Darwin", "Linux"]
    python: str = Field(pattern=r"^3\.1[34]\.\d+$")
    machine: str = Field(pattern="^[a-zA-Z0-9_-]{1,32}$")
    tree: str
    timings: dict[str, Annotated[list[Duration], Field(min_length=30)]]
    phases: dict[str, Duration]
    sizes: dict[str, Size]


class Policy(Strict):
    suite: Literal[2]
    review: str | None = Field(
        pattern=r"^https://github\.com/HendrikReh/BundleWalker/pull/[1-9][0-9]*$"
    )
    p95_ms: dict[str, Duration]
    maximum_bytes: dict[str, Size]


def verify_installation(revision: str) -> None:
    """A matching version or checkout alone cannot identify an installed candidate."""
    package = Path(bundlewalker.__file__).resolve().parent
    if (
        not package.is_relative_to(Path(sys.prefix).resolve())
        or not (package / COMMIT_FILE).is_file()
        or read_commit(package) != Commit(revision, False)
    ):
        raise ValueError("expected an installed candidate built from the clean checkout revision")


def policy() -> Policy:
    settings = Policy.model_validate_json(
        Path(__file__).with_name("qualification-policy.json").read_bytes()
    )
    if settings.p95_ms.keys() != TIMINGS - {"reader"} or settings.maximum_bytes.keys() != {
        "cache",
        "idle_rss",
        "transaction_rss",
    }:
        raise ValueError("incomplete policy")
    return settings


def parse(rows: list[dict[str, Any]], revision: str, run: str) -> list[Record]:
    records = [Record.model_validate(row) for row in rows]
    for row in records:
        if (
            row.revision != revision
            or row.run != run
            or row.tree != SUITE_V1_TREE_SHA256["probe"]
            or row.timings.keys() != TIMINGS
            or row.phases.keys() != PHASES
            or row.sizes.keys() != SIZES
        ):
            raise ValueError("unexpected evidence")
    return records


def stats(values: list[float]) -> dict[str, float]:
    return {
        "n": len(values),
        "median_ms": median(values),
        "p95_ms": sorted(values)[math.ceil(0.95 * len(values)) - 1],
    }


def evaluate(rows: list[dict[str, Any]], revision: str, run: str, limits: Policy) -> list[str]:
    reasons = [] if limits.review else ["unreviewed policy"]
    records = parse(rows, revision, run)
    if (
        len(records) != 4
        or {(r.system, r.python.rsplit(".", 1)[0]) for r in records} != ENVIRONMENTS
    ):
        reasons.append("incomplete matrix")
    for row in records:
        label = f"{row.system} {row.python}"
        reasons.extend(
            f"{label} {key}"
            for key, ms in limits.p95_ms.items()
            if stats(row.timings[key])["p95_ms"] > ms
        )
        reasons.extend(
            f"{label} {key}" for key, size in limits.maximum_bytes.items() if row.sizes[key] > size
        )
    return reasons


def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("duplicate key")
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    try:
        paths = sorted(args.directory.glob("*.json"))
        if any(p.is_symlink() or not p.is_file() or p.stat().st_size > 100_000 for p in paths):
            raise ValueError("unexpected input")
        rows = [json.loads(p.read_bytes(), object_pairs_hook=unique) for p in paths]
        reasons = evaluate(rows, args.revision, args.run, policy())
        for record in parse(rows, args.revision, args.run):
            print(
                record.system,
                record.python,
                json.dumps({k: stats(v) for k, v in record.timings.items()}),
            )
    except (OSError, ValueError, RecursionError):
        print("Invalid qualification evidence or policy")
        return 1
    print(json.dumps({"blocked": reasons}))
    return int(bool(reasons))


if __name__ == "__main__":
    raise SystemExit(main())
