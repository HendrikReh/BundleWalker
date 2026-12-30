# Workspace interaction baseline, 30 December 2026

This is a local engineering comparison for M1. The
[reviewed capacity evidence](../../performance-and-capacity.md#reviewed-envelope)
remains unchanged. The 10,000-document profile is experimental.

## What was measured

The application came from Git revision `578e9a4c453cd55f5eac233d9812152d78150021`
on macOS arm64 with CPython 3.13.5. The initial measurements preceded application
changes. For the repeat series, each fresh process loaded the same original source
from a Git archive with the new [interaction probe](../../../benchmarks/interactions.py).
The local offline test suite was running concurrently. Timings include machine load.
Use these numbers to locate expensive work, and repeat on an idle reference machine
before setting a performance threshold.

Each profile ran five times in a fresh temporary workspace. Smoke starts with 50
documents and approximately 0.5 MiB of wiki content. Large starts with 5,000
documents and approximately 50 MiB. The operations within each run are sequential.
The table reports median and nearest-rank p95 in milliseconds. With five samples
p95 is the slowest sample. A new latency gate needs at least 30 timed samples.

| Operation | Smoke median | Smoke p95 | Large median | Large p95 | Response bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Startup | 464.49 | 840.49 | 286.24 | 1,232.74 | 212 |
| Cold search | 84.89 | 138.15 | 2,463.55 | 13,523.11 | 249 |
| Warm search | 10.14 | 24.05 | 1,995.55 | 15,565.44 | 249 |
| One edit | 9.43 | 59.03 | 1,420.16 | 8,661.62 | 239 |
| Ten edits | 14.30 | 61.81 | 973.98 | 6,473.48 | 2,350 |
| After apply | 16.56 | 25.26 | 888.42 | 12,267.37 | 259 |
| Deep evidence | 43.70 | 117.81 | 1,035.19 | 9,919.50 | 1,989 |
| Branching evidence | 24.01 | 137.10 | 1,382.29 | 11,940.91 | 4,322 |

Each in-process operation made exactly one repository scan in every sample, counting
both `scan` and `scan_readable`. The startup subprocess was outside that counter.
Response sizes count UTF-8 bytes from the result model's JSON representation, or
captured standard output for startup. They exclude transport headers.

| Workspace state | Smoke disk bytes | Large disk bytes | Smoke peak RSS bytes | Large peak RSS bytes |
| --- | ---: | ---: | ---: | ---: |
| Cold search | 667,648 | 63,963,136 | 77,889,536 | 243,761,152 |
| Warm search | 667,648 | 63,963,136 | 77,922,304 | 243,761,152 |
| One edit | 667,648 | 63,963,136 | 77,938,688 | 243,761,152 |
| Ten edits | 667,648 | 63,963,136 | 77,987,840 | 243,761,152 |
| After apply | 684,032 | 64,069,632 | 79,806,464 | 336,560,128 |
| Deep evidence | 765,952 | 64,151,552 | 80,183,296 | 336,691,200 |
| Branching evidence | 765,952 | 64,151,552 | 80,347,136 | 336,691,200 |

Disk usage counts allocated blocks once per inode across the workspace after each
operation. RSS is the largest process high-water mark observed through the named
stage across the five runs. It includes setup and earlier operations in the parent
process. It excludes the separate startup process.

## Initial observations before application edits

These single runs used the same sequence with startup measured separately.
The smoke startup took 931.30 ms and produced 212 bytes. As in the repeat series,
each operation below scanned once. In particular, even the warm search still
traversed the repository. The parser cache alone leaves that cost in place.

| Operation | Smoke ms | Large ms |
| --- | ---: | ---: |
| Cold search | 11.96 | 1,314.20 |
| Warm search | 7.11 | 810.10 |
| One edit | 7.47 | 789.91 |
| Ten edits | 8.81 | 851.48 |
| After apply | 10.63 | 955.25 |
| Deep evidence | 26.57 | 853.24 |
| Branching evidence | 15.98 | 824.13 |

## How to reproduce

Run from the repository root with the locked development environment. The commands
measure the source currently imported by Python. To compare with the baseline, use
the revision above with the probe copied into its `benchmarks/` directory.
The JSON revision identifies Git HEAD. Record any local edits separately.

```bash
mkdir -p benchmark-results/m1
for profile in smoke large
do
  for sample in 1 2 3 4 5
  do
    uv run --locked python -m benchmarks.interactions --profile "$profile" > "benchmark-results/m1/$profile-$sample.json"
  done
done
```

- **Startup** times a fresh Python process running `bundlewalker workspace status`
  through process exit. Fixture generation is outside the timer.
- **Cold and warm search** use the same query. Only the first search clears the
  parsed-document cache. The operating system's file cache is left alone.
- **External edits** append a distinct marker to one page and then to ten pages.
  Each search must return exactly the edited IDs.
- **After apply** searches for the new content after an offline ingestion and
  accepted transaction replace the wiki directory.
- **Evidence** adds 20 topics and verifies them and their shared Source. The reader
  must return one 12-page path and then eight paths sharing the same Source.

The in-process timer covers the application call including event loop creation.
Edits, preparation, apply, graph setup, result serialization and disk accounting
are outside that timer. The [smoke test](../../../tests/benchmarks/test_interactions.py)
checks correctness, nonempty measurements and at most one scan per operation.
It runs without provider access and has no wall-clock threshold.

## First usable Library results

The initial browser run measured **77 ms** and **809 encoded API body bytes** in
Chromium with Node 22.22.3 and the original packaged web assets. This was one
observation on the separate small browser fixture. It does not characterize the
5,000-document workspace. The [Playwright check](../../../frontend/e2e/launch-and-browse.spec.ts)
samples the navigation clock after the Library heading has focus and the Agents
link is visible. This includes driver overhead. The byte count sums completed
`/api/` responses and excludes scripts, fonts and other static assets.

```bash
uv run --locked python scripts/run_web_smoke.py -- npm --prefix frontend run test:e2e -- --grep 'exchanges the bootstrap'
```
