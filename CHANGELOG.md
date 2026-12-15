# Changelog

All notable BundleWalker releases are recorded here.

## [Unreleased]

- Fixed transaction recovery, pending-review lookup, and `doctor` reading `.DS_Store`,
  AppleDouble `._*`, `Thumbs.db`, and similar operating-system files in
  `.bundlewalker/transactions/` as tampering that blocks the workspace.
- Fixed two ways an interrupted process could lock a workspace out of every later command. A
  review is now staged in `.bundlewalker/scratch/` and enters transaction storage complete, in one
  rename; a finished transaction leaves it in one rename before its files are deleted. Leftovers
  in `scratch/` are disposable and removed by the next command.
- Changed a pending review whose staged files or stored records are damaged to be reported as
  stale and discardable instead of failing every command. A review whose records are damaged is
  shown without a diff.
- Added `bundlewalker workspace repair [PATH]`. It moves transaction state that recovery refuses
  to `.bundlewalker/quarantine/` without deleting anything and puts back a wiki directory that an
  interrupted commit had moved aside. `doctor` and CLI transaction failures now name it.
- Fixed the local web cockpit answering 500 for ordinary technical text. A review whose summary
  or documents mention file paths, endpoints, URIs, or HTML is shown and can be applied or
  discarded in the browser; the cockpit no longer scans that text for paths.
- Fixed web lint failing for a concept whose file name contains a backslash or a control
  character, and a response the server cannot represent being reported as an invalid request.
  It is now a server fault with a diagnostic ID.
- Fixed `ingest` ending in a traceback, the web API answering 500, and MCP answering
  "BundleWalker operation failed" when the selected model cannot be set up. `ask` and
  `lint --semantic` reported the same situation as a failed model call. A missing provider
  variable, an unknown model name, or a missing provider package is now a configuration error
  (exit code `2`, HTTP 400) that names the missing variable.
- A failed model call now says what kind of failure it was: rejected credentials, unknown
  model, rate limit, rejected request, provider error, unreachable provider, or unusable
  output. Provider responses are still never shown. The `retryable` flag of the API error
  is no longer always true: it is false where trying again cannot help.
- The command line now prints a `Detail:` line under an error with the underlying cause, for
  example which draft is invalid or why a repair was refused. MCP tool errors and web
  responses do not carry it.
- Added a diagnostic log that is off by default. `bundlewalker --debug COMMAND` or
  `BUNDLEWALKER_DEBUG=1` writes the underlying failure and its traceback to standard error;
  the variable also works for `bundlewalker-mcp` and `bundlewalker-web`. The log never contains
  provider responses and does not turn on the logs of other libraries.
- Fixed one wiki file without valid front matter making the MCP status, resource listing,
  resource reads, and search, and the web cockpit as a whole, fail with "knowledge bundle
  operation failed". Reads now leave such a file out; `workspace_status` and the web workspace
  response count it in a new `invalid_documents` field, and the cockpit links to Lint. `ask`,
  `ingest`, and the other model-backed commands now stop before the model call and say
  `a wiki file is not a valid OKF document; run lint to find it`.
- Fixed a wiki file whose front matter holds an impossible date such as `2026-02-30`, an
  integer too long for Python to convert, or values nested hundreds of levels deep making
  every command fail with an unexpected error, lint included. Such a file is now an invalid
  document like any other, and lint names it.
