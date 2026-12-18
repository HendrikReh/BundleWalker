# Trusted agent access and content-bound verification

Decision for the 0.9.0 milestone, 2026-12-18. This extends the
[Explorer decision](2026-12-17-okf-explorer-and-maintenance.md) and the
[MCP interface](2026-07-17-mcp-web-interface-architecture-design.md).

## Scope

Keep format 1, the existing CLI and the local cockpit as the owner's curation
interfaces. Keep the existing MCP contract for an unconfigured server. An
optional `[agent_policy]` table in `bundlewalker.toml` selects a restricted
local MCP reader at startup. Older clients reject an unknown config key.
Never write this table automatically. The launch flags work without any
workspace changes. Invalid configuration must stop startup.

Use a separate, offline retrieval surface. Both discovery and dispatch exclude
model calls, proposed changes, review data and decisions. Resource reads, listing,
search and evidence use the same policy. The agent can request stricter results.
No tool argument can lower the workspace requirements. The host can force the
strict preset. Owners retain direct file access. This boundary governs the MCP
process, not other clients or a host that can read the disk.

## Trust and provenance

Bind new human checks to the concept ID, body and frontmatter content excluding
the verification list. A changed revision makes the check historical. Legacy
timestamp-only checks remain visible for interoperability but cannot authorize
verified access. The digest detects drift. Anyone with workspace write access
can author metadata, and this design does not authenticate reviewer identities.

Filter before ranking or paging. Evaluate all decisions for a request at one
instant. When source evidence is required, follow actual citation bindings
through eligible revisions to managed originals checked by SHA-256. Fail closed
on ambiguous, circular, missing or excessive chains. Return paths, spans and
digests without exposing the private original. Explain insufficient evidence
with bounded reason codes. Neither binding nor provenance proves the truth
of an individual claim. Apply and recovery retain their existing owner workflows.
