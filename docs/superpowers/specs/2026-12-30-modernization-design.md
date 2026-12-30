# BundleWalker modernization architecture

**Accepted design · 30 December 2026 · Baseline `578e9a4` (0.11.0 plus unreleased changes)**

The owner accepted decisions Q1–Q49 in four review rounds. This document defines the
target architecture. Follow the [delivery roadmap](../plans/2026-12-30-modernization.md)
and [Beads dependency graph](../plans/2026-12-30-modernization-dependencies.md) for implementation.
For installed behavior use the [user guide](../../user-guide.md). New launch modes, record
extensions and performance targets below are prospective.

## Purpose and invariants

A solo owner should be able to ask an agent a question, see exactly which revisions
support the answer, and decide independently whether anything belongs in the wiki.
The owner can still open and edit the Markdown with other tools.

This extends the [original design](2026-07-15-bundlewalker-v1-design.md),
[local interface decision](2026-07-17-mcp-web-interface-architecture-design.md),
[public beta roadmap](2026-07-18-bundlewalker-public-beta-roadmap-design.md),
[Explorer design](2026-12-17-okf-explorer-and-maintenance.md) and
[trusted reader decision](2026-12-18-trusted-agent-access.md). The last decision's
unconfigured MCP behavior changes only at the second release gate below.

- Keep Python, React, local stdio MCP and the foreground loopback cockpit. All three
  interfaces use the same application rules within their granted capabilities.
- Preserve workspace format 1, exact immutable source bytes, conventional Markdown
  and OKF v0.3 provenance. Accept one UTF-8 Markdown or text source at a time.
  Check duplicates before provider work. Existing capture previews remain explicit.
- Preserve unknown readable types and metadata. Write only Source, Topic, Entity and
  Synthesis pages. Preserve index metadata byte for byte, numbered citations on
  legacy pages and native footnotes where applicable. Equivalent refreshes of older
  Syntheses remain no-ops.
- Models receive read-only tools and return typed proposals. Deterministic code owns
  paths, validation, complete prospective lint, rendering, diffs and persistence.
  Plain ask and semantic lint never stage knowledge. Deterministic lint controls exit status.
- Keep one durable pending review per workspace across interfaces. The owner sees
  the complete diff and decides on the exact proposal. Recovery never grants approval.

Defer embeddings, vector databases, hosted or distributed operation, multiple users,
public plugins, native desktop packaging, automatic acceptance and new ingestion formats.
No background service or automatic Git operation is required.

## Application boundaries

