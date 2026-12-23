# About Dialog Design

**Date:** 2026-12-23

## Problem

The cockpit does not say which version it is. A person who reports a problem has to find the version
and the Python version in a terminal. The version alone is also ambiguous: `master` keeps the number
of the last release until the next one is prepared, so two different programs can both say 0.10.0.
Copyright and license are shown nowhere in the cockpit.

## Decision

The owner asked for an About dialog with version, Git commit, copyright and technical information on
2026-12-23.

### The dialog

A button in the header of every page, the workspace manager included, opens **About BundleWalker**.
It shows:

- the version, and the commit as a link to GitHub, with a note if the files differed from it;
- the copyright, the license, and links to the license and the third-party notices of that version;
- Python version, operating system, produced OKF version and workspace format;
- **Copy details**, which puts these facts and the full commit on the clipboard for a bug report.

It shows no path, host name, user name, workspace name or model, and copies none, because the text is
meant to be pasted into a public issue. Copyright and license are part of the page, so they can be
read even if the request for the facts fails. The dialog makes no request to the internet and does
not look for updates.

### Where the commit comes from

An installed package has no Git folder, so the build records the commit:

- `hatch_build.py` adds `bundlewalker/_commit.txt` to the source distribution. A wheel that is built
  from that source distribution, as `uv build` does, carries the same file. A wheel that is built
  from a checkout directly gets its own.
- In a checkout with an editable installation there is no such file, since it would be out of date
  after the next commit. The program asks Git instead, once when the web server starts, and only if
  its own source lies in the `src` folder of a checkout.
- If neither gives an answer, the dialog says "Not recorded". It never guesses.

The file holds 40 hexadecimal digits, followed by `-dirty` if tracked files differed. The same commit
still gives the same package, byte for byte. The workflows that build packages check that both carry
the commit of the run, so that a release without it cannot be published.

### Interface

`GET /api/v1/about` answers with `version`, `commit`, `modified`, `python_version`, `platform`,
`okf_version` and `workspace_format`. It needs a browser session like every other address and does not
depend on a workspace. Version and commit are `null` if they are unknown.

## Not part of this

The CLI, the MCP server, `bundlewalker doctor` and its support report, the workspace format and the
produced OKF files do not change.
