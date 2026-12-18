<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/HendrikReh/BundleWalker/master/docs/assets/logo/bundlewalker-banner-dark.svg">
    <img alt="BundleWalker" src="https://raw.githubusercontent.com/HendrikReh/BundleWalker/master/docs/assets/logo/bundlewalker-banner.svg" width="100%">
  </picture>
</h1>

[![CI](https://github.com/HendrikReh/BundleWalker/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/HendrikReh/BundleWalker/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/bundlewalker?label=PyPI)](https://pypi.org/project/bundlewalker/)
[![License](https://img.shields.io/badge/license-Noncommercial%20%2B%20CC0--1.0%20%2B%20OFL--1.1-blue)](LICENSE-SCOPE.md)

Open an existing Open Knowledge Format (OKF) folder offline or turn your notes
into a local wiki. Explore the graph, follow citations to the original text
and review proposed changes before they reach your files.

BundleWalker ingests one UTF-8 `.md` or `.txt` source at a time. A model proposes
linked pages and citations. BundleWalker checks the proposal and shows you
the diff. If you accept it, `raw/` keeps the exact input bytes and
`wiki/` holds the editable [Open Knowledge Format (OKF)](https://github.com/open-knowledge-format/open-knowledge-format)
pages.

[Website](https://hendrikreh.github.io/BundleWalker/) · [Tutorial](docs/tutorial.md) · [User Guide](docs/user-guide.md) ·
[Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) ·
[Security](SECURITY.md) · [Support](SUPPORT.md) · [License](LICENSE-SCOPE.md)

## Why BundleWalker

- **Keep the workspace local.** Browse and lint ordinary files on disk.
  Model-backed operations can send source text, questions and selected pages to
  your configured provider. Choose a provider appropriate for that material.
- **Review every proposed write.** Inspect the complete diff before accepting
  or discarding a change. The original source stays unchanged.
- **Trace answers to evidence.** Follow citations from an answer to the pages
  it used, then check those pages against the accepted source.
- **Read the wiki in any Markdown editor.** Follow links between Source, Topic,
  Entity and Synthesis pages. Generated indexes and a change log live with the pages.
- **Use the same workspace from different interfaces.** Work directly through the command-line
  interface, connect an AI agent through the local MCP server, or inspect and resolve work in the
  local browser cockpit.
- **Recover safely.** Authenticated transaction state lets an accepted write finish or roll back
  after interruption without silently accepting a partial result.

## Project status

BundleWalker is designed for technical solo users. The current public beta is `0.8.0`.
BundleWalker runs on macOS and Linux. Windows is not supported.

BundleWalker records [OKF v0.3 provenance](docs/user-guide.md#okf-version-bundle-metadata-and-page-provenance)
on the pages it writes. New and materially revised
cited pages in 0.3 bundles use native footnotes. Older pages with numbered citations remain readable.
Workspace format stays at `1`. See the [changelog](CHANGELOG.md#v080---2026-12-18)
and [compatibility notes](docs/workspace-compatibility.md#okf-version-of-the-bundle)
before switching versions.

The [workspace manager](docs/user-guide.md#manage-workspace-bookmarks) lets you bookmark
existing workspaces and open them in separate browser tabs. The CLI shares the same list.

**Before upgrading from 0.6.0**, review the [new license terms](LICENSE-SCOPE.md).
Starting with 0.7.0, commercial use requires separate permission.

## Install BundleWalker

BundleWalker requires Python 3.13 or 3.14. The [`uv`](https://docs.astral.sh/uv/)
command below installs the CLI, MCP server and web cockpit together in an
isolated environment.

```bash
uv tool install "bundlewalker==0.8.0"
bundlewalker --help
bundlewalker-mcp --help
bundlewalker-web --help
```

If you already have a virtual environment, activate it and install with pip instead.

```bash
pip install bundlewalker==0.8.0
```

The Python package includes the web UI. Running it requires no Node.js setup.

## Create your first workspace

### Try the offline commands

Start in an empty directory. These commands create a personal workbook, check its
health and inspect the new wiki. They need no model or provider credentials.

```bash
bundlewalker init ./my-knowledge --conventions-style personal-workbook
bundlewalker doctor ./my-knowledge
cd ./my-knowledge
bundlewalker workspace status
bundlewalker lint
```

Open `wiki/index.md` in a text editor. It links to the four page directories.
The `conventions.md` file at the workspace root tells the model how to organize
future pages.

### Ingest a note and ask a question

Stay in `my-knowledge`. Follow the [provider setup guide](docs/user-guide.md#model-and-provider-setup)
to set `BUNDLEWALKER_MODEL` and any required provider credentials in your
environment. The next steps call the configured model and may incur charges.

```bash
printf '%s\n' \
  '# Photo archive' \
  'Keep two copies of every photo before formatting a memory card.' \
  > ../example-notes.md
bundlewalker ingest ../example-notes.md
```

Read the diff. At `Apply these changes?`, enter `y` to accept the proposal or
`n` to discard it. After accepting, look for the original note in `raw/` and
the linked pages in `wiki/`. Try asking when it is safe to format the card.

```bash
bundlewalker ask 'When can I format a memory card?'
```

Follow the citations back to the pages the answer used. Plain `ask` leaves the
wiki unchanged. Use [`ask --save`](docs/user-guide.md#save-a-synthesis) to
propose a Synthesis for review. The [tutorial](docs/tutorial.md) continues
through refresh, backup and restore.

## Choose how to use BundleWalker

### Command-line interface

Start with `bundlewalker --help` or run `bundlewalker ingest --help` for one
command. The [CLI reference](docs/user-guide.md#complete-cli-reference)
covers options, exit codes, limits and recovery.

### MCP server

Configure your MCP host to launch a local `stdio` process with an absolute
workspace path. The process stays bound to that workspace. It exposes resources
and tools for reading, preparing proposals and deciding on pending reviews.

```text
bundlewalker-mcp --workspace /absolute/path/to/workspace
```

See the [MCP guide](docs/user-guide.md#use-bundlewalker-through-a-local-mcp-host)
for the tool contract, or follow the setup instructions for
[Hermes Agent](docs/hermes-mcp-setup.md) or
[VS Code/Copilot](docs/vscode-copilot-mcp-setup.md). The
[MCP compatibility record](docs/mcp-compatibility.md) lists the hosts and
capabilities tested.

**Unreleased in the development checkout.** [Trusted agent access](docs/user-guide.md#trusted-agent-access-unreleased)
adds an offline, read-only MCP interface with optional workspace rules for
human verification, freshness and source integrity.

### Local web UI

The local web UI lets you browse one workspace, follow citations, ask questions,
run lint and review proposed changes. Paste text or choose a single `.md` or
`.txt` file to prepare an ingestion. You can also prepare a Synthesis or refresh
one. Inspect the complete diff before choosing **Apply** or **Discard**.

Run `bundlewalker-web` inside a workspace. From another directory, use
`--workspace` to select the workspace to open.

```bash
bundlewalker-web --workspace /absolute/path/to/workspace
```

The process binds an operating-system-selected port on `127.0.0.1`, opens a single-use
authenticated URL in the default browser, and stays attached to the terminal. If the browser does
not open, copy the complete URL printed in the terminal without sharing it. Press Ctrl-C to stop
the server and invalidate its in-memory browser sessions.

`bundlewalker-web --no-browser` prints the
single-use URL without launching a browser. Keep that URL private. The
[page-by-page review](docs/user-guide.md#inspect-and-resolve-the-exact-proposal)
lets you compare rendered changes with the exact diff.

Run `bundlewalker-web` outside a workspace to open **Workspaces**.

- [**Open OKF bundle**](docs/user-guide.md#explore-an-okf-bundle) reads a folder
  without changing it. Search custom concept types, inspect backlinks and evidence,
  and use **Health** to find stale pages. You can make a separate workspace copy.
- [**New workspace**](docs/user-guide.md#create-a-workspace-in-the-manager) creates a
  wiki from a template. Under **New ingestion**, [queue several files](docs/user-guide.md#import-several-files-in-the-browser)
  for individual review or [preview text from a PDF or web page](docs/user-guide.md#preview-a-pdf-or-web-page).
- **Add workspace** and **Browse…** let you bookmark an existing workspace. You can
  [search across selected workspaces](docs/user-guide.md#search-across-workspaces).
  The [workspace commands](docs/user-guide.md#workspace) share the same bookmarks.

Each workspace opens in its own tab. In **Explore**, edit and verify supported pages,
compare source versions, or download a ZIP of the visible wiki. Use the CLI for full
backups, restores, repairs and upgrades. See the [local web cockpit guide](docs/user-guide.md#use-the-local-web-review-cockpit)
for the browser security model and troubleshooting.

## Understand reviewed writes

The CLI, MCP server and web cockpit share at most one pending review per workspace.
If you prepare a proposal in an MCP host, run the following command in that
workspace to inspect it from the CLI.

```bash
bundlewalker review show
```

Check the review ID, status and diff. To resolve the proposal from the CLI,
choose **one** of `bundlewalker review apply REVIEW_ID` or
`bundlewalker review discard REVIEW_ID`, substituting the ID you inspected.
Applying revalidates the proposal. Discarding leaves the live source files
and wiki unchanged. Ingesting a file whose bytes were already accepted skips
the model call and makes no changes.

A pending review blocks another proposal. Read-only questions and browsing
remain available. If an accepted write is interrupted, BundleWalker can finish
or roll back the transaction on the next run. See the
[review and recovery guide](docs/user-guide.md#maintain-and-recover-the-bundle)
for duplicate sources, stale reviews and recovery.

## Operate and protect a workspace

Inspect compatibility before copying or changing a workspace, back it up outside itself, restore
only into a separate target, and request format upgrades explicitly:

```text
bundlewalker workspace status [PATH]
bundlewalker workspace backup OUTPUT [--workspace PATH]
bundlewalker workspace restore ARCHIVE TARGET
bundlewalker workspace upgrade [PATH] [--backup-dir DIRECTORY]
```

If recovery refuses to proceed, read the
[repair procedure](docs/user-guide.md#repair-transaction-state-that-recovery-refuses)
before running `bundlewalker workspace repair [PATH]`. It moves the affected
transaction state into quarantine.

Backups are unencrypted and can contain exact raw source bytes. Read the authoritative
[workspace compatibility and portable-backup policy](docs/workspace-compatibility.md) before a
backup, restore, upgrade, or rollback. The [reviewed performance and capacity evidence](docs/performance-and-capacity.md)
defines the measured support envelope and its exclusions.

Use `bundlewalker doctor [PATH] [--report REPORT.json]` for an offline, read-only diagnostic and an
optional redacted support report. If report creation fails after its target is created, inspect and remove
the owner-only partial target when appropriate before retrying; BundleWalker retains it to avoid deleting
an unrelated replacement installed at the same path.

## Documentation

Each active document has one canonical job:

- This README is the product landing page for maturity, platforms, installation, the shortest
  useful workflow, interface choice, reviewed-write safety, and navigation.
- The [Tutorial](docs/tutorial.md) is the reproducible personal-workbook journey from source notes
  through reviewed knowledge, refresh, health checks, backup, and restore.
- The [User Guide](docs/user-guide.md) is the canonical task, CLI, MCP, lifecycle, recovery, limits,
  and troubleshooting reference.
- The [Hermes MCP Setup Guide](docs/hermes-mcp-setup.md) covers portable Hermes-specific MCP
  registration, tool filtering, environment forwarding, verification, and removal.
- The [VS Code/Copilot MCP Setup Guide](docs/vscode-copilot-mcp-setup.md) covers workspace-scoped
  registration, secret inputs, tool selection, approvals, resources, logs, and removal.
- The [MCP Host Compatibility Record](docs/mcp-compatibility.md) publishes the tested host matrix,
  exact environment, capability evidence, and limits of each certification claim.
- The [Workspace Compatibility Policy](docs/workspace-compatibility.md) defines workspace formats,
  backup, restore, upgrade, rollback, and portability boundaries.
- [Performance and Capacity](docs/performance-and-capacity.md) publishes reviewed evidence, the
  supported-capacity statement, exclusions, profiles, and reproduction procedure.
- The [Release Procedure](docs/maintainers/releases.md) is the maintainer reference for current
  TestPyPI and production-PyPI trusted publishing and immutable release recovery.
- [Contributing](CONTRIBUTING.md) covers architecture, contributor workflow, verification,
  documentation ownership, and the historical-record policy.
- The [Security Policy](SECURITY.md) defines the supported reporting scope and private vulnerability
  route.
- The [Support Policy](SUPPORT.md) defines supported platforms, issue-reporting evidence, and the
  best-effort maintenance boundary.
- [License Scope](LICENSE-SCOPE.md) maps the software, CC0, and font licenses and explains how user content and generated
  workspaces are treated.
- The [Changelog](CHANGELOG.md) preserves immutable tagged history and the concise Unreleased record.

## Development

From the repository root, install the locked dependencies and run the offline
checks. These tests require no model credentials.

```bash
uv sync --locked
uv run pytest -m 'not eval' -q
uv run ruff format --check .
uv run ruff check .
uv run pyright
```

Live model-quality evaluation is explicit, opt-in, may use the network, and may incur provider
cost. See [Contributing](CONTRIBUTING.md) for architecture, setup and test
layers. [AGENTS.md](AGENTS.md) covers coding-agent workflows, including
[optional use of Stack Overflow for Agents](AGENTS.md#stack-overflow-for-agents-sofa).

## License

The [BundleWalker Noncommercial License](LICENSE) allows noncommercial use, modification
and sharing. Commercial use requires separate permission. Earlier GPL releases retain their
original terms.

The five convention presets remain under [CC0](LICENSES/CC0-1.0.txt) and IBM Plex fonts
under the [SIL Open Font License](LICENSES/OFL-1.1.txt). You keep your rights in your
sources and generated workspaces. See [License Scope](LICENSE-SCOPE.md) for details.

Copyright (C) 2026 Hendrik Reh
