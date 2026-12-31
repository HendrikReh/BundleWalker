# Performance and Capacity

This guide presents reviewed benchmark evidence, not a universal machine guarantee. Use it to
understand the measured local envelope and the limits around that evidence.

## Reviewed envelope

Status: reviewed evidence.

BundleWalker is a public beta for technical solo users. The reviewed, reproducible evidence
establishes one conservative envelope for the local CLI and workspace-bound MCP server.

Supported capacity is 5,000 knowledge documents, approximately 50 MiB of wiki content, and a 100,000-character ingestion source.

This statement is limited to the deterministic synthetic workload, the scenarios below, and the
four reference environments. It is not a universal hardware SLA or a promise for every
filesystem, machine, workspace shape, source, or model provider.

**How to use these numbers.** Keep planned work within the supported profile, monitor free space,
and benchmark your own environment before relying on its behavior. Use the [user guide](user-guide.md)
for product workflows, the [workspace compatibility policy](workspace-compatibility.md) for
backup and portability decisions, and the [support policy](../SUPPORT.md) when reporting a problem.

## Reviewed provenance

The evidence was measured from [source commit
`cf517815bdd7855cd42ba80ff31d56fbf959080a`](https://github.com/HendrikReh/BundleWalker/commit/cf517815bdd7855cd42ba80ff31d56fbf959080a)
in [GitHub Actions run 49741962883](https://github.com/HendrikReh/BundleWalker/actions/runs/49741962883).
The immutable records and [deterministic rendered report](../benchmarks/evidence/report.md) are
committed with this repository:

- [Linux, Python 3.13 evidence](../benchmarks/evidence/suite-1-cf517815bdd7855cd42ba80ff31d56fbf959080a-Linux-py3.13-49741962883.json)
- [Linux, Python 3.14 evidence](../benchmarks/evidence/suite-1-cf517815bdd7855cd42ba80ff31d56fbf959080a-Linux-py3.14-49741962883.json)
- [macOS, Python 3.13 evidence](../benchmarks/evidence/suite-1-cf517815bdd7855cd42ba80ff31d56fbf959080a-macOS-py3.13-49741962883.json)
- [macOS, Python 3.14 evidence](../benchmarks/evidence/suite-1-cf517815bdd7855cd42ba80ff31d56fbf959080a-macOS-py3.14-49741962883.json)

The four reference environments were:

- Darwin 24.6.0, CPython 3.13.17, arm64, apfs (runner macos15)
- Darwin 24.6.0, CPython 3.14.10, arm64, apfs (runner macos15)
- Linux 7.0.0-1020-azure, CPython 3.13.14, x86_64, ext2/ext3 (runner ubuntu24)
- Linux 7.0.0-1020-azure, CPython 3.14.6, x86_64, ext2/ext3 (runner ubuntu24)

Each record also retains the runner CPU and memory inventory, generated tree digest, complete
samples, and checkpoint observations. The complete matrix meets every Large target: in each of the
four environments, every Large scenario's median is within its target. The overall report
disposition is `target_missed` because, on Linux with Python 3.13, the four read-only Probe
scenarios (status, listing, and both searches) have medians of 2.1 to 2.4 seconds against their
2-second target. That result is the measured boundary above Large, not a failure of its completed,
passing lower profile. Probe is unsupported boundary evidence.

## Observed disk behavior

The largest Large transaction checkpoint observed across the matrix was 64,409,600 bytes. That
is an observation of this workload, not a reservation calculation or a guarantee that a write will
fit on another workspace. `bundlewalker doctor` retains its conservative 1-GiB free-space advisory:
it warns below that threshold and cannot determine whether any particular ingestion, backup, or
transaction will fit.

## What is measured

The benchmark harness generates deterministic synthetic workspaces from fixed profiles and seeds.
It measures these twelve local scenarios:

### Scenario inventory

1. Workspace initialization (`initialize`).
2. Workspace status (`status`).
3. First-page concept listing (`list_concepts`).
4. End-of-order concept reading (`read_concept`).
5. Lexical present-result search (`search_present`).
6. Lexical absent-result search (`search_absent`).
7. Deterministic lint (`lint`).
8. MCP startup and discovery (`mcp_startup`).
9. Ingestion preparation (`prepare_ingestion`).
10. Review commit (`commit`).
11. Prepared-review recovery (`recover_prepared`).
12. Swapping-boundary recovery (`recover_swapping`).

Correctness, cleanup, and durable transaction state are checked for every scenario. Ingestion
preparation uses a deterministic runner, and the recovery scenarios cover both a prepared review
and an interrupted commit at the swapping boundary.

### Timing boundary

For ordinary scenarios, fixture generation and preparation are excluded from timing; controller
workspace copying is excluded from timing; and ordinary Python worker startup is excluded from
timing. The ordinary scenario timers bracket only the specified production call. Setup and
correctness checks happen outside those timers.

MCP startup is exceptional: its timer includes process launch and protocol initialization through
sorted tool discovery. The clean shutdown happens after the timer stops and is outside the
measurement.

These measurements deliberately exercise local production behavior. They do not measure a model
call, a network connection, or a provider service. In particular, remote model-provider latency is excluded because BundleWalker does not control it.

## Profiles

| Profile | Knowledge documents | Approximate wiki content | Ingestion source |
| --- | ---: | ---: | ---: |
| Smoke | 50 | 0.5 MiB | 10,000 Unicode characters |
| Small | 250 | 2.5 MiB | 25,000 Unicode characters |
| Medium | 1,000 | 10 MiB | 50,000 Unicode characters |
| Large | 5,000 | 50 MiB | 100,000 Unicode characters |
| Probe | 10,000 | 100 MiB | 100,000 Unicode characters |

Approximate wiki content is the total byte size of regular files in the configured wiki directory
after generation; each evidence record retains the exact bytes, document count, parameters, and
tree digest. Large and Probe both use 100,000 Unicode characters because that is the existing
public workspace limit; this evidence does not raise it. Smoke is a correctness profile and Probe
is exploratory, not a promise of successful operation at that size.

## Platforms and exclusions

macOS and Linux are the official supported platforms for the evidence workflow on Python 3.13 and
3.14. Windows is not supported and is not part of this envelope. The evidence does not
cover hosted operation, remote MCP transport, multi-user synchronization, a web UI, embeddings,
vector databases, additional source formats, automatic Git operations, or remote-model behavior.

## Privacy

The harness uses synthetic content and allowlisted metadata only. It does not collect workspace
content, credentials, environment-variable names or values, or unrelated host and filesystem
details. Publishing locally collected evidence remains an explicit maintainer decision.

## Local interaction measurements

The [December interaction baseline](maintainers/evidence/2026-12-30-interaction-baseline.md)
records startup, repeated searches, external edits, reads after apply, evidence traversal
and the first usable Library results. It includes a separate offline probe for comparing
changes during development. The [M2 evidence comparison](maintainers/evidence/2026-12-30-m2-evidence-reads.md)
records paired local measurements and review scan counts. The [M4 snapshot comparison](maintainers/evidence/2026-12-30-m4-snapshots.md)
covers search with and without caching, trusted reads, external edits, directory
replacement and overlapping reads on both supported systems. The
[M5 browser rehearsal](maintainers/evidence/2026-12-30-m5-cockpit.md) measures
production browser journeys, response sizes and temporary storage on a synthetic
10,000-document fixture with additional evidence pages. The reviewed capacity
and its measurement protocol remain unchanged.

The [M7 local record](maintainers/evidence/2026-12-30-m7.md) separates
development measurements from [suite 2 qualification](maintainers/qualification.md).
The 10,000-document profile remains experimental.

## Reproduction

`benchmarks` is a maintainer and developer harness available from a repository checkout. It is
intentionally absent from installed wheels and source distributions, and it is not a user-facing
BundleWalker command.

Run the correctness-only Smoke path without timing assertions:

```text
uv run python -m benchmarks run --profiles smoke --correctness-only \
  --output benchmark-results/smoke.json
```

Run the full local sequence:

```text
uv run python -m benchmarks run \
  --profiles smoke,small,medium,large,probe \
  --output benchmark-results/local.json
```

Inspect generated local evidence before sharing it. It is useful for development, but it neither
changes the reviewed envelope nor substitutes for a complete reviewed cross-platform matrix.