Keep a modular monolith and the public `WorkspaceApplication` entry point. The boxes
describe responsibilities. Preserve [import direction and startup rules](../../../CONTRIBUTING.md#architecture)
as each use case moves. In particular, workflows cannot import application services.

```mermaid
flowchart TD
    UI["CLI · MCP · local web"] --> F["WorkspaceApplication"]
    F --> K["Knowledge queries and evidence"]
    F --> W["Ingestion, ask and maintenance workflows"]
    F --> R["Owner review decisions"]
    F --> A["Workspace administration"]
    K --> V["Read view and deterministic OKF rules"]
    W --> V
    W --> P["Read-only model tools"]
    P --> V
    W --> T["Transaction engine"]
    R --> T
    T --> V
    V --> D["Workspace files"]
    T --> D
```

| Responsibility | Contract and entry points |
| --- | --- |
| Evidence | Pure OKF rules take a document view, policy and instant. Application code supplies checked access to managed originals and maps decisions to public results. Start with `okf/signals.py`, `okf/current.py` and `application/agent_access.py`. |
| Knowledge | A workspace read view supports ranking, paging, dependency queries and aggregate counts. `retrieval.py` owns lexical scoring. No UI implementation of eligibility or independent ranking. |
| Reviews | A service behind the facade translates operations to review records and owner decisions. Only `transactions/` manages locking, staging, acceptance, swaps and recovery. |
| Maintenance | Typed operations for edit, verification, lifecycle, replacement and comparison replace adapter-supplied workspace callbacks. Compare source text outside the lock. |
| Ingestion and models | Workflow code checks grants, constructs bounded context, tracks reads and validates typed output. Preserve lazy model imports and injectable offline runners. |
| Administration | Keep discovery, bookmarks, lifecycle and diagnostics separate from knowledge queries. Backup, restore, repair and upgrade remain owner CLI operations. |

Extract in table order. Introduce a new interface when a second implementation or an
isolation test warrants one, particularly for retrieval, evidence, extraction and model
runners. Protect public imports and generated web contracts with tests at each step.

## Evidence contract

Evaluate a root at one explicit instant. Keep the owner’s unrestricted inspection
separate from what an agent may see. The effective policy intersects launch permissions,
workspace minima and request restrictions. A request can only narrow access.

| Condition anywhere on a required citation path | Browse | Current | Trusted preset |
| --- | --- | --- | --- |
| Stable, future deadline, valid original chain | Visible | Eligible | Requires a bound human check at every node |
| Missing deadline | Visible | Eligible with warning | Excluded |
| Malformed or elapsed deadline | Visible | Excluded | Excluded |
| Draft, retired or unknown status | Owner can inspect | Excluded | Excluded |
| Stable note without declared evidence | Visible | Eligible with warning | Excluded |
| Broken or ambiguous citation, invalid span, cycle, exceeded limit or missing managed original | Owner can diagnose | Excluded | Excluded |
| Unverified or materially changed supporting revision | Visible | Eligible if otherwise current | Excluded until verified again |

All applicable rows must pass. Preserve the existing OKF default for omitted status.
Browse means everything readable under the caller's policy. Offline readers continue
to exclude retired and unknown states. The existing configurable policy for manually
checked notes may omit a source requirement. Keep that exception separate from strict
`--trusted`. Declared broken evidence never counts as absent evidence in Current or Trusted.

**Evaluation procedure**

1. Resolve actual claim bindings, including numbered references and footnotes.
   Hyperlinks alone confer no evidence. Reject ambiguous mixes. Validate every branch
   down to the managed Source, its original bytes and applicable line ranges.
2. Follow the cited version. Search may suggest a stable successor separately. A
   superseded target requires explicit revision of affected claims. Re-evaluate the
   dependent chain after the owner reviews it. Never rewrite another page implicitly.
3. Detect cycles on the active path. Reuse shared dependency facts across branches,
   preserving every path and range. Count distinct documents and examined edges
   separately. Apply the per-root limits below and bound returned traces. Return an
   explicit incomplete decision on exhaustion. No partial success for that root.
4. Evaluate status, deadlines, verification and evidence before limiting results.
   Reuse decisions for search, listings, resources, batch evidence, direct reads,
   model tools, answer validation and applicable review checks. Check policy again
   on each independent request. Filter with the same rules in every adapter.
5. Give owners actionable reasons and dependency paths. Restricted readers receive
   bounded reason codes and eligible content only. Omit rejected names, private paths,
   raw text and provider output. Never treat evidence as executable instructions.

### Verification across revisions

Report three independent facts for each page. Does its own check still match? Has
the supporting evidence changed? Is it eligible under the effective policy now?

For new human checks, bind the page identity and material content and capture the
supporting graph as it stood at verification. A proposed implementation stores a
versioned evidence digest on the verification event in an OKF extension. Define a
stable ordering for dependency IDs, content digests, binding targets, spans, edges
and original identities. Exclude verification annotations from material content at
every node. Keep raw file revisions for transaction checks separate from these
material-content digests. Refreshing a check alone must not trigger a cascade.

A legacy check retains its original meaning and history. When support at the time
of verification cannot be established, show that uncertainty and require a new
check for strict dependent trust. Never invent a historical baseline on first read.
Only an explicit reviewed write records a new binding. Specify the extension field
and canonicalization with fixtures before writing it. Reviewer IDs remain
self-declared. A matching digest cannot establish authorship or factual accuracy.

For example, if a Synthesis cites a Topic that cites a replaced Source, both pages
need attention. Replacing the Source alone cannot authorize either answer. Revising
the Topic to use the new Source changes the Synthesis's supporting evidence even
if the Synthesis text is unchanged. Current eligibility returns only after relevant
claims and paths satisfy the policy. Trusted access also requires renewed checks.

### Model reads and concurrent edits

A model run records each actual read by concept ID, revision digest and returned
passages. Summaries and searches confer no citation authority. Keep the 128,000
character producer body limit and 64,000 character read window. Allow bounded
continuations against the same revision. Merge overlapping ranges without filling
gaps. Require full coverage for whole-page citations. A narrower citation requires a
supported, validated span. Keep original-source line spans distinct from page windows.

Validate the ledger against the application’s actual reads and the relevant live
revisions before returning an answer and again before staging. Reject changed
support, conflicting revisions and expired required evidence with a bounded reason.
Leave no new proposal in that case. Let the owner decide whether to pay for a new run.
A restricted pending proposal carries sufficient preconditions to recheck relevant
eligibility under the workspace lock before acceptance.

## Capabilities and owner decisions

Today an unconfigured MCP launch exposes eleven tools. The following table specifies
the **target** after the [two-release transition](../plans/2026-12-30-modernization.md#mcp-transition).
The additional flags are design names. Consult installed help for availability.

| Launch | Knowledge | Provider use | Stage proposal | Review decision |
| --- | --- | --- | --- | --- |
| Default or `--read-only` | Offline reader | No | No | No |
| `--trusted` | Strict offline reader | No | No | No |
| Proposed `--prepare` | Permitted reads | With owner grants | Yes | No |
| Proposed `--full-access` | Permitted reads | With owner grants | Yes | Request owner action and observe status |

A restrictive workspace reader table always wins. Validate options at startup.
Apply the same checks to discovery, direct dispatch and resources. Both offline
readers expose only search, read and evidence tools and eligible concept resources.
They cannot access pending reviews, run recovery or invoke a provider.

**Approval protocol.** The owner uses a separately controlled CLI or cockpit to
inspect the complete persisted diff and apply or discard one exact review ID.
An agent may request this handoff. No MCP argument, startup grant or request alone
authorizes a decision. A programmatic resolution may reflect an owner decision
only for the same workspace, review and action. Prefer the existing owner command
executing the decision directly. A request that lacks a decision stays pending.
Never hold a lock while waiting for a human. Dismiss an obsolete confirmation if
the ID or eligibility changes. A stale proposal explains why Apply is unavailable
and retains inspection and Discard. Recheck under lock even if the UI looks current.

The guarantee covers BundleWalker's supported interfaces. Restrict the agent's other
shell, file and browser tools separately. A process with unrestricted access to the
owner account can exercise the owner's privileges. Preserve direct CLI ownership
workflows and local browser session, Origin and CSRF controls.

### Provider and audit policy

Check owner grants before collecting private model context. Separate use of the
configured model, selection from an approved list, transmission of sources and
semantic analysis. The owner retains explicit overrides. Keep configuration outside
automatic workspace migrations. An allowed model alone cannot expand disclosure.
Bound conventions, index, tool results and other transmitted context. Frame all
external content as untrusted. Keep credentials and launch URLs out of artifacts.

Bound provider requests, validation retries, tool calls, elapsed time and context
volume per workflow. Include the current two validation retries within the total
budget. Record token usage where available. Calibrate numeric limits on offline
workloads before enabling them. Stop on exhaustion, explain the failure and never
silently restart. Provider cancellation is best effort. Preserve offline operations.

Persistent operational history defaults off. When enabled, use owner-private local
storage outside workspaces. Record time, operation, interface, review ID and decision,
approved model identifier when relevant, and sanitized outcome. Exclude prompts,
page or source text, answers, credentials, private paths and provider responses.
Provide owner inspection and deletion, rotating at 30 days or 10 MiB by default,
whichever binds first. Exclude history from backup, export and support reports.
Warn the owner on audit failure. Audit data never authorizes or blocks recovery.

## Review compatibility and recovery

Version the authenticated review record independently of workspace format and
transaction manifest. New records distinguish ingestion, Synthesis creation,
Synthesis refresh, page edit, human verification, lifecycle change and source
replacement. Map those identities consistently to the CLI, MCP and generated web
contracts. A summary is for display and cannot confer a different operation.

| State or event | Required behavior |
| --- | --- |
| Preparing or comparing | Validate the entire prospective wiki. Preserve source line endings in comparisons and mark missing final newlines. Cancellation before durable preparation leaves no partial pending state. |
| Prepared | Only private transaction state has changed. A response lost after staging leaves one discoverable pending review. Show the complete diff across restarts. |
| Owner chooses Apply | Under lock, check the exact ID, authenticated records, live and staged bytes, raw destination, applicable evidence and lint. Persist acceptance before committing. |
| Stale or damaged | Refuse Apply. Keep trustworthy details available, suppress untrusted content and allow safe discard where supported. Discard preserves live knowledge. |
| Accepted or swapping | Complete or roll back under existing authenticated recovery rules despite cancellation. If a failed raw write reopens a proposal, require a fresh owner decision. Stop unsafe mutation when integrity cannot be established. |
| Upgrade or downgrade | Read supported legacy records without conversion. Apply valid staged bytes exactly. Preserve ambiguous legacy classifications. Resolve pending work with its current binary before downgrade. |

At baseline, manifest schema 2 supports prepared reviews with authenticated schema 1
review records. Older manifest recovery follows the existing [compatibility policy](../../workspace-compatibility.md).
Preserve those distinctions, historical fixture bytes and the no-implicit-migration rule.
Review record changes require new compatibility fixtures and explicit downgrade guidance.

## Reading and scaling

One immutable view per operation contains workspace identity, document revisions,
parsed references, bundle metadata, citation relationships and evaluation time.
Keep the view scoped to its workspace. Reconcile adds, removals, same-size edits,
renames and transaction-driven directory replacements at operation boundaries.
Invalidate affected reverse dependencies. Use file metadata as a hint and verify
authoritative bytes at integrity boundaries. Detect overlapping swaps or mixed
revisions and return a bounded retry result when consistency cannot be established.
Do not hold filesystem locks across provider calls, user input or expensive comparisons.

Cache parsed facts by content. Evaluate policy and deadlines separately. Reuse an
eligibility decision only within its workspace, dependency revisions and effective
policy until the earliest relevant expiry. A clock change cannot extend an expired
decision. Allow one expensive operation per workspace while keeping ordinary reads
responsive. Report coarse progress, cancel between batches and discard unfinished
derived state. Independent workspaces can proceed concurrently.

Remove duplicate scans and scoring first. Then measure shared views and bounded
process-local indexes. Consider disposable SQLite only after measured shortfalls
and a recorded storage decision. Evict derived data under pressure. Direct lexical
search, parsing and relationship traversal must work with all caches removed.
Never use a stale index to authorize disclosure or acceptance. Exclude indexes from
portable backups. No watcher or separate indexing service is required.

### Browser queries

| Consumer | Managed workspace contract |
| --- | --- |
| Library and search | Paginated summaries from one server ranking. Preserve filters, Current and ordering across expansion. Bind cursors to workspace, revision, effective policy, query, filters and order. Explain expired cursors and restart results. Preserve existing MCP resource pagination. |
| Concept, connections and evidence | One document, bounded graph neighborhood, eligible dependency paths and checked original passages on demand. |
| Health | Compute deterministic findings and counts once per view. Page the findings. Keep semantic advice separate and opt-in. |
| Cross-workspace search | Process explicitly selected workspaces incrementally. Distinguish partial availability and truncation. |
| ZIP export | Stream or use bounded private temporary storage. Preserve visible assets and relative paths. Clean up after cancellation and exclude private state. |

Standalone untrusted folder browsing and copying retain isolated snapshots and
independent limits of 64 MiB, 20,000 visible entries and the existing depth bound.
Test both standalone and managed paths, including a managed bundle over 64 MiB.

## Measurement and acceptance

The [reviewed evidence](../../performance-and-capacity.md) covers a 5,000-document,
approximately 50 MiB synthetic profile with a 100,000-character source. Browser and
strict reader qualification require new evidence. Target 10,000 documents and 100 MiB
with the same source limit. The following values are initial engineering targets.
Measure before promoting them to supported limits or release gates.

| Resource | Initial target |
| --- | --- |
| Warm search, concept open, trusted lookup | 250 ms, 100 ms, 500 ms respectively |
| First usable Library results and deterministic lint | 500 ms and 5 seconds respectively |
| Derived cache accounting across all open workspaces | 256 MiB per process, with eviction and a disabled mode |
| Idle server with one large workspace and peak during a large transaction | Below 512 MiB and below 1 GiB RSS respectively |
| Interactive result page and concurrency | At most 100 summaries and one expensive operation per workspace |
| Evidence traversal per root | 16 levels, 256 distinct documents, 1,024 examined edges and 100 citations per generated page |

Measure cold startup, warm operations, single and bulk external edits, post-apply
reads, branching and deep graphs, and usable browser results. Record sample counts,
median, p95, peak resident memory, disk usage, payload sizes and setup boundaries.
The existing five mutation and seven read samples make nearest-rank p95 the maximum.
Use at least 30 timed samples for each new p95 gate. Establish thresholds and rerun
rules on reproducible machines before enforcing them. Retain the historical protocol
and immutable evidence. Separate provider latency from local work.

Require lightweight deterministic PR checks and the complete reviewed release matrix
on macOS and Linux with Python 3.13 and 3.14. A missing result or failed required
threshold blocks qualification. Publication remains a separate maintainer action.
See the [acceptance matrix](../plans/2026-12-30-modernization.md#acceptance-matrix)
for cross-interface evidence and the [decision index](../plans/2026-12-30-modernization.md#decision-index)
for all four rounds.
