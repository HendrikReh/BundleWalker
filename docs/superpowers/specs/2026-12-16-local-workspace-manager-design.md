# Local workspace manager

Decision of 2026-12-16 for the next release, extending the
[original web scope](2026-07-25-local-web-ui-design.md).

## Opening workspaces

Outside a workspace, an implicit web launch opens a local bookmark manager. Explicit
paths and discovered configurations still validate before direct launch. A cockpit
dropdown offers favorites, recent workspaces and the manager. The CLI can add,
list, open and remove entries. Both interfaces operate on the same per-user file.
MCP stays bound to its initial workspace and has no access to the manager.

Only an explicit add accepts a directory. Require an existing workspace root,
resolve it once and check that exact location again on open. A missing directory,
invalid configuration or redirected saved path is unavailable. Never fall through
to an enclosing workspace. Store a unique display name, canonical path, favorite,
saved status, identifier and last opened time. Automatic history is bounded.
Forgetting a location changes only the private catalog. Workspace format 1,
portable backups, wiki contents and transaction semantics are unchanged.

## Session boundary

One foreground loopback listener serves the manager and independently bound
cockpits. A browser exchanges the initial secret once. An authenticated, same-origin
POST with CSRF protection opens a bookmark by identifier. Each opened cockpit gets
a separate path, session cookie and CSRF token. Every workspace API route retains
its original WorkspaceApplication. Browser navigation and requests use the same
prefix and a fresh page with its own query cache. Neither opening a bookmark nor
removing one retargets existing tabs. Stopping the foreground process ends all sessions.

The authenticated local user can see local paths in the manager and register existing
roots. This expands the trust placed in that browser session. Keep paths out of
ordinary workspace responses, errors and URLs. Store no tokens or workspace data in
the catalog. Keep lifecycle administration in the CLI and defer collections, counts,
import and export.
