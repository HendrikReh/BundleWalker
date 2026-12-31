# BundleWalker modernization roadmap

**30 December 2026 · Seven independently releasable milestones · 36 implementation tasks**

[Accepted architecture](../specs/2026-12-30-modernization-design.md) ·
[Dependency graph and task IDs](2026-12-30-modernization-dependencies.md) ·
[Release procedure](../../maintainers/releases.md)

The first delivery corrects review behavior, search and revision tracking on the
existing product. Later deliveries change the trust model and measure larger workloads.
Beads owns live status, prerequisites and issue acceptance. This roadmap records
sequencing and exit criteria. It makes no release date or package version commitment.

## Delivery sequence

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

After M1, MCP permissions and provider controls can proceed alongside the evidence
work. M3.3 needs M2.6 for the final owner handoff. The M4–M5 scaling work can continue
while the MCP migration spans two releases. M6 brings both tracks together. The
[graph tables](2026-12-30-modernization-dependencies.md) retain every direct blocker.

| Milestone and epic | Delivery boundary | Evidence required to close |
| --- | --- | --- |
| M1 · `BundleWalker-25s` | Repair stale review presentation, current-only expansion, incomplete diff lines, read revision drift and ambiguous labels. Capture the old performance baseline. | Failing tests reproduced first, corrected offline journeys and measured baseline on a named revision. No change to stored review formats. |
| M2 · `BundleWalker-qaa` | Establish evidence rules, supporting revision checks, bounded passages, the new review record and locked eligibility checks. | Policy fixtures agree across adapters. Preserve legacy bytes and reject changed evidence. Test the decision boundary under interruption. |
| M3 · `BundleWalker-5ng` | Introduce capabilities, owner approval, provider budgets and optional local history. Complete both MCP release stages. | Record the migration release, then verify the changed default against installed stdio clients. Include denied requests, grants and owner handoffs. |
| M4 · `BundleWalker-bvh` | Share immutable views, remove duplicate work, bound caches and support cancellation. | Compare unchanged, edited and swapped workspaces with caches on and off. Record the bottleneck and decision on disk indexing. |
| M5 · `BundleWalker-0hd` | Deliver managed queries, Health, evidence, export and cross-workspace search at scale. | Production browser journeys on large fixtures and constrained screens. Verify no full snapshot for ordinary managed navigation. Retain standalone limits. |
| M6 · `BundleWalker-3kx` | Finish review, maintenance, model orchestration and administration boundaries behind the facade. | Import, startup, public contract and recovery tests remain green after each extraction. |
| M7 · `BundleWalker-cvz` | Automate documentation and qualify the complete product. | All acceptance records and the full capacity matrix pass on the release candidate revision. Maintainers review the evidence before making claims. |

### First delivery

Start with `BundleWalker-25s.1` for the stale proposal UI and
`BundleWalker-25s.6` for measurements against the unmodified baseline. The other
four M1 tasks have no prerequisite. Keep each change independently reviewable.
For the search defect, preserve the current restriction first. Introduce the
stronger evidence semantics with M2 and server-side ranking with M5. For review
labels, use accurate neutral wording until M2 can persist unambiguous operation kinds.

Use `bd ready --label modernization --type task --plain` to select implementation work.
Inspect the full record with `bd show BundleWalker-25s.1` before claiming it.
Close each epic only after its children and exit evidence have been reviewed.
Record new blockers and acceptance evidence on the relevant Beads issue.

## MCP transition

**Release A, M3.5.** Introduce explicit modes, independent owner handoff and
disclosure controls. Preserve the legacy unconfigured contract temporarily and
deprecate it in owner-facing documentation and diagnostics. Keep stdio protocol
output clean. Explain that legacy hosts retain their existing ability to resolve
reviews during this window. Users requiring independent approval must use an
explicit restricted mode and limit the host's other privileges. Do not promise
the final default during this stage.

Update README, the guide, agent skill instructions, Hermes and VS Code setup,
schema fixtures, benchmark discovery and installed lifecycle rehearsal together.
Record the released version and tested host configurations. Distinguish SDK tests
from real host certification. A merged change alone cannot satisfy this gate.

**Release B, M3.6.** After A ships, an unconfigured process exposes the three
offline reader tools. Exercise denied direct calls, hidden pending resources,
explicit preparation and the owner-controlled decision flow. Check every
combination with stricter workspace settings. Remove the implicit resolution path.
Keep the launch change independent of workspace format. Record migration guidance
for hosts that previously used the eleven-tool default.

