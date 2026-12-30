# MCP compatibility release and owner controls

Release A preserves the deprecated eleven-tool launch when no role or workspace
policy is set. Its initialization instructions warn hosts about direct decisions.
A workspace agent policy always forces an offline reader. Explicit preparation
and full access never authorize a decision. Preparation sees its own returned
proposal. Full access can additionally inspect the pending review and request
an owner decision for its exact ID. That request returns instructions. The
existing pending record is the durable handoff across sessions. A missing
review does not establish how it was resolved.

Grant configured model use and exact model overrides independently at launch.
Raw input transmission and semantic checks each need an additional grant.
Enforce limits at the shared agent runtime before each request, including
replayed history and validation retries. The owner CLI and cockpit retain
model selection. Optional local operational history is private to the account,
independent of workspace formats, excluded from portable artifacts and never
consulted during recovery.

Release B changes the default only after a maintainer records a published
compatibility release and migration evidence. Workspace format 1, manifest
schema 2 and durable review schema 2 are unchanged.
