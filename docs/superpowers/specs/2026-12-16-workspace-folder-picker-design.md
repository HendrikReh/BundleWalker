# Choose an existing workspace folder

Decision of 2026-12-16 extending the [workspace manager](2026-12-16-local-workspace-manager-design.md).

## Add workspace

A user can browse for a folder or type its absolute path. Browsing opens the desktop
folder chooser on the computer running the local web server. The result populates
the directory field. Cancelling leaves the form intact. Manual entry remains
available when a graphical session or supported chooser is unavailable.

## Local access

Only an authenticated, same-origin manager POST with CSRF protection can request
a dialog. The request supplies no path or command. Use fixed native dialog commands,
allow one dialog at a time and limit its lifetime. Return only the selected directory
or a cancellation. Keep paths out of URLs and failure messages. Do not list local
files, upload folder contents, or change history on selection.

**Save workspace** remains the explicit decision. It uses the existing bookmark
operation and validates the exact root containing `bundlewalker.toml`. Workspace
format, CLI, MCP, backups and review state stay unchanged.
