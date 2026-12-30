# M4 workspace reads and search measurements

On 30 December 2026 the working tree for M4 included M1–M3 over
`578e9a4c453cd55f5eac233d9812152d78150021`. These local diagnostics use
synthetic, offline data. The [reviewed capacity](../../performance-and-capacity.md#reviewed-envelope)
remains 5,000 documents and approximately 50 MiB. The 10,000-document profile
is experimental. No live model or browser request is timed here.
The initial matrix preceded the strict directory check on the snapshot root.
The repeated series includes that check. Both used real directories.

## Decision

Keep a disposable in-memory index for unrestricted search. Reuse normalized
fields when membership is stable and parse only changed concepts. Check selected
files against the indexed IDs and digests before returning summaries. A changed
directory or membership can alter collision handling, so rediscover the pages.
With caching disabled or an unavailable index, use the direct scan.

A trusted read loads the requested page and follows its citations. It checks
deadlines, supporting revisions and managed originals each time. Ambiguous
layouts use regular discovery. Both paths compare workspace revisions before
and after reading. The [design](../../superpowers/specs/2026-12-30-m4-snapshots.md)
describes the cancellation and consistency boundaries.

Defer SQLite. The index removes the repeated document scan on stable trees.
A persistent index would still need to detect external edits and verify returned
bytes. These measurements do not establish that it would fix directory walks
or rebuilds after a swap. There is no new workspace state or backup format.

## What changed during development

The [M1 interaction baseline](2026-12-30-interaction-baseline.md) recorded a
5k warm search median of 1,995.55 ms on macOS and one scan on every search.
Its five samples used a different run and load. They provide context only.

On Linux with Python 3.13 and 10k documents, an early M4 warm search took
1,054.93 ms. A separate synchronous cProfile run took 2.882 s overall, including
2.544 s in `scan_readable`, 1.850 s in `parse_document` and 0.895 s in
`_relative_document_path`. Ranking took 0.218 s. The times overlap.
Reusing normalized fields reduced a subsequent warm sample to 82.38 ms.
Trusted reads still scanned every page and took 962.79 ms. Loading just the
visited graph reduced that sample to 74.75 ms in the matrix below.

## Search times in milliseconds

| OS and Python | Size | Cold | Warm | One edit | Ten edits | Swap | Disabled |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Linux 3.13.18 | 5k | 1383.15 | 73.19 | 62.29 | 63.33 | 731.66 | 1072.59 |
| Linux 3.13.18 | 10k | 2685.63 | 81.03 | 104.88 | 117.07 | 1178.79 | 1901.30 |
| Linux 3.14.11 | 5k | 1123.25 | 42.27 | 52.83 | 50.98 | 589.22 | 1018.77 |
| Linux 3.14.11 | 10k | 2119.79 | 79.76 | 80.46 | 91.65 | 1046.77 | 1802.81 |
| macOS 3.13.5 | 5k | 12957.77 | 324.10 | 463.92 | 584.36 | 10985.11 | 12131.76 |
| macOS 3.13.5 | 10k | 45907.83 | 917.04 | 628.65 | 663.90 | 18706.98 | 29601.62 |
| macOS 3.14.5 | 5k | 12250.05 | 208.39 | 208.33 | 307.24 | 3776.02 | 5502.51 |
| macOS 3.14.5 | 10k | 12028.91 | 261.95 | 260.02 | 218.15 | 12453.01 | 10684.25 |

A cold search starts with empty process caches after setup. Filesystem caches
can already be warm. The next search repeats the unique query. The harness
then appends distinct markers to one and ten pages and checks new queries
against the exact expected IDs. Swap replaces the directory with an edited copy
and tests a new marker. This isolates invalidation from transaction work.
The [interaction harness](../../../benchmarks/interactions.py) separately exercises
an actual apply. Disabled repeats the replacement query after the graph additions
and overlap measurement, with all caches cleared and bypassed.

Every warm, one-edit and ten-edit query made zero calls to `scan_readable`.
Cold, swap, overlapping rebuild and disabled queries each made one. Zero scans
still includes two metadata walks and reading the selected files.

## Reads and contention in milliseconds

| OS and Python | Size | Open | Trusted | Open during scan | Rebuild during open |
| --- | --- | ---: | ---: | ---: | ---: |
| Linux 3.13.18 | 5k | 9.99 | 48.55 | 51.29 | 889.57 |
| Linux 3.13.18 | 10k | 9.50 | 74.75 | 27.68 | 1849.60 |
| Linux 3.14.11 | 5k | 3.71 | 50.27 | 13.62 | 787.78 |
| Linux 3.14.11 | 10k | 13.40 | 60.37 | 16.57 | 1435.75 |
| macOS 3.13.5 | 5k | 6.01 | 125.95 | 15.20 | 8840.39 |
| macOS 3.13.5 | 10k | 15.78 | 365.00 | 15.00 | 18355.76 |
| macOS 3.14.5 | 5k | 7.27 | 182.90 | 4.65 | 5088.53 |
| macOS 3.14.5 | 10k | 10.76 | 156.49 | 40.10 | 9600.72 |

Open reads one synthesis. Trusted reads a verified root with eight branches
pointing to the same original. After graph creation changed membership, a search
rebuilt the index while a separate page open was scheduled 10 ms after the
search started. Lag measures the largest excess over a 10 ms event-loop timer
during that search. Scheduling can delay the start of the open itself.
The [admission tests](../../../tests/application/test_admission.py) separately
force overlap, cancellation and cross-workspace contention with synchronization
events.

## Retained memory, process high-water marks and workspace storage

| OS and Python | Size | Cache MiB | RSS through overlap MiB | Peak RSS MiB | Disk MiB | Max lag ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Linux 3.13.18 | 5k | 69.65 | 251.87 | 287.00 | 61.39 | 11.02 |
| Linux 3.13.18 | 10k | 139.12 | 438.08 | 494.57 | 122.66 | 101.94 |
| Linux 3.14.11 | 5k | 69.65 | 260.64 | 297.35 | 61.39 | 11.61 |
| Linux 3.14.11 | 10k | 139.12 | 446.85 | 504.58 | 122.66 | 72.65 |
| macOS 3.13.5 | 5k | 69.65 | 280.02 | 280.02 | 61.08 | 94.25 |
| macOS 3.13.5 | 10k | 139.12 | 490.89 | 490.89 | 122.06 | 782.92 |
| macOS 3.14.5 | 5k | 69.65 | 289.06 | 289.44 | 61.08 | 107.10 |
| macOS 3.14.5 | 10k | 139.12 | 499.50 | 499.50 | 122.06 | 174.39 |

Cache is the largest estimated cost observed after an operation, shared across
parsers, verification and search. All samples stayed below the 256 MiB budget.
RSS is the cumulative process high-water mark including setup through the
overlap and then through the disabled run. The latter can retain allocator
pages. Neither value measures steady-state idle memory or a large transaction.
Disk counts allocated blocks once per inode in the final working workspace,
excluding the old tree and fixture copy. UTF-8 JSON responses used
249 bytes for warm search, 2,291 for ten edits, 10,674–10,763 for open and
4,432 for trusted read.
These sizes exclude transport headers.

## Repeated warm reads in milliseconds

A second run added `--repeat-warm` to both commands below. Each process finished
the matrix, primed all three paths once on the final workspace, then alternated
unrestricted search, single-page open and trusted read in that order for 30
rounds. The search used the replacement marker. Each round checked the returned
IDs and the eight evidence paths. The table shows medians and nearest-rank p95
(the 29th of 30 sorted observations). The [raw timings](2026-12-30-m4-warm.json)
preserve collection order. No samples were removed.

| OS and Python | Size | Search median | Search p95 | Open median | Open p95 | Trusted median | Trusted p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Linux 3.13.18 | 5k | 38.22 | 51.55 | 4.42 | 7.79 | 32.71 | 44.76 |
| Linux 3.13.18 | 10k | 78.76 | 93.44 | 9.84 | 15.70 | 60.20 | 97.21 |
| Linux 3.14.11 | 5k | 46.47 | 67.98 | 6.04 | 11.13 | 37.33 | 49.68 |
| Linux 3.14.11 | 10k | 73.04 | 84.96 | 8.15 | 11.21 | 59.39 | 68.93 |
| macOS 3.13.5 | 5k | 166.91 | 398.12 | 9.15 | 62.96 | 175.50 | 439.10 |
| macOS 3.13.5 | 10k | 128.14 | 182.31 | 9.82 | 15.95 | 131.52 | 172.11 |
| macOS 3.14.5 | 5k | 71.66 | 145.30 | 5.39 | 20.05 | 57.78 | 126.82 |
| macOS 3.14.5 | 10k | 447.31 | 709.84 | 10.06 | 31.92 | 344.56 | 507.82 |

The warm series measures repeated access in one process on the same host.
Workload and host contention changed between the two runs. Keep these exploratory
observations separate from the release benchmarks.

## Interpretation and follow-up

Each cell in the initial matrix has one observation. Its median and nearest-rank
p95 would both be that observation. These numbers cannot qualify a latency gate. A loaded macOS
host ran local tests concurrently, with load averages often above 150. Linux
used isolated containers on the same host and a different filesystem. Avoid
drawing a platform comparison from the spread.

In the repeated series all open p95s stayed below 100 ms. Warm search p95
exceeded 250 ms on macOS with Python 3.13 at 5k and Python 3.14 at 10k.
The latter also missed the 500 ms trusted target at 507.82 ms. On macOS with
Python 3.13 the 5k search p95 was more than twice the 10k p95. That reversal
is a reason to repeat the series under controlled load. The initial 10k macOS
Python 3.13 run also recorded a 782.92 ms heartbeat delay. Beads issue `BundleWalker-lqa` tracks profiling and correction
before M7.3. Recheck the 100 ms open and 500 ms trusted targets alongside warm
search, idle memory and transaction peaks on controlled hosts. M7.3 requires
at least 30 timed samples per p95 gate, with one source revision across all
four environments.

## Reproduction

Run each command as a fresh process in a locked checkout. The default cache
budget is 256 MiB. Use the same suite-v1 fixture on each system.

```bash
uv sync --locked
uv run --locked python -m benchmarks.snapshots --profile large
uv run --locked python -m benchmarks.snapshots --profile probe
```

The [harness](../../../benchmarks/snapshots.py) can generate the workspace or
reuse an existing fixture with `--fixture PATH`. The recorded runs used private
copies of pre-generated fixtures. Both paths verify the tree digest before timing.
Creation, cloning, graph construction, external edits and directory renames are
outside the operation timers. The suite-v1 tree digests are
`9f99b5a5c5c7bdac10981e8889bb9ef69c25b63fc1cd424ea1030535bd869072` for 5k and
`fa6f7de49a3d3ebd2e032e5a421f4946465ec606d5d19c14523cc3257029d644` for 10k.

The host used arm64 macOS and the Python versions shown in the tables. Linux
used aarch64 `python:3.13-slim` and `python:3.14-slim` images with networking
disabled during measurement. Runtime requirements came from a locked
`uv export --no-dev --no-emit-project` with hashes checked at installation.
Source, dependencies and the fixture archive were mounted read-only. Each
container unpacked its archive to temporary storage and supplied the fixture
directory to the same harness.
