# Suite 2 performance policy review

On 2026-12-30 the maintainer explicitly approved retaining all eight
[suite 2 thresholds](../../../benchmarks/qualification-policy.json) on
[PR #173](https://github.com/HendrikReh/BundleWalker/pull/173). The decision
covers the five timing limits and three memory limits reviewed at
[`9311683`](https://github.com/HendrikReh/BundleWalker/commit/9311683a42d9ce5b70f99055c5500dcacf4aa167).
The maintainer gave approval in the project session after reviewing the
calibration evidence.

The decision applies only to the thresholds. Run [fresh qualification](../qualification.md#calibration-and-decision)
and ordinary CI on the same revision containing the approval. Keep the existing
capacity claim. Merge, tagging and publication require separate decisions.

## Evidence and variability

Each row below gives the **largest runner p95** in milliseconds for each
operation. Each runner contributed 30 warm observations per operation, with
one untimed prime. The p95 is observation 29 in sorted order. No observations
were dropped and no samples were pooled across machines or revisions.

| Revision and run | Search | Page open | Trusted MCP | Library | Lint |
| --- | ---: | ---: | ---: | ---: | ---: |
| [1641983](https://github.com/HendrikReh/BundleWalker/actions/runs/52775481848) | 203.3 | 16.2 | 143.8 | 344 | 2,796.0 |
| [9d2d8fc](https://github.com/HendrikReh/BundleWalker/actions/runs/52776870073) | **256.8** | 19.2 | 208.2 | 352 | 2,699.6 |
| [5132923](https://github.com/HendrikReh/BundleWalker/actions/runs/52778840403) | 179.0 | 19.5 | 191.4 | 398 | 2,646.0 |

The second run missed the search limit on macOS with Python 3.13. Its median
was 145.7 ms and the two slowest samples were 256.826 and 307.182 ms.
The third revision removed a duplicate single-word scan and kept both
revision checks. Different runner loads can also affect the difference.
At 30 samples the p95 allows one slower operation. It gives limited evidence
about the extreme tail. Treat the runs as regression checks on a fixed workload.

The 10,000-document probe used approximately 122.7 MiB on Linux and
122.1 MiB on macOS for the measured workspace. Runners used Ubuntu 24.04
x86_64 image 20261129.29.1 with Python 3.13.14 and 3.14.6, and macOS 15
arm64 image 20261215.0602.1 with Python 3.13.17 and 3.14.11. The workflow
used uv 0.11.28 and Node 22.22.3. These three historical runs did not sample
host load or available disk space. The measurement job now logs the logical
CPU count, one-minute load average, filesystem allocation unit and available
bytes on the temporary volume at both boundaries of each exercise. Use the
job logs alongside the matrix. Load includes other work and is not a direct
measure of CPU utilization or storage latency.

## Approved limits and rationale

| Check | Limit | Reason to retain it |
| --- | ---: | --- |
| Warm search | 250 ms | Keeps a submitted search within a quarter second. The earlier miss identified unnecessary string work. Keep this sensitivity even on slower runners. |
| Page open | 100 ms | A narrow lookup verifies one page. This tighter budget catches regressions toward full discovery and leaves time for client rendering. |
| Trusted MCP | 500 ms | Includes stdio transport, evidence fan-out and decoding. Several reads can occur in a single agent step. A half-second cap limits their cumulative cost. |
| Library reload | 500 ms | Covers navigation, 100 visible summaries and keyboard focus. The highest p95 used 80% of this allowance. Keep cold bootstrap and deferred counts visible separately. |
| Deterministic lint | 5,000 ms | A full scan validates every page and its references. Five seconds allows slower filesystems while keeping a synchronous check usable. It does not bound browser Health rendering. |
| Derived cache | At most 256 MiB | Matches the process budget across caches. Peak sampled accounting was 139.1 MiB. Check actual process memory independently. |
| Idle server | Below 512 MiB | Preserves a bounded resident footprint for an open desktop workspace. The largest observation was 404.3 MiB. |
| Transaction process | Below 1 GiB | Preparation temporarily holds multiple views of a 100 MiB wiki and validates the whole proposal. Observed peak was 700.1 MiB. Enforcing the ceiling catches retained copies. |

## Instrumented repeat

[Run 52782783022](https://github.com/HendrikReh/BundleWalker/actions/runs/52782783022)
on `a999ce7` repeated the four environments before the cold-path changes.
The runner images, tool versions and CPU architectures matched the earlier
runs. These are boundary samples, so they cannot rule out interference within
an exercise. All four temporary volumes reported 4,096-byte allocation units.

| Runner | Logical CPUs | One-minute load range | Minimum free GiB, rounded | Library p95 ms | Lint p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ubuntu 3.13 | 4 | 0.8–1.2 | 83 | 253 | 1,638.7 |
| Ubuntu 3.14 | 4 | 0.6–1.0 | 86 | 256 | 1,537.0 |
| macOS 3.13 | 3 | 8.1–55.1 | 42 | 374 | 2,114.0 |
| macOS 3.14 | 3 | 6.3–51.1 | 42 | 274 | 2,430.8 |

The highest p95 across runners was 140.2 ms for search, 17.5 ms for page
open and 145.4 ms for trusted MCP. The largest cache, idle and transaction
observations were 139.1, 402.3 and 699.1 MiB respectively. All numeric limits
held. The high initial macOS load warrants retaining every observation and
measuring on both systems again after review. Do not extrapolate a margin
of safety to other storage devices or concurrent workloads.

## Decision boundary

Cold starts, edit preparation, and event-loop delays remain diagnostics. On
5132923 the first Library rows took 349–1,031 ms and counts took another
1,879–3,540 ms. The longest single browser edit preparation took 52.2 seconds.
A warm pass cannot establish cold latency or a larger supported capacity.
Keep the published 5,000-document envelope until the separate capacity review.
