# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Put into a wiki what other programs keep next to the documents they work on."""

from __future__ import annotations

from pathlib import Path

# What Finder writes into every directory that it has shown.
DS_STORE = b"\x00\x00\x00\x01Bud1\x00\x00\x10\x00"
# How macOS stores extended attributes on volumes that have none, in a file beside the real one.
APPLEDOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        "


def add_files_of_other_programs(wiki: Path, beside: str = "topics") -> dict[str, bytes]:
    """Add the files of a file manager, a note-taking app and two editors to a wiki.

    ``beside`` names an existing directory of the wiki whose documents the editors have open.
    Returns every regular file that was added, by its POSIX path below the wiki.
    """
    files = {
        ".DS_Store": DS_STORE,
        # Obsidian keeps its settings in the vault. Plugins bring Markdown of their own.
        ".obsidian/app.json": b'{"alwaysUpdateLinks": true}\n',
        ".obsidian/workspace.json": b'{"active": "topics/agents.md"}\n',
        ".obsidian/plugins/dataview/README.md": b"# Dataview\n\nNo front matter here.\n",
        # A note that was deleted in Obsidian is still a valid document, in the bin.
        ".trash/old-note.md": (
            b"---\ntype: Topic\ntitle: Old note\ndescription: Deleted.\ntags: []\n---\n\n# Old\n"
        ),
        f"{beside}/.DS_Store": DS_STORE,
        f"{beside}/._agents.md": APPLEDOUBLE,
        # Vim keeps a swap file for as long as a document is open.
        f"{beside}/.agents.md.swp": b"b0VIM 9.1\x00\x00\x00\x00",
        f"{beside}/Thumbs.db": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
    }
    for relative, content in files.items():
        path = wiki / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    # Emacs marks a document with unsaved changes by a link that points at no file.
    (wiki / beside / ".#agents.md").symlink_to("someone@host.1234:1700000000")
    return files
