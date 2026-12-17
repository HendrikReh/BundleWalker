# Create a workspace from the local manager

Decision of 2026-12-17 extending the [workspace manager](2026-12-16-local-workspace-manager-design.md)
and [desktop folder picker](2026-12-16-workspace-folder-picker-design.md).

**New workspace** initializes a workspace. **Add workspace** still bookmarks an existing
root without changing its files. The manager shows the destination before submission.
The user chooses or types an existing absolute parent directory, names one child folder
and selects one of the five CLI conventions presets. The name doubles as the bookmark
label. Favorite and open after creation are independent, initially selected options.
Browsing and cancelling leave the disk and catalog unchanged.

An authenticated, same-origin manager POST with CSRF protection accepts the parent,
name, preset and favorite flag. Validate the destination and reserve a unique name and
path under the catalog lock before calling the same offline initializer as the CLI.
Refuse links at the target, nonempty folders and destinations within another workspace.
Keep errors free of local paths. If the catalog write fails after initialization, keep
the workspace and explain how to add it. Opening uses the saved ID and the existing
independent cockpit session, so an open failure does not undo creation.

No model call, workspace format change, migration or pending review is involved.
The MCP server stays bound to its launch workspace. Repair, backup, restore and upgrade
remain CLI operations.