- MCP resource errors now carry the bounded public message after the error code.
- Reading the wiki is about five times faster: a document's Markdown is parsed for links
  only by the commands that need the links (lint and the agent's read tool), no longer on
  every scan.
- A process parses front matter and Markdown once per text instead of on every pass over
  the wiki. Preparing, showing, and applying one ingestion on a 1,000-document wiki parsed
  front matter about 13,000 times and Markdown about 3,000 times; now about 1,000 times
  each. The MCP server and the web cockpit answer repeated reads and lints of unchanged
  files from memory. What is remembered is found by content, never by path or modification
  time, and is limited to about 100 MiB.
- Reading one concept reads one file. The MCP concept resource, the web concept page, and
  the agent's read tool scanned the whole wiki for every read.
- Comparing the live wiki with a review no longer copies the whole wiki first: a wiki
  without symbolic links is hashed where it is. Applying one review made five such copies.
- Fixed a wiki directory that cannot be read being hashed as if it were empty. It now fails
  the check, so its content can never be missed when a review is compared or applied.
- Applying a review reads the staged proposal, the live wiki, and the live concepts once
  before it accepts the review, no longer twice. An edit made to the live wiki after that
  is still found after the swap, which then puts the edited wiki back.
- Preparing a review reads the live wiki once to validate the proposal and to render all
  of its drafts. It was read again for every draft, so a proposal with eight drafts read
  the whole wiki nine times.
- The MCP server and the web cockpit keep answering while they read or write a large wiki.
  All of that work ran on the one thread that answers requests, so a lint, a review
  preparation, or an apply stopped every other request, ping, and cancellation until it was
  done: 1.5 to 3 seconds for a lint of 1,000 documents. It now runs on a worker thread, one
  piece at a time for a workspace, and a ping sent during that lint is answered within
  about 60 ms. The command line works as before.
- An operation no longer waits without end for a workspace that another BundleWalker process
  is using. After 30 seconds it ends with `workspace is busy; try again` and can be run again:
  exit code `1` on the command line, and the new retryable error code `workspace_busy` for MCP
  tools and the web API (HTTP 503). Before, a process that hung while it held the workspace
  lock stopped every other command, the MCP server, and the cockpit until it was ended.
- The web cockpit reports a failed request at once. It repeated every failed read three times
  in silence, so a missing concept or a server fault appeared after about seven seconds. Only
  a busy workspace is now asked for once more.
- Fixed the web cockpit stopping all reading and writing when the computer lost its network
  connection, until the connection came back. Its server is on the same machine.
- Applying a review no longer leaves the workspace without its `wiki/` directory while the old
  tree is checked. The old wiki is moved out and the new one moved in by two renames, one right
  after the other; the last check of the old tree now comes before them. With 1,000 documents
  the directory was missing for about 100 ms, growing with the size of the wiki, and an editor,
  a file watcher, or another BundleWalker process that looked then found no wiki. It is now
  missing for about 0.1 ms at any size.
- Fixed an apply restarting itself from inside its own failure when the operating system
  refuses to rename the wiki directory: about 240 attempts over several seconds, ending in an
  error message of some 50,000 characters. It now fails once and names the cause. The review
  stays accepted, and the next command completes it once the cause is gone.
- Fixed files that other programs keep in `wiki/` being read as part of the wiki. A Markdown
  file that an Obsidian plugin brings along, or a `._*` companion file that macOS writes on exFAT
  and network volumes, was read as a concept; being none, it made every read and every write of
  the workspace fail. A note in Obsidian's bin stayed a concept of the wiki. A directory such as
  `.obsidian/` received an `index.md` and a line in the wiki's index, and lint reported what it
  held. An entry below `wiki/` whose name starts with a dot, and a file that an operating system
  adds, is now not part of the wiki at any depth: it is not read, listed, searched, linted, or
  indexed, and a link into it is not checked. An `index.md` that an earlier version wrote into
  such a directory can be deleted. The wiki's own index loses its line for the directory with
  the next applied change; until then `lint` reports that index as stale.
- Fixed a pending review becoming stale, so that the model run had to be repeated, whenever
  another program touched a file of its own in `wiki/`: Finder writing a `.DS_Store`, Obsidian
  saving its layout, an editor creating a swap file. A lock file that Emacs keeps beside an
  unsaved document stopped every preparation. Entries whose names start with a dot, and the
  files that operating systems add, are now no part of a review: it is prepared without them,
  and only a change to the wiki itself makes it stale. An apply copies them into the new wiki as
  they are at that moment, where it used to put back the copies from the time of preparation.
  A review that an earlier version prepared in a wiki holding such entries is reported as stale
  after the upgrade; discard it and prepare it again.
- Fixed bracketed numbers in code being read as citation markers. An index such as `rows[0]` in
  a code span or a code block failed the citation check of a proposal, an answer, or a wiki
  document, so an ingest of a text about arrays ended in `citation number exceeds supported
  limits` after the model had run. A draft whose code block showed a line `# Citations` was cut
  off at that line without a word. Markers and the heading are now read from the parsed
  Markdown: code is left alone, and `\[1\]` writes a bracketed number in the text that is not a
  marker. Citations added to a body that ends in a code block which was never closed now follow
  the closed block instead of becoming part of it. Documents that passed before still pass: a
  citation whose only marker stands in code counts as marked, and citations below a code block
  that was never closed are read as they were.
- Changed commands that run no model to start without the model library, whose import took
  more than half of every start, `--help` included. The MCP and web servers start as much
  sooner; they import the library on a worker thread ahead of their first model run, so that
  the import keeps no other request waiting.
- Changed the dependency on the model library from `pydantic-ai` to
  `pydantic-ai-slim[anthropic,google,openai]`. An installation keeps the provider packages that
  it had, for OpenAI, Anthropic, and Google models, and loses 30 packages that BundleWalker
  never imported: Logfire and its OpenTelemetry exporters, the PydanticAI command line, its
  evaluation tools, and its MCP client. Logfire also registered a Pydantic plugin that every
  process loaded, whether a model ran or not. With both changes, `bundlewalker lint` in a new
  workspace takes 0.18 s where it took 0.69 s on the machine that measured it, and a
  model-backed command starts 0.3 s sooner. Another program that relied on one of those
  packages arriving with BundleWalker must now install it itself.
- An operation now works with one reading of `bundlewalker.toml`. Lint read the file again to
  find the raw directory and assumed `raw` when it could not read it, so a configuration file
  that changed while a review was being prepared could fail the review with `SOURCE001`.
- Fixed a NUL character, or a character that cannot be encoded, in a stored or configured path
  ending commands in a traceback. In a `raw_path` of a Source document it stopped `lint`; in
  `bundlewalker.toml` it stopped every command; in a transaction manifest it stopped every
  command including `workspace repair`; as a concept ID from a model it ended the model run.
  Such text is now refused where it is read: lint reports the document, the configuration is
  invalid, the transaction entry can be set aside by `workspace repair`, and the model is told
  that the ID is unsafe. Concept IDs and relative paths are now checked by one rule in all
  interfaces and in transaction records.
- Fixed an apply locking the workspace when the raw source of an earlier ingestion had been
  deleted or edited while the review was pending. The proposal was checked against the raw
  sources only after the review had been accepted, so every later command, `review discard`
  included, failed with `prospective wiki failed deterministic lint` until a `workspace repair`.
  The check now comes first: the apply fails, changes nothing, and leaves the review pending.
  When a raw source was lost after an interrupted apply, recovery could also take a change that
  was already applied out of the wiki again, without a word; it now completes the apply, and
  lint reports the source. An apply lints the new wiki once, no longer twice.
- Fixed recovery deleting what was written into the wiki after an interrupted apply. When a
  process ended between replacing the wiki and cleaning up, the new wiki was in place and
  nothing looked unfinished; an edit made then was gone after the next command, `lint` included,
  together with the applied change, and no copy was kept. Recovery now refuses such a wiki and
  touches neither tree; `workspace repair` keeps the wiki as it is and sets the old one aside.
- Fixed an apply that puts the old wiki back, because it was edited during the swap, leaving
  a half-deleted wiki if it is interrupted at that moment. The new wiki is now moved out, not
  deleted in place, and the next command completes the step instead of refusing it.
- Fixed `ingest` reviews on volumes that have no hard links, such as exFAT drives and some
  network shares. Applying one always failed there, and every later command with it. The raw
  source is now copied into place where it cannot be linked.
- Fixed an apply that cannot store its raw source, because the disk is full or `raw/` is not
  writable, making every later command fail until `workspace repair`. The review now stays
  pending, and the `Detail:` line gives the reason.
- Fixed every command, `workspace repair` included, ending in an unexpected error when the
  manifest of a review is damaged in certain ways, for example when it lacks the operation of a
  draft. Such an entry is now refused like any other damaged one, and `workspace repair` sets it
  aside.
- When recovery refuses an interrupted apply, the `Detail:` line now says what does not fit,
  for example that the wiki has changed since or that the staged wiki is missing.
- Fixed `workspace backup` leaving out, without a word, what is in a folder that it cannot read.
  It reported success and the archive held the folder empty. It now stops and names the folder.
- Fixed a wiki folder that cannot be read, for lack of a permission for example, ending `lint`
  in a traceback and being passed over by everything else, as if its documents did not exist.
  Lint now reports it, the model-backed commands stop before the model call, and browsing
  counts it among the invalid documents.
- Fixed the command line ending in a traceback where the file system refuses something: a folder
  without permission, a full disk, a drive that was pulled out. It now prints an error, and the
  `Detail:` line names the file.
- Fixed ingestion, reviews, and `workspace backup` failing on a volume that cannot flush a
  directory, as some network shares cannot.
- On macOS, a review now has the drive write its cache down before a step that relies on what
  was written before, so that a power failure cannot leave a review or a new wiki with empty
  files.
- `workspace restore` puts the restored workspace in its place in one step, also where an empty
  directory is. It used to remove that directory first, so a process that ended just then left
  nothing at the target. It accepts a target in a folder that is reached through a symbolic
  link, such as `/tmp` on macOS, names the cause of a failure in the `Detail:` line, and takes
  about half the time.
- Fixed `workspace restore` ending in a traceback when the archive is cut short while it is read.
- `workspace backup` names the file that it fails at: one that another program changes during the
  backup, one that cannot be read, or one whose name no archive can hold, such as a name with a
  backslash. It accepts an output in a folder that is reached through a symbolic link, and takes
  about a third less time for a workspace of many small files. Archives are the same as before.
- Fixed `workspace backup` and `workspace restore` failing on a volume without hard links, such as
  an exFAT drive. The `._*` files that macOS keeps on such a volume no longer disturb a restore.
- Windows is now listed as not supported instead of experimental. BundleWalker does not start
  there, because its file locking needs a POSIX interface. The CI job that ran on Windows and
  always failed is gone.
- A configuration whose directories get in each other's way is now refused when it is loaded:
  `raw_dir` in or equal to `wiki_dir` or the other way round, `conventions_file` in `wiki_dir`, or
  any of them in `.bundlewalker/`. Such a workspace was accepted, and then its reviews failed
  after the model had run, or its backups.
- Fixed files with an accent in their name staying in `.bundlewalker/scratch/` after every review
  of a workspace on an exFAT drive, since macOS does not find them by the name that it lists.
- Added `--version` to `bundlewalker`, `bundlewalker-mcp`, and `bundlewalker-web`.
- Added `bundlewalker-web --no-browser`. It prints the URL of the cockpit instead of opening a
  browser. On some systems a browser is started with that URL, and the single-use secret in it,
  on a command line that every account of the machine can read.
- `ingest` refuses a file that is too large before it reads it, and the files of a wiki are hashed
  in pieces. A large file was read into memory as a whole, also an attachment in `wiki/`.
- A document that begins with a byte-order mark is now reported as that. Lint said `missing
  frontmatter`, although every editor shows the front matter and none shows the mark.
- Lint follows a link between documents by its text and looks at the disk only for other files,
  once for each. A repeated lint of 1,000 documents with ten links each, as the MCP server and the
  cockpit run it, takes 0.15 s where it took 0.39 s.
- Fixed every applied change deleting what had been written into `wiki/log.md` by hand: an
  introduction, a paragraph, a list with dashes, the second line of an entry. The log was written
  anew from its dates and the lines that began with an asterisk. Everything in it now stays.
- Fixed `doctor` reporting `FAIL mcp.entrypoint` when BundleWalker was started by its absolute path.
  It looked for `bundlewalker-mcp` only on the search path, not beside its own interpreter.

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

[Unreleased]: https://github.com/HendrikReh/BundleWalker/compare/v0.5.0...HEAD
[v0.5.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.4.0...v0.5.0
[v0.4.0]: https://github.com/HendrikReh/BundleWalker/compare/v0.4.0rc3...v0.4.0
[v0.4.0rc3]: https://github.com/HendrikReh/BundleWalker/compare/v0.4.0rc2...v0.4.0rc3
[v0.4.0rc2]: https://github.com/HendrikReh/BundleWalker/compare/v0.4.0rc1...v0.4.0rc2
[v0.4.0rc1]: https://github.com/HendrikReh/BundleWalker/compare/v0.4.0a2...v0.4.0rc1
[v0.4.0a2]: https://github.com/HendrikReh/BundleWalker/compare/v3...v0.4.0a2
[v3]: https://github.com/HendrikReh/BundleWalker/compare/v2...v3
[v2]: https://github.com/HendrikReh/BundleWalker/compare/v1...v2
[v1]: https://github.com/HendrikReh/BundleWalker/tree/v1
