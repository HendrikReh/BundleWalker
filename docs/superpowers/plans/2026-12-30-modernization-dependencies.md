# Modernization dependency graph

[Roadmap](2026-12-30-modernization.md) · [Architecture](../specs/2026-12-30-modernization-design.md)

This 30 December 2026 snapshot was assembled from the local Beads records labelled
`modernization`. Beads owns live status and scheduling. The graph contains 7 epics,
36 tasks, 52 blocking edges and 36 parent relationships.
Read arrows from prerequisite to dependent. A solid overview arrow means the whole
prerequisite epic must close. The dotted arrow marks a handoff partway through M3.

```mermaid
flowchart LR
    M1["M1 · Fixes and baseline"]
    M2["M2 · Evidence and revisions"]
    M3["M3 · Capabilities and approval"]
    M4["M4 · Snapshots and retrieval"]
    M5["M5 · Browser and exchange"]
    M6["M6 · Service boundaries"]
    M7["M7 · Qualification"]
    M1 --> M2
    M1 --> M3
    M2 --> M4
    M4 --> M5
    M3 --> M6
    M5 --> M6
    M6 --> M7
    M2 -. "M2.6 required for M3.3" .-> M3
```

Each table groups the children of one epic. Each child inherits the epic's entry
conditions. The last column lists **additional direct blockers** in Beads, including
cross-epic dependencies. A dash means no additional blocker. The short task number
is stable within this plan. Use the full ID for `bd show`.

## M1 · Repair review and retrieval behavior and establish baselines

**BundleWalker-25s** has no prerequisite epic.

| Key | Beads ID | Work | Direct blockers |
| --- | --- | --- | --- |
| M1.1 | `BundleWalker-25s.1` | Show stale reviews and disable Apply | — |
| M1.2 | `BundleWalker-25s.2` | Preserve current-only search when expanding or filtering | — |
| M1.3 | `BundleWalker-25s.3` | Preserve missing final newlines in source comparisons | — |
| M1.4 | `BundleWalker-25s.4` | Bind model read history to document revisions | — |
| M1.5 | `BundleWalker-25s.5` | Label maintenance proposals without guessing legacy intent | — |
| M1.6 | `BundleWalker-25s.6` | Measure the baseline before changing retrieval | — |

## M2 · Share evidence decisions and bind verification to supporting revisions

**BundleWalker-qaa** requires M1.

| Key | Beads ID | Work | Direct blockers |
| --- | --- | --- | --- |
| M2.1 | `BundleWalker-qaa.1` | Implement the shared evidence evaluator | M1.4 |
| M2.2 | `BundleWalker-qaa.2` | Record and recheck supporting revisions at verification | M2.1 |
| M2.3 | `BundleWalker-qaa.3` | Track passage coverage in model reads | M1.4 |
| M2.4 | `BundleWalker-qaa.4` | Use one policy for discovery, reads and answers | M1.2, M2.2, M2.3 |
| M2.5 | `BundleWalker-qaa.5` | Version review operations and preserve pending records | M1.5 |
| M2.6 | `BundleWalker-qaa.6` | Recheck eligibility at the review decision | M2.4, M2.5 |

## M3 · Separate MCP capabilities, provider consent and owner approval

**BundleWalker-5ng** requires M1.

| Key | Beads ID | Work | Direct blockers |
| --- | --- | --- | --- |
| M3.1 | `BundleWalker-5ng.1` | Define explicit MCP modes and capability checks | — |
| M3.2 | `BundleWalker-5ng.2` | Enforce provider choice, disclosure and run budgets | M3.1 |
| M3.3 | `BundleWalker-5ng.3` | Hand agent decisions to the owner | M1.1, M2.6, M3.1 |
| M3.4 | `BundleWalker-5ng.4` | Add optional local audit history and retention controls | M3.1 |
| M3.5 | `BundleWalker-5ng.5` | Verify the compatibility release and migration notice | M3.2, M3.3, M3.4 |
| M3.6 | `BundleWalker-5ng.6` | Switch the unconfigured MCP launch to the offline reader | M3.5 |

## M4 · Share workspace snapshots and measure bounded retrieval

**BundleWalker-bvh** requires M2.

| Key | Beads ID | Work | Direct blockers |
| --- | --- | --- | --- |
| M4.1 | `BundleWalker-bvh.1` | Share immutable request snapshots across readers and workflows | M1.6, M2.4 |
| M4.2 | `BundleWalker-bvh.2` | Rank eligible concepts once and reuse relationship data | M4.1 |
| M4.3 | `BundleWalker-bvh.3` | Coordinate cache budgets, eviction and fallback | M4.1 |
| M4.4 | `BundleWalker-bvh.4` | Coordinate progress, cancellation and expensive work | M4.1 |
| M4.5 | `BundleWalker-bvh.5` | Measure large workloads and decide whether disk indexing is justified | M4.2, M4.3, M4.4 |

## M5 · Serve scalable browser queries and bounded workspace exchange

**BundleWalker-0hd** requires M4.

| Key | Beads ID | Work | Direct blockers |
| --- | --- | --- | --- |
| M5.1 | `BundleWalker-0hd.1` | Expose paginated Library queries bound to a workspace revision | M4.2 |
| M5.2 | `BundleWalker-0hd.2` | Move the Library and concept views to targeted reads | M5.1 |
| M5.3 | `BundleWalker-0hd.3` | Compute Health once per view and page the findings | M5.1 |
| M5.4 | `BundleWalker-0hd.4` | Bound cross-workspace search and large ZIP export | M4.4 |
| M5.5 | `BundleWalker-0hd.5` | Rehearse the full large-workspace cockpit | M5.2, M5.3, M5.4 |

## M6 · Complete the application service boundaries

**BundleWalker-3kx** requires M3 and M5.

| Key | Beads ID | Work | Direct blockers |
| --- | --- | --- | --- |
| M6.1 | `BundleWalker-3kx.1` | Extract review orchestration behind the existing facade | M2.5, M3.3 |
| M6.2 | `BundleWalker-3kx.2` | Isolate maintenance and source version workflows | M6.1 |
| M6.3 | `BundleWalker-3kx.3` | Isolate ingestion and model orchestration | M6.2 |
| M6.4 | `BundleWalker-3kx.4` | Finish workspace services and enforce module boundaries | M6.3 |

## M7 · Qualify capacity and publish executable contracts

**BundleWalker-cvz** requires M6.

| Key | Beads ID | Work | Direct blockers |
| --- | --- | --- | --- |
| M7.1 | `BundleWalker-cvz.1` | Generate interface references and execute guide examples | M6.4 |
| M7.2 | `BundleWalker-cvz.2` | Rehearse the twelve end-to-end acceptance scenarios | M7.1 |
| M7.3 | `BundleWalker-cvz.3` | Enforce calibrated performance gates and verify the capacity claim | M4.5, M5.5, M6.4 |
| M7.4 | `BundleWalker-cvz.4` | Consolidate the qualification record and release handoff | M7.2, M7.3 |

## Inspect the live graph

```bash
bd ready --label modernization --type task --plain
bd graph BundleWalker-25s --compact
bd dep cycles
bd list --label modernization --all --limit 0 --format '{{.IssueID}} {{.DependsOnID}} {{.Type}}'
```

The last command prints the dependent first. Reverse the pair for prerequisite-first
arrows and keep `parent-child` membership separate from `blocks`. A parent closes
only after its children and milestone evidence have been reviewed. The diagram
omits redundant cross-epic task arrows where the whole preceding epic is already
required. The tables retain them.