## Common delivery gates

Start behavioral work with an offline failing regression, preserve public imports
and historical fixtures and update documentation as each feature ships. Use the
[contributor checks](../../../CONTRIBUTING.md#before-opening-a-pull-request)
and [web contract procedure](../../../CONTRIBUTING.md#web-source-contracts-and-packaged-assets)
for affected layers. Preserve startup isolation, generated fixtures, accessibility
and reproducible packaged assets. A platform or API change must have a compatibility
case. Measure performance-sensitive changes against M1 before and after the change.

Capture the revision, environment, commands, synthetic fixture identity, result
and limitations for each acceptance run. Keep secrets, private content, provider
responses and browser bootstrap URLs out of artifacts. Use offline runners by
default. Live provider evaluation always needs separate authorization.

For rollback, stop writers, resolve pending reviews with their current binary,
verify a backup and rehearse a restore into a separate location per the
[compatibility policy](../../workspace-compatibility.md#rehearse-a-downgrade-before-the-first-write).
A failed integrity check stops mutation. A missing optional index permits direct
reads. Keep supported capacity at the [published envelope](../../performance-and-capacity.md)
until the replacement evidence has passed. Tags, publication and remote sync
remain separate maintainer actions.

## Acceptance matrix

M7.2 collects the functional records. M7.3 supplies the measured matrix. M7.4
checks both sets against one candidate and retains a link to each result.

| Case | Exercise and expected result | Primary evidence |
| --- | --- | --- |
| A01 | Ask, search, list, read a resource and inspect evidence under equivalent policies. Eligible IDs agree and denied content stays private. | M2.4 policy fixtures across CLI, stdio and browser |
| A02 | Edit a supporting document between retrieval, answer validation and staging. Changed revisions are rejected without another model call. | M1.4 and M2.3 deterministic runner traces |
| A03 | Replace a Source, then edit a cited Topic. Downstream checks identify drift. Verification-only edits do not cascade. | M2.1–M2.2 graph, range, clock and verification fixtures |
| A04 | An agent requests resolution. Only the owner can decide the exact current proposal. Exercise restart and competing decisions. | M3.3 and M3.6 installed handoff and denial journeys |
| A05 | Deny provider selection or disclosure and exhaust budgets. No unauthorized call or implicit restart occurs. | M3.2 counting provider double and M3.4 redaction checks |
| A06 | Cancel before staging, after durable preparation and after acceptance. Observe clean, pending and recoverable states respectively. | M4.4 cancellation and progress traces |
| A07 | Interrupt raw persistence and each wiki swap boundary. Recovery finishes or rolls back accepted work and never accepts pending work. | M2.6 and M6.1 crash tests with byte comparisons |
| A08 | Open historical workspaces, inspect old pending records, discard stale reviews, verify backup and restore. Preserve exact supported bytes. | M2.5 and M6.4 historical fixture and downgrade rehearsals |
| A09 | Remove or disable derived state and repeat retrieval. Rankings and authorization agree. Unsafe evidence remains excluded. | M4.2–M4.5 differential runs and memory measurements |
| A10 | Run the 10k matrix including trusted reads, maintenance, managed search, export and browser interaction. Gate only against reviewed thresholds. | M7.3 macOS and Linux on Python 3.13 and 3.14 |
| A11 | Use the packaged UI on a narrow screen and by keyboard. Confirm focus, status, filters, stale review handling and accessibility. | M5.5 Playwright and accessibility records |
| A12 | Run examples in clean synthetic workspaces and check generated references, anchors and release claims. | M7.1 installed entry points and schema comparisons |

## Documentation authority

| Subject | Authoritative input | Verification |
| --- | --- | --- |
| CLI | Typer and command help, plus server argument parsers | Compare all three installed entry points |
| MCP | Tool specifications, annotations and effective capability policy | Compare discovery, dispatch and resources |
| Browser | Python web schemas | Regenerate TypeScript, response checks, examples and assets |
| Eligibility | Shared evaluator | Execute the guide's matrix against synthetic cases |
| Compatibility | Versioned workspace and review policies | Preserve historical fixtures and rehearse recovery |
| Capacity | Reviewed benchmark artifacts | Regenerate claims only after the release gate |
| User workflows | Acceptance journeys | Run examples offline and keep tutorials human-authored |
| Architecture | Accepted decisions and import rules | Run layer and lazy-startup tests |

## Decision index

The numbers identify the four accepted rounds. The task keys refer to the
[Beads graph](2026-12-30-modernization-dependencies.md) and its full issue IDs.

| Decision | Accepted direction | Implementation tasks |
| --- | --- | --- |
| Q1 | Keep the local single-owner engine and three adapters | M3.1, M6.4 |
| Q2 | Require an explicit human decision | M3.3, M3.6 |
| Q3 | Unify Browse, Current and Trusted semantics | M1.2, M2.1, M2.4 |
| Q4 | Qualify 10,000 documents and 100 MiB | M1.6, M4.5, M5.5, M7.3 |
| Q5 | Use internal extension points | M4.2, M6.3, M6.4 |
| Q6 | Keep the facade and extract use cases | M4.1, M6.1, M6.2, M6.3, M6.4 |
| Q7 | Exercise documentation as a contract | M7.1 |
| Q8 | Move MCP to a read-only default | M3.1, M3.5, M3.6 |
| Q9 | Separate requesting agents from approval | M3.3, M3.6 |
| Q10 | Grant provider access independently | M3.1, M3.2 |
| Q11 | Flag missing deadlines and reject invalid ones | M2.1, M2.4 |
| Q12 | Preserve superseded citations until explicit revision | M2.1 |
| Q13 | Share a deterministic evidence evaluator | M2.1, M2.4, M4.2, M5.2, M5.3 |
| Q14 | Keep Markdown authoritative and indexes disposable | M4.3, M4.5 |
| Q15 | Serve filtered, paginated managed queries | M5.1, M5.2, M5.3, M5.4, M5.5 |
| Q16 | Gate releases on measured performance | M1.6, M7.3 |
| Q17 | Preserve modular monolith and import rules | M4.2, M6.1, M6.2, M6.3, M6.4 |
| Q18 | Distinguish seven review operations | M1.5, M2.5, M6.1 |
| Q19 | Require a concrete reason for abstractions | M4.2, M6.3, M6.4 |
| Q20 | Identify one authority per documented contract | M3.5, M7.1, M7.4 |
| Q21 | Retain workspace format 1 | M2.2, M2.5, M7.2 |
| Q22 | Bind model reads to revisions | M1.4, M2.3, M2.6, M3.2 |
| Q23 | Share a consistent view per operation | M4.1 |
| Q24 | Expire time-sensitive eligibility | M2.1, M2.4, M2.6, M4.1, M4.3 |
| Q25 | Optimize memory before considering SQLite | M4.2, M4.3, M4.5 |
| Q26 | Reconcile external edits without a daemon | M4.1, M4.5 |
| Q27 | Bind ranked cursors to a result set | M5.1, M5.2 |
| Q28 | Separate cold, warm and incremental measurement | M1.6, M4.5, M7.3 |
| Q29 | Use owner CLI and cockpit approval | M3.3 |
| Q30 | Constrain provider selection and disclosure | M3.2 |
| Q31 | Bound and sanitize operational history | M3.4 |
| Q32 | Fix correctness before refactoring | M1.1, M1.2, M1.3, M1.4, M1.5 |
| Q33 | Migrate MCP across two releases | M3.5, M3.6, M7.4 |
| Q34 | Extract one service at a time | M4.1, M4.2, M6.1, M6.2, M6.3, M6.4 |
| Q35 | Keep milestones independently releasable | M7.2, M7.4 |
| Q36 | Specify acceptance and track dependencies in Beads | M7.1, M7.2, M7.4 |
| Q37 | Separate uncited notes from broken evidence | M2.1, M2.4 |
| Q38 | Recheck dependent trust after material changes | M2.2, M2.6 |
| Q39 | Bound traversal and handle shared branches | M2.1, M7.3 |
| Q40 | Track partial reads and passage coverage | M2.3 |
| Q41 | Coordinate cache and concurrency budgets | M4.3, M4.4, M4.5, M7.3 |
| Q42 | Respect cancellation at durable boundaries | M4.4, M5.4 |
| Q43 | Cover all managed browser operations | M5.2, M5.3, M5.4, M5.5, M7.3 |
| Q44 | Bound model runs including retries | M3.2 |
| Q45 | Make operational auditing opt-in | M3.4 |
| Q46 | Preserve valid legacy pending reviews | M1.5, M2.5, M2.6, M7.2 |
| Q47 | Degrade safely on derived subsystem failure | M3.4, M4.2, M4.3, M7.2 |
| Q48 | Defer unrelated product expansion | M6.4, M7.4 |
| Q49 | Require end-to-end qualification | M5.5, M7.1, M7.2, M7.3, M7.4 |
