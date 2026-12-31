# Changelog

All notable BundleWalker releases are recorded here.

## [Unreleased]

## [v0.12.0] - In preparation

This compatibility release introduces explicit MCP roles. Configure each host
before a later release makes the offline reader the default. Workspace format
`1` and the reviewed capacity remain unchanged.

### Added

- Explicit MCP preparation and owner handoff roles with separate grants for model
  selection, inline source transmission and semantic lint. The unconfigured
  eleven-tool launch remains available during the compatibility release.
- Model runs enforce request, tool, elapsed time and context limits. Clients can
  inspect usage counts. Optional local audit history supports inspection and deletion.

### Deprecated

- Starting MCP without a role or workspace policy still allows model use and direct
  review decisions. [Choose a role](docs/user-guide.md#explicit-mcp-roles) before
  the default changes in a later release.

### Changed

- The Library can show its first results while type counts load. Deterministic lint
  reads pages through checked directories and shares parsed citations across checks.
- The managed Library loads up to 100 summaries at a time and keeps your filters
  as you browse. Health pages through a single report. Evidence and Connections
  load linked pages on demand.
- Managed downloads now include up to 512 MiB of visible wiki files. Searches
  across workspaces read one workspace at a time. Standalone folder limits
  stay the same.
- Repeated searches reuse an in-memory index. Set `BUNDLEWALKER_CACHE_MIB=0`
  to disable caching. Reads that detect a concurrent edit can ask you to retry.
- Long operations queue per workspace. MCP clients can also request progress
  for search, evidence checks and deterministic lint.
- Current-only queries validate supporting pages and managed originals. The Library and
  command line explain missing deadlines, exclusions and changes to supporting evidence.
- Human checks bind supporting revisions. Trusted access requires a new check on a
  dependent page if the earlier evidence is unknown or has changed.
- Model reads can continue through long pages. A whole-page citation requires complete
  coverage of one revision.
- New reviews identify seven operations and recheck current-only evidence before
  acceptance. Resolve pending work before downgrading. Older reviews remain readable.

### Fixed

- Apply and recovery check for symbolic links added, removed or redirected
  after acceptance of a new review, even when the file contents are identical.
  A missing link target leaves the stale review available for inspection and discard.
- Current save and refresh withhold the answer if the newly created review
  has already gone stale. The review remains available to inspect and discard.
- `ask --show-evidence` reports the revisions and evidence checked with the answer.
- Current answers and reviews reject citations redirected by a newly added page
  in an older wiki, even when both possible targets are still eligible.
- Library filtering and revision checks stop between batches on cancellation.
  A disconnected ZIP download lets its writer finish cleanup before closing the file.
- The browser labels separate checks of cited pages and stops retrying expired cursors.
- Canceled workers stop waiting for the workspace lock and check for cancellation
  between batches of pages. The next request can proceed even if the caller exits.
- Current proposals check the rendered evidence graph for cycles and depth
  limits. Partial reads retain their eligibility checks. A deadline reached
  during final file checks prevents staging or acceptance.
- Workspace lint detects changes across originals. Semantic lint rechecks
  all model reads against one consistent view.
- Ordinary read-only browsing keeps otherwise eligible pages visible without
  a broken evidence trace when no workspace policy is set.
- The browser verifies cited line ranges against a consistent set of originals.
- Default read-only MCP Current search follows eligible local successors.
- Qualification checks the installed candidate's commit against the clean checkout.
- Current and Trusted reads reject gaps in citation numbering and ambiguous
  mixtures of numbered claims and footnotes. A concurrent change to an original
  can require a retry.
- A change to a page read by the model stops ingestion even if the new page
  cannot be parsed. Expiry during preparation leaves no pending proposal.
- The Library reloads its first page with the same filters when a stale tab
  becomes visible. Library and Health remain available if the originals
  directory is missing.
- When another session replaces a proposal during preparation, BundleWalker
  refuses to present the replacement as the result of the original request.
- Saved and unsaved questions now share the 20,000-character limit before
  a model is called.
- Review explains stale proposals and disables Apply even if a confirmation was open.
  It shows the saved summary and keeps the recorded kind in the details so maintenance
  actions no longer look like model requests.
- Library search keeps **Use current sources only** when you expand or filter matches.
- Source comparisons separate changed lines and mark missing final line breaks.
- Model-backed workflows reject changed page revisions, including edits between answering
  a question and preparing its Synthesis or refresh.
- The Evidence view of a page no longer scrolls sideways on a phone. The digest of an original
  text, and other long text without spaces, now breaks to fit the page.

## [v0.11.0] - 2026-12-23

The web cockpit says which version it is and from which commit it was built, so a bug report
can name both. Install with `uv tool install "bundlewalker==0.11.0"`.

### Added

- **About BundleWalker** in the header of the cockpit shows the version, the Git commit,
  the copyright and license, and the technical details that a bug report needs, with a
  button to copy them. Wheels and source distributions carry the commit they were built from.

### Fixed

- Closing a confirmation in the cockpit gives the keyboard focus back to the button that
  opened it.

### Upgrading

Workspace format `1` stays unchanged and no file is rewritten. The commands and the MCP tools
stay the same.

## [v0.10.0] - 2026-12-22

The web cockpit has one Library and one Health page, and shows on every page whether a
person has checked it. Lint and prepared reviews are much faster for a wiki with many
folders. Install with `uv tool install "bundlewalker==0.10.0"`.

### Changed

- The cockpit has one reader and fewer places to look. **Library** replaces Browse and
  Explore, **Health** replaces Lint and the health view of Explore, and **Add source**
  replaces New ingestion. Addresses of the earlier pages lead to the new ones.
- A page shows under its title whether a person has checked it, whether its review is due and
  whether it is retired. Verify, Edit, Refresh and the other actions stand there too, and the
  text, the connections and the evidence are three views of the same page.
- The Library filters by type, check, review date and status, and can list every match of a
  search instead of the best ten.
- Health runs its checks when you open it, groups the findings by problem, and links each one
  and each upkeep count to the pages it concerns.
- Applying, discarding, replacing a draft and downloading the wiki ask in a dialog that says
  what will happen. After a decision, the Library names the pages that changed.
- Lint and prepared reviews are much faster for a wiki with many folders. The time
  no longer grows with the square of their number.
- Reading pages with footnotes or a content-bound human verification again is faster.
  Unchanged pages are not parsed a second time by the same process.
- Asking a question and preparing or refreshing a Synthesis read the wiki fewer
  times. The answer that is shown comes from the same pages that its citations
  were checked against.
- The MCP server builds its tool schemas once instead of on every call.
- Typing in the search field of a large bundle no longer waits for the search.

### Fixed

- Search across workspaces shows a page whose title or ID is the search text first,
  even if 50 other pages match before it.
- A saved HTML file or web page without the optional `</head>` tag no longer
  previews as empty. The page title is left out of the extracted text.
- Comparing a long source with its replacement no longer keeps other requests to
  the workspace waiting.
- Search across workspaces shows the text around a match again on pages with letters
  such as “ß”. The excerpt could be empty or show another part of the page.
- Links in answers and pages keep the keyboard focus while you type elsewhere on
  the page.
- Preparing a refresh in the cockpit opens the review only after confirming that it
  is the pending one. If another review is pending, the page says that the status
  could not refresh, as it does for an ingestion.

### Upgrading

Workspace format `1` stays unchanged and no file is rewritten. Bookmarks to the earlier
pages of the cockpit open the new ones. The commands and the MCP tools stay the same.

## [v0.9.0] - 2026-12-18

Give your agent read-only access to a reviewed local wiki. Install with
`uv tool install "bundlewalker==0.9.0"` and configure your MCP host to run
`bundlewalker-mcp --workspace /absolute/path/to/workspace --trusted`.

### Trusted Agent Access

- `--trusted` returns stable, fresh pages with a human check on the current
  content and a citation trail to checked originals. When evidence falls
  short, the reader reports `insufficient_evidence` and explains why.
- `--read-only` also allows broader browsing, including drafts and overdue
  pages by default. Both modes expose only `search_concepts`, `read_concept`
  and `concept_evidence`. Neither can change the wiki or call a model.
- The [shared skill](https://github.com/HendrikReh/BundleWalker/blob/v0.9.0/docs/agent-skill.md)
  helps Codex, Claude Code, Antigravity and OpenCode cite sources and
  explain gaps in the evidence.

### Upgrading

Workspace format `1` stays unchanged. New human checks bind to page content.
If a page changes, its old check moves into history. Verify older pages and
their cited sources again before relying on them in trusted mode.
The optional `[agent_policy]` table sets workspace requirements. Clients
through 0.8.0 reject that table, so use launch flags for shared workspaces
that older clients still open. See the
[trusted reader guide](https://github.com/HendrikReh/BundleWalker/blob/v0.9.0/docs/user-guide.md#trusted-agent-access).

## [v0.8.0] - 2026-12-18

Run `bundlewalker-web` outside a workspace and choose **Open OKF bundle** to
explore a folder offline, or **New workspace** to start a wiki. Existing
workspaces stay on format `1` and need no migration.

See the [Explorer guide](https://github.com/HendrikReh/BundleWalker/blob/v0.8.0/docs/user-guide.md#explore-an-okf-bundle)
for the graph, evidence and health views. Web preview contacts the site you choose.
Check extracted text before preparing an ingestion.

### Added

- Open standalone OKF folders offline, follow links and citations, filter health findings
  and create a separate workspace from a checked file preview.
- Edit, verify and manage the lifecycle of supported pages through Review. Compare
  source versions, inspect affected pages and check original evidence by digest.
- Search selected workspaces, export the visible wiki as a portable ZIP and preview
  PDF, saved HTML or public HTTPS text before ingestion.
- Choose **New workspace** in the local workspace manager to create and bookmark a wiki.
  Pick a parent folder and one of the five conventions templates, preview the destination,
  and choose whether to favorite or open the workspace. Creation works offline.
- Queue several Markdown or text files in the browser. Review each new source separately,
  pause or cancel the rest, and retry or skip individual failures. The queue skips
  previously accepted content before calling a model.

### Fixed

- When two processes try to initialize the same workspace, a failed attempt could overwrite
  or delete files created by the other. The initializer now creates each top-level entry
  exclusively and tracks which entries it owns during cleanup.

## [v0.7.0] - 2026-12-17

Run `bundlewalker-web` outside a workspace to open the workspace manager. Existing
workspaces stay on format `1` and need no migration.

### Changed

- **License change.** Starting with 0.7.0, the
  [BundleWalker Noncommercial License](https://github.com/HendrikReh/BundleWalker/blob/v0.7.0/LICENSE)
  applies to project-owned software and documentation. Commercial use requires separate
  permission. Copies released under the GPL through 0.6.0 retain their terms. The CC0 presets
  and IBM Plex font licenses are unchanged.

### Added

- Choose **Add workspace** and **Browse…** to select an existing workspace folder,
  or enter its full path. Search and rename bookmarks, star favorites and open workspaces
  in separate tabs. Each workspace keeps its own pending review.
- Use `bundlewalker workspace add`, `list`, `open` and `remove` to manage the same
  [local bookmarks](https://github.com/HendrikReh/BundleWalker/blob/v0.7.0/docs/user-guide.md#manage-workspace-bookmarks)
  from the CLI. Removing a bookmark leaves the workspace files intact.

## [v0.6.0] - 2026-12-16

Workspace format `1` stays, and nothing has to be migrated. Before the upgrade, read under
**Changed** what happens to a pending review when other programs keep files in `wiki/`. Before
the first write, keep a verified backup. Older versions can misinterpret native footnotes.
Follow [workspace compatibility](docs/workspace-compatibility.md) before downgrading.

### Added

- Check OKF v0.3 structure with `lint --okf`, inspect provenance with `ask --show-evidence`
  or the `concept_evidence` MCP tool, and opt into `ask --current-only`. The web interface
  also shows evidence and relationships. Computations are displayed as data only.
- Read flexible metadata, custom concept types and Markdown footnotes alongside numbered
  citations. Plain Markdown stays outside discovery and is protected from replacement.

- Added `bundlewalker workspace repair [PATH]`. It moves transaction state that recovery refuses
  to `.bundlewalker/quarantine/`, deletes nothing, and puts back a wiki directory that an
  interrupted apply had moved aside. `doctor` and the errors of the command line name it.
- Added a `Detail:` line under the errors of the command line. It gives the cause, for example
  which draft is invalid, which file cannot be read, or why a repair was refused. MCP tool errors
  and web responses do not carry it.
- Added a diagnostic log that is off by default. `bundlewalker --debug COMMAND`, or
  `BUNDLEWALKER_DEBUG=1` for all three programs, writes the failure behind an error and its
  traceback to standard error. The log never contains provider responses and does not turn on the
  logs of other libraries.
- Added `--version` to `bundlewalker`, `bundlewalker-mcp`, and `bundlewalker-web`.
- Added `bundlewalker-web --no-browser`. It prints the URL of the cockpit instead of opening a
  browser. On some systems a browser is started with that URL, and the single-use secret in it,
  on a command line that every account of the machine can read.

### Changed

- The web cockpit has a new look. It takes its colours from the BundleWalker logo, shows the mark,
  and follows the system's light or dark mode. The navigation stands at the top, marks the open
  page, and says on every page when a proposal waits for a decision. Lint counts its findings by
  severity. The routes and the API are unchanged.
- The web cockpit uses IBM Plex Sans, Serif, and Mono, so it looks the same on every system. The
  fonts ship with the package, unchanged and under the SIL Open Font License 1.1; the cockpit loads
  nothing from another host. The package license expression is now
  `GPL-3.0-or-later AND CC0-1.0 AND OFL-1.1`.
- Browse is now a reader: the list of concepts stays beside the open concept, and so does a
  search. The list groups concepts by type. A concept shows its type and last update, and its
  citations, links, tags, and metadata stand in a margin beside its text. A marker such as `[1]`
  leads to its citation.
- Review shows each page of a proposal formatted, as it would be, with the changes marked in the
  text. The exact diff of the page and of the whole proposal stay one step away. The formatted view
  is made from the diff, states how many changed metadata lines it leaves out, names the address of
  every link and image, and gives way to the exact diff when the two do not fit. Apply and Discard
  stay in view, and a long line of a diff wraps instead of widening the page.
- Moved the produced Open Knowledge Format from v0.1 to v0.3 as an additive step. Every page that
  BundleWalker writes now records `generated` (`by: bundlewalker/<version>`, `at`) and, when it
  has citations, a `sources` list derived from them. The `timestamp` key is still written.
- New and materially revised cited pages in 0.3 bundles use stable footnote IDs. Unversioned,
  0.1 and 0.2 bundles keep numbered citations by default. Existing proposals retain their
  reviewed bytes. Edits preserve curated indexes and unowned metadata.
- `wiki/index.md` may now start with a bundle metadata frontmatter block. Index regeneration keeps
  it byte for byte, deterministic lint accepts it, and newly initialized workspaces declare
  `okf_version: "0.3"` there.
- Kept workspace format `1` with no migration. Existing workspaces and pages stay valid and are not
  rewritten; a page gains the new fields at its next accepted write, and an equivalent Synthesis
  refresh remains a no-op for pages written by any release.
- Documented the downgrade effects for release `0.5.0` and earlier in the workspace compatibility
  policy, and pointed active documentation at the specification's current repository.
- What other programs keep in `wiki/` is no longer part of the wiki: every entry whose name starts
  with a dot, at any depth, and the files that operating systems add, such as `.DS_Store` and
  `Thumbs.db`. It is not read, searched, linted, or indexed, a link into it is not checked, a
  change to it leaves a pending review valid, and an apply carries it over as it is at that moment.
  Before, one Markdown file of an Obsidian plugin, or a `._*` file that macOS writes on exFAT
  drives, made every command fail, and a `.DS_Store` written by Finder made a review stale.
  After the upgrade:
  - a pending review that was prepared in a wiki with such entries is stale; discard it and prepare
    it again;
  - `lint` may report the wiki's index as stale until the next applied change removes its line for
    a directory such as `.obsidian/`; an `index.md` that an earlier version wrote into that
    directory can be deleted.
- A configuration whose directories get in each other's way is refused when it is loaded:
  `raw_dir` in or equal to `wiki_dir` or the other way round, `conventions_file` in `wiki_dir`, or
  any of them in `.bundlewalker/`. Reviews and backups of such a workspace failed later.
- The model library is now `pydantic-ai-slim[anthropic,google,openai]` instead of `pydantic-ai`. The
  provider packages for OpenAI, Anthropic, and Google models stay. 30 packages that BundleWalker
  never imported are gone, among them Logfire, the PydanticAI command line, and its MCP client. A
  program that relied on one of them arriving with BundleWalker must now install it itself.
- The model library must be version 2.79 or later, and the MCP SDK 1.30 or later. This brings new
  major versions of the OpenAI and Anthropic packages.
- An answer of an Anthropic model may be as long as the model allows. The model library used to set
  a limit of 4,096 tokens, which cut off a long proposal.
- Windows is listed as not supported instead of experimental. BundleWalker does not start there,
  because its file locking needs a POSIX interface. The CI job that always failed is gone.
- An operation waits at most 30 seconds for a workspace that another BundleWalker process is using.
  Then it ends with `workspace is busy; try again`: exit code `1` on the command line, and the new
  retryable error code `workspace_busy` for MCP tools and the web API (HTTP 503). It used to wait
  without end.
- A model that cannot be set up is a configuration error that names the missing variable (exit code
  `2`, HTTP 400). `ingest` ended in a traceback, and the other commands reported a failed model
  call. A model call that fails says why: rejected credentials, unknown model, rate limit, rejected
  request, provider error, unreachable provider, or unusable output. The `retryable` flag of the
  API error is false where trying again cannot help.
- One wiki file without valid front matter no longer stops MCP reads and the web cockpit. Reads
  leave it out, `workspace_status` and the web workspace response count it in the new field
  `invalid_documents`, and the cockpit links to Lint. The commands that run a model stop before the
  call and say `a wiki file is not a valid OKF document; run lint to find it`.
- Citation markers and the `# Citations` heading are read from the parsed Markdown. Code is left
  alone, so `rows[0]` in a code block no longer fails an ingestion after the model has run, and a
  draft is no longer cut off at a `# Citations` line in its code. `\[1\]` writes a bracketed number
  that is no marker. Documents that passed before still pass.
- MCP resource errors carry the bounded public message after the error code.
- The MCP server and the web cockpit keep answering while they work on a large wiki. A lint of 1,000
  to 4,000 documents stopped every other request for 1.5 to 4 seconds; a ping sent during it is now
  answered within about 60 ms.
- Checked the installed package through the client of MCP SDK 1.30: all ten tools, the resources,
  and a restart with a pending review. The certification of Visual Studio Code with GitHub Copilot
  dates from `0.4.0rc2` and was not repeated.
- Commands that run no model start without the model library. `bundlewalker lint` in a new workspace
  takes 0.18 s where it took 0.69 s on the machine that measured it.
- Work on a large wiki is faster. Front matter and Markdown are parsed once for each text, not on
  every pass: an ingestion into a wiki of 1,000 documents parsed front matter about 13,000 times
  from its preparation to its apply, and now about 1,000 times. What is remembered is found by
  content, never by path or time, and limited to about 100 MiB. Reading one concept reads one
  file, reviews are compared without copying the wiki, and a repeated lint follows links by their
  text.
- Front matter is parsed about six times as fast, with libyaml, which most installations of PyYAML
  contain. Where libyaml reads a text differently from PyYAML's own parser, that parser still
  decides, so the same pages are valid as before.
- The benchmark harness of a repository checkout names the step and the reason when a run fails. It
  printed only the type of the error. It reads the Git commit before it measures, not after.
- The reviewed envelope is now the Large profile: 5,000 knowledge documents, approximately 50 MiB
  of wiki content, and a 100,000-character ingestion source. It was the Medium profile of 1,000
  documents. New evidence from this release, measured on the same four macOS and Linux reference
  environments, meets every Large target in all four; see the performance and capacity
  documentation. Remote-model latency stays excluded.

### Fixed

#### Commands that run a model

- Fixed questions, refreshes, ingestions, and semantic lint being able to fail after 50 requests
  although a Claude 5 model had answered. Newer versions of the model library take the answer of
  these models as text, and a text does not end the run when the model asks to read a page in the
  same reply. Every model now hands in its answer by calling a tool. `0.5.0` has the same problem
  when it is installed with a current model library.

#### Reviews and recovery

- Fixed recovery deleting what was written into the wiki after an interrupted apply, together with
  the applied change. It now refuses such a wiki and touches neither tree; `workspace repair` keeps
  the wiki as it is and sets the old one aside.
- Fixed several ways for an interrupted process, or a file such as `.DS_Store` in
  `.bundlewalker/transactions/`, to lock a workspace out of every later command. A review is now
  staged in `.bundlewalker/scratch/` and enters and leaves transaction storage in one rename.
- Fixed a pending review whose staged files or records are damaged making every command fail. It is
  reported as stale and can be discarded; one whose records are damaged is shown without a diff. A
  review whose manifest cannot be read ended even `workspace repair` in an unexpected error, and is
  now set aside by it.
- Fixed an apply locking the workspace when the raw source of an earlier ingestion had been deleted
  or edited, when its own raw source cannot be stored, or when the system refuses to move the wiki.
  The check comes before the review is accepted now, and the `Detail:` line gives the reason.
- An apply in which a step fails says whether the change is in the wiki or was undone. The error
  said only that the `filesystem state was recovered`.
- Fixed the workspace being without its `wiki/` directory while the old tree was checked, for about
  100 ms with 1,000 documents. Two renames, one right after the other, now take about 0.1 ms at any
  size. An interrupted apply that was putting an edited wiki back no longer leaves half of it.
- Fixed every applied change deleting what had been written into `wiki/log.md` by hand: an
  introduction, a paragraph, a list with dashes, the second line of an entry.
- Fixed reviews of ingestions, backups, and restores failing on volumes without hard links, such as
  exFAT drives, and on volumes that cannot flush a directory, as some network shares cannot. Files
  with an accent in their name no longer stay in `.bundlewalker/scratch/` on an exFAT drive.
- On macOS, a review has the drive write its cache down before a step that relies on what was
  written before, so that a power failure cannot leave a review or a new wiki with empty files.

#### Reading and lint

- Fixed front matter with an impossible date such as `2026-02-30`, an integer too long to convert,
  or values nested hundreds of levels deep making every command fail. Such a file is an invalid
  document that lint names.
- Fixed a wiki folder that cannot be read being passed over as if it were empty, and ending `lint`
  in a traceback. Lint reports it, browsing counts it among the invalid documents, and the commands
  that run a model stop before the call.
- Fixed a wiki that becomes unreadable while an answer is checked being reported as a failed model
  call. A Synthesis that cannot be written as a document is named when its refresh is asked for.
- Fixed a NUL character, or one that cannot be encoded, in a stored or configured path ending
  commands in a traceback. Concept IDs and relative paths are checked by one rule in all interfaces
  and in transaction records.
- Fixed lint reading `bundlewalker.toml` again to find the raw directory, so that a configuration
  that changed while a review was being prepared could fail the review with `SOURCE001`.
- A document that begins with a byte-order mark is reported as that. Lint said `missing
  frontmatter`, although every editor shows the front matter and none shows the mark.
- Fixed Python 3.14 taking a file or folder that may not be looked at for a missing one. A
  document in a folder that may not be entered was left out of the wiki without a word, and a
  raw folder that cannot be read let an ingestion go on to the model call. Every Python version
  now reports these as on Python 3.13.

#### Web cockpit

- Fixed the cockpit opening Browse when it is started while a proposal waits for a decision. It opens
  the proposal, as the user guide says.
- Fixed the cockpit showing the front matter of a concept as running text above it. A concept shows
  its description and tags, and **Metadata** opens all of its front matter as it is in the file.
- Fixed the cockpit answering 500 for a review whose summary or documents mention file paths,
  endpoints, URIs, or HTML.
- Fixed web lint failing for a concept whose file name contains a backslash or a control character.
  A response that the server cannot represent is a server fault with a diagnostic ID, not an
  invalid request.
- Fixed the cockpit repeating every failed read three times in silence, and stopping all reading and
  writing when the computer lost its network connection.

#### Command line, backup, and restore

- Fixed `workspace backup` reporting success without what is in a folder that it cannot read. It
  stops and names the folder, or the file that it fails at: one that changes during the backup,
  that cannot be read, or whose name no archive can hold.
- `workspace restore` puts the restored workspace in its place in one step, also where an empty
  directory is, and names the cause of a failure. Both commands accept a path through a symbolic
  link, such as `/tmp` on macOS, and take less time. Archives are the same as before.
- Fixed the command line ending in a traceback where the file system refuses something, such as a
  folder without permission, a full disk, or an archive that is cut short while it is read. The
  `Detail:` line gives the reason that the system gave. Some errors named a symbolic link that did
  not exist, or no reason at all.
- Fixed `workspace restore` ending in a traceback for an archive whose ZIP directory is damaged in a
  certain place. It is refused like any other damaged archive.
- Fixed a large file being read into memory as a whole. `ingest` refuses one before it reads it, and
  the files of a wiki are hashed in pieces.
- Fixed `doctor` reporting `FAIL mcp.entrypoint` when BundleWalker was started by its absolute path.

### Security

- Updated the locked packages with known vulnerabilities: 12 for Python, among them `certifi`,
  `mcp`, `pydantic-ai-slim`, and `pyjwt`, and the 7 for the frontend that were rated high or
  critical. Of those 7, only React Router is part of the cockpit that is installed.

## [v0.5.0] - 2026-07-30

- Added the local `bundlewalker-web` review cockpit for one workspace, with Browse, Ask, lint,
  pasted or single-file ingestion preparation, synthesis and refresh preparation, exact diff
  inspection, Apply, Discard, and MCP-to-web pending-review handoff.
- Added loopback-only `127.0.0.1` serving with single-use bootstrap exchange, in-memory sessions,
  exact Host/Origin and CSRF enforcement, packaged same-origin browser assets, accessibility
  coverage, real-browser journeys, and standard-install artifact gates.
- Added the frontend contributor and release toolchain, reproducible generated assets, canonical
  Python-to-TypeScript contract fixtures, dependency auditing, and complete browser dependency
  notices. Local verification and required CI passed across supported Ubuntu 24.04 and macOS 15
  on Python 3.13 and 3.14, including frontend/browser, dependency audit, distribution build and
  packaged-asset validation, and all eight clean wheel/sdist install smokes. The separate CodeQL
  analysis also passed.
- Included all tracked historical `.bundlewalker` fixture data in source distributions while
  excluding untracked fixture files.
- Separated current dependency-floor validation from the immutable `0.4.0rc3` lock-resolution
  evidence so compatible post-release dependency updates can pass CI.

## [v0.4.0] - 2026-07-25

- Promoted the verified `0.4.0rc3` candidate to the `0.4.0` public beta without changing product
  behavior or third-party dependencies.
- Updated first-party package identity, the development-status classifier, installation examples,
  and active project documentation for the public-beta boundary.
- Preserved the production-installed rc3 lifecycle evidence and all earlier release provenance.

### Validation

- Completed the live production-installed lifecycle rehearsal for `0.4.0rc3` on all four
  supported macOS/Linux and Python 3.13/3.14 environments, and recorded inspected production-PyPI
  workspace, archive, doctor, and installed MCP evidence.

## [v0.4.0rc3] - 2026-07-24

- Reorganized active documentation around a newcomer-first README, guided tutorial, canonical
  user reference, focused specialist guides, and consistent project-policy navigation.
- Added a Visual Studio Code/GitHub Copilot MCP setup guide and an auditable host-compatibility
  record covering discovery, deterministic tools, exact-ID discard and apply, restart persistence,
  resources, provider boundaries, and the macOS-only certification scope.
- Added a manual, production-installed lifecycle rehearsal workflow for the supported macOS/Linux
  and Python 3.13/3.14 matrix, with black-box workspace lifecycle and installed MCP discovery plus
  sanitized evidence artifacts. This automation does not itself claim that the live release gate
  has passed.
- Completed the live production-installed lifecycle rehearsal for `0.4.0rc2` on all four supported
  macOS/Linux and Python 3.13/3.14 environments, and recorded independently inspected workspace,
  archive, doctor, and installed MCP evidence.

### Changed

- Resolved direct dependency `pydantic-ai` to `2.16.0`.
- Resolved direct dependency `typer` to `0.27.0`.
- Resolved direct development dependency `ruff` to `0.15.22`.
- Updated the shared publishing-action pin `pypa/gh-action-pypi-publish` to `v1.14.1` in both
  TestPyPI and production-PyPI workflows.

## [v0.4.0rc2] - 2026-07-21

### Fixed

- Excluded the `uv`-created `dist/.gitignore` marker from production distribution selection so
  exact-artifact validation counts and checks only the wheel and source archive. The immutable
  `v0.4.0rc1` workflow failed at this pre-upload check and was not rerun or published.

## [v0.4.0rc1] - 2026-07-21

### Added

- Added a tag-gated, human-approved, OIDC-only production-PyPI workflow that builds once,
  verifies exact production filenames and SHA-256 digests, and creates the GitHub prerelease from
  the same artifacts.
- Published reviewed four-environment benchmark evidence and the conservative Medium envelope:
  1,000 knowledge documents, approximately 10 MiB of wiki content, and a 50,000-character
  ingestion source. The evidence excludes remote-model latency and remains limited to its named
  reference environments; see the performance and capacity documentation.
- Added the offline, read-only `bundlewalker doctor` health check with stable remediation,
  automation-friendly exit behavior, and explicit redacted JSON support reports.
- Added a reproducible synthetic benchmark foundation, a scheduled/manual supported-platform
  evidence workflow, and its measurement methodology.

### Changed

- Clarified that post-creation report failures retain the owner-only partial support-report target
  so automatic pathname cleanup cannot delete an unrelated replacement.
- Hardened TestPyPI post-upload verification with six bounded exponential installation attempts
  while preserving permanent failures and immutable-version safety.

## [v0.4.0a2] - 2026-07-19

### Added

- Added required macOS/Linux CI for Python 3.13 and 3.14 plus visible experimental Windows jobs.
- Added verified wheel and source-distribution builds, artifact installation smoke tests,
  dependency auditing, CodeQL, and Dependabot.
- Added public security and support policies, complete package metadata, and an OIDC-only
  TestPyPI publishing rehearsal.
- Added workspace status with explicit compatibility, readability, writability, and upgrade
  availability reporting, without creating state for unsupported future formats.
- Added verified workspace backup and restore commands with archive integrity checks and safe
  lifecycle boundaries.
- Added historical compatibility fixtures for clean, pending-review, future-format, invalid, and
  interrupted-workspace states.
- Added abrupt-termination recovery evidence for prepared, accepted, raw-persisted, swapping, and
  new-live transaction phases, including idempotent second recovery.

### Changed

- Adopted package-aligned versioning through the public-beta release-foundation rehearsal.
- Made installed distribution metadata the runtime package-version source.
- Made workspace upgrades explicitly backup-first, with rollback safety and clear handling for
  current, unsupported, and failed upgrade states.

## [v3] - 2026-07-18

### Added

- Licensed BundleWalker's application code, tests, documentation, and internal prompts under
  GPL-3.0-or-later.
- Dedicated the five convention preset resources under CC0-1.0 so their copied scaffolding does
  not restrict generated workspaces.
- Added path-specific license documentation, PEP 639 distribution metadata, official-text
  fingerprint checks, and repository-wide GPL source-header enforcement.

### Changed

- Published the first explicitly licensed BundleWalker release as Python package `0.3.0` without
  changing CLI or MCP behavior.

## [v2] - 2026-07-18

### Added

- Added a local MCP `stdio` server that exposes one workspace through bounded resources and ten
  strict tools.
- Added separate MCP prepare, inspect, apply, and discard operations for review-first writes.
- Added coarse MCP progress reporting and cancellation support for model-backed operations.

### Changed

- Routed CLI and MCP delivery through one workspace-bound application facade with serializable
  contracts and bounded public errors.
- Made prepared reviews durable across CLI and MCP process restarts while preserving one pending
  review per workspace.
- Expanded the user and contributor documentation for MCP setup, review recovery, and adapter
  boundaries.

### Security

- Hardened transaction compatibility checks, authenticated recovery, raw-source link accounting,
  and fail-closed handling of ambiguous post-commit states.
- Kept MCP workspace selection at process startup and prohibited MCP tool inputs from accepting
  local workspace or source paths.

## [v1] - 2026-07-16

- Initial local, review-first CLI release.
- Added immutable raw-source ingestion, deterministic proposal validation, complete review diffs,
  cited questions, saved and refreshed Syntheses, offline lint, and recoverable transactions.
- Added configurable conventions and presets for personal, agent, software, and research knowledge
  workspaces.

[Unreleased]: https://github.com/HendrikReh/BundleWalker/compare/v0.12.0...HEAD
[v0.12.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.11.0...v0.12.0
[v0.11.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.10.0...v0.11.0
[v0.10.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.9.0...v0.10.0
[v0.9.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.8.0...v0.9.0
[v0.8.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.7.0...v0.8.0
[v0.7.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.6.0...v0.7.0
[v0.6.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.5.0...v0.6.0
[v0.5.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.4.0...v0.5.0
[v0.4.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.4.0rc3...v0.4.0
[v0.4.0rc3]: https://github.com/HendrikReh/BundleWalker/compare/v0.4.0rc2...v0.4.0rc3
[v0.4.0rc2]: https://github.com/HendrikReh/BundleWalker/compare/v0.4.0rc1...v0.4.0rc2
[v0.4.0rc1]: https://github.com/HendrikReh/BundleWalker/compare/v0.4.0a2...v0.4.0rc1
[v0.4.0a2]: https://github.com/HendrikReh/BundleWalker/compare/v3...v0.4.0a2
[v3]: https://github.com/HendrikReh/BundleWalker/compare/v2...v3
[v2]: https://github.com/HendrikReh/BundleWalker/compare/v1...v2
[v1]: https://github.com/HendrikReh/BundleWalker/tree/v1
