# Candidate qualification

The [capacity guide](../performance-and-capacity.md#reviewed-envelope) states the
current supported workload. The [0.12.0 readiness review](evidence/2026-12-30-0.12.0-readiness.md)
links the four hosted rows, acceptance results and remaining release decisions.
The [December rehearsal](evidence/2026-12-30-m7.md)
records the limits of the local results. Keep the four frozen suite 1 artifacts,
their report and their provenance intact.

## Running suite 2

Use the [Candidate qualification workflow](../../.github/workflows/qualification.yml)
on one clean candidate revision. Pushes to `release/**` branches run the same workflow as manual dispatch.
It has read access and no publication step. It installs the locked, non-editable package and runs the
packaged UI in Chromium. Each matrix job starts a separate process for each
of three exercises. The summary job runs all twelve functional cases, even
when a timing target fails. Pull requests run deterministic contract, reference
and benchmark correctness tests without timing thresholds.

Reproduce one row from a clean checkout using the
[development prerequisites](../../CONTRIBUTING.md#development-setup). Use the
actual workflow run ID and attempt when replaying its checks. For an offline
local rehearsal use `--run local` with the acceptance runner. A local run
cannot qualify a release.

```bash
uv sync --locked --no-editable --reinstall-package bundlewalker
source .venv/bin/activate
npm --prefix frontend ci
(cd frontend && npx playwright install chromium)
revision=$(git rev-parse HEAD)
attempt="${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
python -m benchmarks.collect --revision "$revision" --run "$attempt" benchmark-results/row.json
```

The collector and acceptance runner check the installed package's embedded
commit and require the same clean checkout before and after each run. Reinstall after switching commits even when
the version stays the same. A missing, dirty or mismatched package revision
invalidates the run.

Download only that attempt's four JSON files into an empty directory.
Use the same checkout and environment to rerun the gates.

```bash
python -m benchmarks.qualification benchmark-results/matrix --revision "$revision" --run "$attempt"
python -m scripts.acceptance benchmark-results/matrix --run "$attempt"
```

The [acceptance runner](../../scripts/acceptance.py) maps A01–A09 to exact
offline pytest selections and rejects failed, skipped or empty selections.
A01 includes concurrent edits to originals and malformed citations. A02
checks for evidence changes during model reads and staging. A08 discards
a stale historical review and compares live wiki and original bytes.
A09 sets `BUNDLEWALKER_CACHE_MIB=0` and explicitly exercises eviction as well.
A10 checks the entire matrix. A11 exercises the packaged UI and accessibility,
including an owner edit while the Apply confirmation is open. A12 runs the [executable reference](../interface-reference.md) and
the guide's fixed offline commands, then verifies published claims against the frozen evidence. The runner reports only counts, exit
codes, environment and source identity. Keep temporary output, private paths,
session URLs and provider data out of retained evidence. Live evaluations
require separate permission.

## Measurement boundaries

All three exercises verify the frozen suite 1 `probe` tree before changes.
Its 10,000 synthetic documents occupy 100 MiB of Markdown. The suite 1
ingestion input is 100,000 characters. Suite 2 tests maintenance of an
existing bundle and uses no live provider. Startup of the interpreter,
dependency installation, fixture generation, priming and traversal fixture
construction are outside warm timings.

| Exercise | Timed work | Additional observations |
| --- | --- | --- |
| [Snapshot](../../benchmarks/snapshots.py) | Warm search, page open and in-process reader after one priming cycle | Cold search, first open, one and ten edits, directory swap, contention and cache disabled |
| [Installed processes](../../benchmarks/maintenance.py) | Trusted stdio call through result decoding and deterministic lint, one untimed prime each | Twelve-page evidence chain, eight-way fan-out, prepare a title edit, apply by ID and read the changed page |
| [Packaged cockpit](../../benchmarks/cockpit.py) | Reload until 100 rows appear and the Library heading has focus, after a separately timed first visit | Load more, search, evidence, connections, prepare and discard, Health, narrow-screen original verification, private ZIP and two-workspace search |

The evidence graph adds 20 Topics to the base fixture. The browser also
uses a synthetic attachment and a companion workspace. A complete run
must observe a single Health request, zero managed Explorer snapshots and
a ZIP free of private workspace files. The first visit is a separate
diagnostic because it includes bootstrap. Each visit waits separately for the
full workspace counts before starting another navigation. The browser reports
that additional wait as `inventory_wait_ms`. Each measurement job logs the first
wait followed by the 30 reload waits, alongside the snapshot probe's maximum
event-loop delay in `max_loop_lag_ms`. These diagnostics are separate from the
timing gates. `server_ms` records roster, full status and edit preparation
calls and the Health computation.

For each warm reload, `library_ms` records response completion for minimal
workspace status and the roster, the first 100 rows and heading focus, all
relative to that navigation. `render_ms` measures roster completion to rows.
`assertion_ms` estimates the interval from both DOM milestones through the
readiness assertions and diagnostic readback. The browser observes DOM changes
and focus before Playwright checks the accessible item count and focused
heading. The gate measures the full reload through both assertions, including
the wait for the observations. Readback follows the timed interval.

`after_response_ms` records the remaining interval
from the last observed API completion to the edit or Health readiness check,
when available. It includes client rendering, scheduling and assertion polling.
Server and browser intervals can overlap. Reloads include navigation,
requests, rendering and the Playwright readiness check. The in-process reader
is diagnostic. The trusted target applies to the installed MCP transport.

Record milliseconds and bytes. Use the full 30 observations for each
distribution. The median averages the middle pair for even counts. The p95
is sorted observation `ceil(0.95 × n)`, counting from one. Single phases have
one sample each and no percentile claim. Capture the server's resident bytes
with `ps` after the last ready Library, peak process RSS for the three
exercises, workspace and ZIP disk allocation, ZIP length, observed cache
accounting and search, trusted and Library payload sizes. Process peaks include
setup and exclude separately launched processes. Cache accounting is sampled
at operation boundaries. Unit tests enforce the process-wide budget.

## Calibration and decision

See the [comparison of repeated runs and rationale for each limit](evidence/2026-12-30-suite-2-calibration.md).

The [policy](../../benchmarks/qualification-policy.json) records the eight limits
approved for [PR #173](https://github.com/HendrikReh/BundleWalker/pull/173).
A null review always blocks qualification. For any proposed change to the
limits, compare repeated complete runs on reproducible hosts, record
runner image, architecture, tool versions, storage, load, variability and
reasoning for each threshold in a maintainer-reviewed change. Set the
review field to that review's pull request URL, then collect a fresh matrix.
The gate checks the reference's form. Maintainers verify its approval,
scope and match to the candidate.

Use one workflow attempt covering macOS and Linux, each with Python 3.13
and 3.14. Retain every sample, including slow observations. A failed
exercise, a missing or duplicate row, a mismatched revision, fixture or
attempt, incomplete measurements or a failed limit blocks qualification.
Investigate and retain the original result. For infrastructure failures
record the cause and rerun **all** jobs together. For code changes select
a fresh revision. Never substitute individual cells from other attempts.

Require green ordinary CI, all twelve acceptance records and the full
reviewed matrix on the same revision before promoting the new envelope.
Archive artifacts and reviewed conclusions before the workflow's 30-day
retention expires. Update capacity text and its provenance tests together.
Follow the [release procedure](releases.md) for publication and the
[compatibility procedure](../workspace-compatibility.md#rehearse-a-downgrade-before-the-first-write)
before rollback.
