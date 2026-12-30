# Evidence and review records for M2

Workspace format 1 and transaction manifest 2 stay unchanged. New review JSON
uses schema 2 with the authenticated kind ingestion, synthesis, refresh, edit,
verify, lifecycle or source_replacement. A current-only Synthesis or refresh
also records its sorted current_roots. The authenticated base tree fixes all
wiki revisions. Check the original bytes and deadlines of these roots under
lock before accepting. A schema 1 record permits only the original three kinds
and has no policy field. Resolve pending work before downgrading. Recovery
after acceptance uses the recorded decision.

A reviewed human verification keeps x-bundlewalker-content-sha256 and records
x-bundlewalker-evidence-v1-sha256. The latter hashes UTF-8 compact JSON
[1, concept ID, material digest, original SHA-256 or null, edges]. Each edge
is [label, resolved ID, first line or null, last line or null, child digest].
Sort by the UTF-8 compact JSON of each edge, using unescaped Unicode. The
existing material digest includes the exact body, identity and metadata except
verified. A Source terminates traversal at its authenticated original. Self
citations and ranges on a Source already contribute to its material digest.
Each child digest uses this same algorithm. Rechecking identical content
leaves parent bindings valid. A legacy dependent check lacks a support baseline.
Never backfill it. A leaf still qualifies on a valid content binding and, for
a Source, matching original bytes.

Current rejects invalid chains and elapsed or malformed deadlines. Missing
deadlines and notes without citations produce warnings. Trusted requires a
fresh bound human check and a Source on every branch. A failed traversal
returns no partial evidence. The per-root limits are 16 pages per path, 256
distinct pages, 1024 traversed edges and 100 claim bindings per page.
