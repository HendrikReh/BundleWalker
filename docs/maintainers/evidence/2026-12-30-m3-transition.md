# MCP compatibility rehearsal on 2026-12-30

**Local, unreleased wheel.** This rehearsal covers the first stage of the
[MCP transition](../../user-guide.md#explicit-mcp-roles). The source was
`578e9a4c453cd55f5eac233d9812152d78150021` plus the uncommitted M1, M2 and
M3 changes. The wheel still carries the development checkout's `0.11.0`
label. The published 0.11.0 lacks these new roles. The wheel SHA-256 was
`2687bce15da942660bc316065b58b149324cb0b6106790ce2ed66e38bbf863c0`.

## Installed package

The lifecycle rehearsal ran on macOS arm64 with Python 3.13.5 and locked
dependencies. All nine phases passed in 86.27 seconds including the owner handoff.
The original, restored and rollback workspaces had identical portable digests.
The archive retained its size and digest. The no-op upgrade created no backup.

The MCP Python SDK launched the installed server over local stdio in disposable
workspaces. The standard launch retained all eleven tools, including direct
apply and discard. The other launches matched the
[tool name fixture](../../../tests/fixtures/m3/mcp-modes.json).

| Launch arguments | Tools | Observed capability |
| --- | ---: | --- |
| `--read-only` | 3 | Offline reader |
| `--trusted` | 3 | Strict offline reader |
| `--prepare --allow-model test:offline` | 6 | Preparation with an explicit model |
| `--full-access --allow-model test:offline` | 9 | Also inspect pending state and request an owner decision |
| Same full access with workspace `[agent_policy]` | 3 | Workspace policy forced the offline reader |

Each explicit launch refused to apply or discard a real pending synthetic
review and rejected an ask without a model. Only full access without a
workspace restriction could request Apply. After a server restart, the
pending ID and full diff matched the originals. The installed owner CLI
showed that same diff and discarded the review by ID, leaving no pending
review. The rehearsal records this result in `mcp_handoff`.

No editor or live provider participated. The source suite also exercises inline
source and semantic permissions, stale and replaced IDs and pending resources.

To repeat from this checkout with cached dependencies, run the following
from the repository root in a disposable shell.

```bash
set -e
out="$(mktemp -d)"
uv build --offline --wheel --out-dir "$out/dist"
uv export --offline --locked --no-dev --no-emit-project -o "$out/runtime.txt" > /dev/null
uv venv --offline --python 3.13 "$out/venv"
uv pip install --offline --python "$out/venv/bin/python" --no-deps \
  -r "$out/runtime.txt" "$out/dist/bundlewalker-0.11.0-py3-none-any.whl"
export XDG_CONFIG_HOME="$out/config"
"$out/venv/bin/python" scripts/rehearse_production_lifecycle.py \
  --version 0.11.0 --run-root "$out/lifecycle" \
  --evidence-dir "$out/lifecycle/evidence" \
  --bundlewalker "$out/venv/bin/bundlewalker" \
  --bundlewalker-mcp "$out/venv/bin/bundlewalker-mcp" --check-mcp-transition
```

## Startup and MCP discovery

To compare with M1 under the same load, this run copied the M1 and M3 package
sources into separate temporary directories, using one locked Python environment.
Each of five pairs alternated which source ran first against the same 50-document
smoke fixture. Each sample started a new process. CLI timing covered
`bundlewalker workspace status`. The [MCP scenario](../../../benchmarks/scenarios/mcp_startup.py)
timed process launch through initialization and sorted tool discovery. A second
five-pair run measured CLI child user plus system CPU time separately.

| Measurement in milliseconds | M1 median | M1 maximum | M3 median | M3 maximum |
| --- | ---: | ---: | ---: | ---: |
| CLI elapsed | 1,335.11 | 3,753.22 | 2,040.57 | 2,909.67 |
| CLI CPU | 370.61 | 478.20 | 366.46 | 404.79 |
| MCP elapsed | 3,994.06 | 6,921.61 | 2,702.43 | 6,147.01 |

All ten MCP launches returned the same eleven names and kept stderr empty.
The sorted name digest was
`2e2e99142800f3c09fcc1d59e2c292114034c2650a78975158613028ef5c2d67`.
Both slowest MCP launches exceeded five seconds while the offline suite was
running. The CLI elapsed median rose while the CPU medians differed by about
four milliseconds. The machine was heavily loaded. Five samples cannot
establish a latency change or qualify a capacity target. The
[original M1 measurements](2026-12-30-interaction-baseline.md) used a different
run environment and measured CLI startup separately from discovery.

## Model budget calibration

The [offline query test](../../../tests/agents/test_query.py)
`test_long_read_and_output_retries_share_one_usage_report` read a synthetic
page in two windows, returned two invalid outputs, then returned a valid
answer. All three samples used five model requests and five tool calls,
including the three output attempts. Serialized message history totaled
491,713, 491,715 and 491,711 bytes respectively. Elapsed times including test
setup were 0.500, 0.247 and 0.246 seconds. These timings describe the local
fake model only. Its token counts cannot estimate provider charges.

The [run limits](../../user-guide.md#model-run-limits-and-usage) allow room for
additional reads and validation while bounding repeated context. The same test
module exercises smaller budgets to check termination before another request.
The limits bound application attempts and serialized messages. Provider transport
retries, latency and billing remain outside this measurement.

## Release boundary

This run provides local migration evidence only. Keep the legacy launch until a
maintainer records the published compatibility version and date, migration
instructions and the installed host configurations verified against that version
under the [release procedure](../releases.md#mcp-compatibility-release).
