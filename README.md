<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/HendrikReh/BundleWalker/master/docs/assets/logo/bundlewalker-banner-dark.svg">
    <img alt="BundleWalker" src="https://raw.githubusercontent.com/HendrikReh/BundleWalker/master/docs/assets/logo/bundlewalker-banner.svg" width="100%">
  </picture>
</h1>

[![CI](https://github.com/HendrikReh/BundleWalker/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/HendrikReh/BundleWalker/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/bundlewalker?label=PyPI)](https://pypi.org/project/bundlewalker/)
[![License](https://img.shields.io/badge/license-Noncommercial%20%2B%20CC0--1.0%20%2B%20OFL--1.1-blue)](LICENSE-SCOPE.md)

## A local wiki for your agents

BundleWalker turns your notes into a local wiki of linked Markdown pages.
You review each proposed change, check claims against the original text
and decide what to share with agents through the Model Context Protocol (MCP).

[Get started](#install-bundlewalker) · [Connect an agent](#mcp-server) ·
[Explore an OKF bundle](docs/user-guide.md#explore-an-okf-bundle) ·
[Website](https://hendrikreh.github.io/BundleWalker/) · [Documentation](#documentation)

## Why BundleWalker

Imagine asking a photography assistant **“When can I format this memory card?”**
You want it to find the backup policy, cite the rule and flag an overdue
review before you rely on the answer.

1. **Curate the wiki.** Ingest a UTF-8 `.md` or `.txt` file. A model proposes
   pages and citations. BundleWalker validates the proposal and shows the
   complete diff. You choose whether to apply it.
2. **Check the evidence.** Follow a citation to its Source page and inspect the
   original lines. Accepting a proposal and verifying its content are separate
   decisions. Set a review deadline, then verify the page under your reviewer ID.
3. **Connect an agent.** Search and read the wiki through the local MCP server.
   [Trusted Agent Access](#trusted-agent-access) lets you
   require fresh, human-verified evidence before the server returns a page.

![The Connections view shows two pages linking to Photo archive, which links to Backup plan and File naming.](https://raw.githubusercontent.com/HendrikReh/BundleWalker/master/pages/assets/okf-graph.png)

*If the backup policy changes, follow the incoming links to see which checklists
and notes may need another review.*

Each workspace keeps the exact bytes of accepted sources in `raw/` and
the editable [Open Knowledge Format (OKF)](https://github.com/open-knowledge-format/open-knowledge-format)
bundle in `wiki/`. You can open the wiki in any Markdown editor or explore
another OKF folder offline without creating a workspace.

Browsing and deterministic lint run locally. Ingestion, `ask` and semantic lint
can send content to your configured model provider. Choose a provider appropriate
for your sources.

## Project status

BundleWalker is designed for technical solo users. The current public beta is `0.11.0`.
BundleWalker runs on macOS and Linux. Windows is not supported.

BundleWalker records [OKF v0.3 provenance](docs/user-guide.md#okf-version-bundle-metadata-and-page-provenance)
on the pages it writes. New and materially revised
cited pages in 0.3 bundles use native footnotes. Older pages with numbered citations remain readable.
Workspace format stays at `1`. See the [changelog](CHANGELOG.md#v0110---2026-12-23)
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
uv tool install "bundlewalker==0.11.0"
bundlewalker --help
bundlewalker-mcp --help
bundlewalker-web --help
```

If you already have a virtual environment, activate it and install with pip instead.

```bash
pip install bundlewalker==0.11.0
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

Configure your MCP host to start a local `stdio` process bound to one
workspace. For an agent that only consults your wiki, use a reader mode
from the table below. Replace the workspace path with an absolute path
on the same machine.

<a id="trusted-agent-access-on-master"></a>

#### Trusted Agent Access

| What the agent needs | Launch mode |
| --- | --- |
| Browse the wiki offline, including drafts and overdue pages | `--read-only` |
| Use fresh, stable pages with human checks and a citation trail to verified originals | `--trusted` |

```bash
bundlewalker-mcp --workspace /absolute/path/to/workspace --trusted
```

For broader browsing, replace `--trusted` with `--read-only`. Both modes expose
only `search_concepts`, `read_concept` and `concept_evidence`. Neither can
change the wiki, approve proposals or call a model. The MCP host may still
send results to its own model. A workspace policy can further restrict what
`--read-only` returns.

**0.12.0 compatibility preview.** This checkout retains the eleven-tool default.
The published 0.11.0 package already supports `--read-only` and `--trusted`.
To let a host propose a Synthesis using the owner's
configured model, launch `bundlewalker-mcp --workspace /absolute/path/to/workspace
--prepare --allow-configured-model`. Use `--full-access` in place of
`--prepare` to let the host inspect pending reviews and request an owner
decision. Inspect the complete diff in the CLI or cockpit and decide there.
See [model grants and migration](docs/user-guide.md#explicit-mcp-roles).

**Compatibility warning.** The 0.11.0 standard launch without a role exposes
eleven tools unless the workspace requires a reader. It can select providers,
apply reviews and discard them. This launch remains available and deprecated
during the transition. Choose a role explicitly before upgrading.

**What happens when a page changes?** Suppose you verified a page that
requires two copies of each photo. Someone edits the Markdown outside
BundleWalker to say that one copy is enough. The digest changes and the
previous check moves into history.
The `read_concept` tool in trusted mode returns `insufficient_evidence` until
the new revision qualifies.
A digest detects changes. It cannot prove a claim is true or authenticate a reviewer.

**Use your agent.** [Set up the shared BundleWalker skill](https://github.com/HendrikReh/BundleWalker/blob/v0.11.0/docs/agent-skill.md)
for Codex, Claude Code, Antigravity or OpenCode. It teaches the agent to read
the supporting page, cite the source and explain when evidence is missing.

See [how to verify a page and set a workspace policy](docs/user-guide.md#trusted-agent-access),
the [standard MCP tool reference](docs/user-guide.md#tool-reference) and the
[MCP compatibility record](docs/mcp-compatibility.md). Host setup guides are
available for [Hermes Agent](docs/hermes-mcp-setup.md) and
[VS Code/Copilot](docs/vscode-copilot-mcp-setup.md).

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

- [**Read a folder**](docs/user-guide.md#explore-an-okf-bundle) opens an OKF bundle
  without changing it. Search custom concept types, inspect backlinks and evidence,
  and use **Health** to find stale pages. You can make a separate workspace copy.
- [**New workspace**](docs/user-guide.md#create-a-workspace-in-the-manager) creates a
  wiki from a template. Under **Add source**, [queue several files](docs/user-guide.md#import-several-files-in-the-browser)
  for individual review or [preview text from a PDF or web page](docs/user-guide.md#preview-a-pdf-or-web-page).
- **Add workspace** and **Browse…** let you bookmark an existing workspace. You can
  [search across selected workspaces](docs/user-guide.md#search-across-workspaces).
  The [workspace commands](docs/user-guide.md#workspace) share the same bookmarks.

Each workspace opens in its own tab. In the **Library**, read, edit and verify
pages, compare source versions, or download the visible wiki. **Health** shows broken links,
overdue reviews and unchecked pages. Use the CLI for full
backups, restores, repairs and upgrades. See the [local web cockpit guide](docs/user-guide.md#use-the-local-web-review-cockpit)
for the browser security model and troubleshooting.

## Understand reviewed writes

The CLI, standard MCP server and web cockpit share at most one pending review per workspace.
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

Inspect compatibility before copying or changing a workspace, back it up outside itself, and restore
only into a separate target. Request format upgrades explicitly.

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

| I want to… | Start here |
| --- | --- |
| Work through a complete example | [Tutorial](docs/tutorial.md) |
| Look up a command, review a proposal or troubleshoot | [User Guide](docs/user-guide.md) |
| Connect an agent and choose its access | [MCP guide](docs/user-guide.md#use-bundlewalker-through-a-local-mcp-host) · [Hermes](docs/hermes-mcp-setup.md) · [VS Code/Copilot](docs/vscode-copilot-mcp-setup.md) · [Tested hosts](docs/mcp-compatibility.md) |
| Protect a workspace or plan a larger deployment | [Compatibility and backups](docs/workspace-compatibility.md) · [Performance and capacity](docs/performance-and-capacity.md) |
| Get help or report a vulnerability | [Support](SUPPORT.md) · [Security](SECURITY.md) |
| Contribute or review a release | [Contributing](CONTRIBUTING.md) · [Release procedure](docs/maintainers/releases.md) · [Changelog](CHANGELOG.md) |
| Understand usage rights | [License](LICENSE) · [License scope](LICENSE-SCOPE.md) |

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
