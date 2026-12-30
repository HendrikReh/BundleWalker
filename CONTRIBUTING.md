# Contributing to BundleWalker

BundleWalker is a local, review-first OKF knowledge tool. Start with the [project
overview](README.md), and use the [user guide](docs/user-guide.md) as the authority for
user-facing behavior. Contributors must preserve the trust boundary between agents and
deterministic code, and must keep the default test suite offline.

## Project boundaries

BundleWalker v3 ingests one UTF-8 Markdown or text source at a time and produces only four
concept types: Source, Topic, Entity, and Synthesis. Agents never write files directly. The
project does not perform automatic Git operations and does not run a background, hosted, or remote
service. Its MCP adapter is a foreground local `stdio` process bound to one workspace at startup.
Its separately launched web adapter binds an ephemeral `127.0.0.1` port until Ctrl-C.
The [local workspace manager](docs/superpowers/specs/2026-12-16-local-workspace-manager-design.md)
opens workspaces in independently bound cockpits. Each workspace route keeps its own
facade and each cockpit has a separate session. The manager also supports
[workspace creation](docs/superpowers/specs/2026-12-17-workspace-creation-design.md)
through the CLI's deterministic initializer. The browser's
[import queue](docs/superpowers/specs/2026-12-17-browser-import-queue-design.md)
submits one file per request and leaves each review decision to the user.
The [Explorer and maintenance decision](docs/superpowers/specs/2026-12-17-okf-explorer-and-maintenance.md)
covers read-only snapshots, explicit workspace copies, reviewed human changes,
portable exports, cross-workspace search and capture previews. The
[cockpit clarity design](docs/superpowers/specs/2026-12-22-cockpit-clarity-design.md) names the
parts of the cockpit and the words it uses for the state of a page.
The [trusted agent decision](docs/superpowers/specs/2026-12-18-trusted-agent-access.md) covers the
offline MCP reader and content-bound human checks. Keep reader discovery and
dispatch aligned with `READER_TOOL_SPECS`, and apply the same policy to direct
resource reads, search and evidence paths.
Keep backup, restore, repair and upgrade in the CLI.

Before proposing an expansion of that scope, read the original
[v1 design](docs/superpowers/specs/2026-07-15-bundlewalker-v1-design.md), the accepted
[MCP and local web architecture](docs/superpowers/specs/2026-07-17-mcp-web-interface-architecture-design.md),
the approved
[public-beta roadmap](docs/superpowers/specs/2026-07-18-bundlewalker-public-beta-roadmap-design.md),
and the relevant records in `docs/superpowers/specs/` and `docs/superpowers/plans/`. A scope
change should begin with an explicit design decision, not an incidental implementation change.

## Architecture

For planned changes beyond the current architecture, see the
[modernization design](docs/superpowers/specs/2026-12-30-modernization-design.md),
[delivery roadmap](docs/superpowers/plans/2026-12-30-modernization.md) and
[dependency graph](docs/superpowers/plans/2026-12-30-modernization-dependencies.md).
Use Beads for current progress. See the [local exit record](docs/maintainers/evidence/2026-12-30-m7.md)
for outstanding release decisions. Regenerate the [interface reference](docs/interface-reference.md)
with `uv run python -m scripts.check_reference --write` when changing commands,
discovery, evidence policy or web schemas. Inspect the result, then run
`uv run python -m scripts.check_reference`.

| Layer | Main paths | Responsibility |
| --- | --- | --- |
| CLI compatibility | `src/bundlewalker/cli.py` | Re-export `app` and `main` for existing imports and the `bundlewalker` console entry point. |
| Delivery adapters | `src/bundlewalker/interfaces/cli.py`, `src/bundlewalker/interfaces/mcp.py`, `src/bundlewalker/interfaces/mcp_schemas.py`, `src/bundlewalker/interfaces/mcp_tools.py`, `src/bundlewalker/interfaces/web/` | Typer parsing, display, and bounded exits; local `stdio` MCP resources, strict tool schemas, and dispatch; plus loopback browser security, explicit web DTOs/API mapping, packaged assets, and foreground lifecycle. |
| Browser UI | `frontend/` | React presentation and temporary view/query state; it consumes only the versioned same-origin web API and cannot own workspace or transaction authority. |
| Application | `src/bundlewalker/application/` | Workspace-bound async facade, local bookmark manager, serializable contracts and bounded error translation shared by delivery adapters |
| Workflows | `src/bundlewalker/workflows/` | Recovery, orchestration, pre-model checks, dependency construction, and transaction preparation |
| Agents | `src/bundlewalker/agents/` | PydanticAI prompts, read-only tools, typed model output, and output validation |
| Domain | `src/bundlewalker/domain.py` | Pydantic models and bounded proposal/answer/finding types |
| Changes | `src/bundlewalker/changes.py` | Operation validation, citation validation, rendering, and prospective wiki construction |
| OKF | `src/bundlewalker/okf/` | Document parsing/rendering, repository reads, indexes/logs/diffs, and deterministic lint |
| Retrieval | `src/bundlewalker/retrieval.py` | Disposable search fields, lexical ranking and eligibility before the result limit |
| Evidence | `src/bundlewalker/evidence.py` | Request-scoped eligibility, supporting digests, graph budgets and failure paths |
| Originals | `src/bundlewalker/originals.py` | Bounded reads of managed Source bytes and identity checks |
| Transactions | `src/bundlewalker/transactions/` | Durable one-at-a-time pending reviews, staging, locked apply/discard/recovery, digest revalidation, and authenticated recovery; the docstring of the package says what each module does |
| Workspace | `src/bundlewalker/workspace.py` | Initialization, discovery, configuration, source identities, and safe paths |

The [MCP transition](docs/superpowers/specs/2026-12-30-m3-mcp-transition.md)
keeps the legacy tool inventory for one release. Session capabilities restrict
the advertised schemas, direct dispatch and pending resources together. Exercise
explicit roles and installed discovery before changing the default.

The write flow is `CLI or MCP -> application facade -> workflow -> agent proposal -> deterministic
validation -> prospective tree -> durable review -> explicit apply/discard`. The model supplies a
typed proposal; application code owns path handling, validation, rendering, the complete diff,
review state, and persistence. A preparation may change only private `.bundlewalker/` transaction
state; applying its exact review ID is the operation that can change live `raw/` or `wiki/`
content. Plain `ask` and both lint modes do not authorize persistence of new model output or open
a new review. Read operations preserve a pending review; accepted interrupted transactions may be
completed or rolled back by authenticated recovery without authorizing new model output.

The parts of the package form layers, and a module imports only from its own part and from the
layers below it. From the outside in: interfaces, application, workflows, upgrades, backups,
compatibility, agents and transactions, changes and retrieval, evidence, originals, coordination, workspace, OKF,
conventions, domain, and at the bottom build, cancellation, errors, files, logs, and paths. An interface reaches
the workspace and all intervening services through the application. The
coordination helpers for CLI and server scheduling remain available to adapters.
`tests/test_architecture.py` holds both rules and names the import that breaks one.

The [evidence and review record design](docs/superpowers/specs/2026-12-30-m2-evidence-and-review-records.md)
defines the verification extension and authenticated review schema. The same evaluator
serves Current search, model reads, owner diagnostics and restricted review checks. An
offline agent receives bounded reason codes. Only the owner sees rejected dependency paths.
The frontend consumes server-resolved IDs for expanded current-only searches.

The [snapshot design](docs/superpowers/specs/2026-12-30-m4-snapshots.md) defines
the lifetime of a read. Use `okf/snapshot.py` for a consistent view of documents and
their inventory. Finish that read before awaiting a model. Afterward, check citations
and their revisions against a fresh view. Current reads also record the destination
of each supporting citation. Check those destinations through staging because the
same legacy reference can select a new file without changing the old files.
The authenticated base tree binds the pending review. Keep policy, time and authorization out
of the process cache in `okf/cache.py`. Unrestricted search verifies the selected
files again before returning summaries. A trusted read also checks its supporting graph.

Use `off_event_loop` for blocking work in a server. Wait for a workspace turn before
submitting work to the executor. Check cancellation between batches and immediately
before publication or acceptance. An accepted transaction must finish or recover.
The [M4 measurements](docs/maintainers/evidence/2026-12-30-m4-snapshots.md)
explain how to compare warm and cache-disabled paths.

The [managed browser design](docs/superpowers/specs/2026-12-30-m5-managed-queries.md)
covers the Library, Health and linked pages. Keep ranking, filters and cursor
validation in `application/managed.py`. Use `GET /api/v1/library` and
`GET /api/v1/health` for pages of results. Bind `POST /api/v1/neighborhood`
to the displayed digest. Use `POST /api/v1/export` for the binary ZIP.
Keep the legacy Explorer and JSON export routes for compatibility. Standalone
folders use their own isolated snapshot. After rebuilding the frontend, run
the [large browser rehearsal](docs/maintainers/evidence/2026-12-30-m5-cockpit.md)
to check production assets against a disposable workspace.

Importing PydanticAI takes most of a second, far longer than everything else that a command
imports. Only `src/bundlewalker/agents/runtime.py` and `src/bundlewalker/agents/tools.py` import
it, and no module imports either of them at module level: the functions that build or run an
agent import them when they are called. `tests/test_startup.py` fails when a command that runs no
model, or a server before its first model run, imports the library.

### Application services

Keep the adapter-facing methods on `WorkspaceApplication`. Each call captures
the workspace and the current `ApplicationDependencies` together. The public
imports from `bundlewalker.application` and `application.facade` stay available.
Use the following modules under `src/bundlewalker/application/` when extending
a use case.

| Module | Responsibility |
| --- | --- |
| `execution.py` | Dispatch blocking work, admit long operations and provide consistent reads. Never hold a workspace lock across a model call. |
| `knowledge.py` and `managed.py` | Serve concept reads, relationships, evidence, search and browser queries. Keep MCP resource cursors independent of browser continuations. |
| `reviews.py` | Present durable reviews, match a prepared ID on handoff and pass explicit owner decisions to the transaction engine. |
| `maintenance.py` and `inspection.py` | Prepare typed revisions, verify original passages and export bundles. Capture source lines under lock and compute the difference after releasing the workspace turn. |
| `model_operations.py` | Validate input, call the workflow with the selected runner and hand off a proposal only for a preparation request. Saving uses the answer from that same call. |
| `access.py` and `agent_access.py` | Resolve session policy and grants, enforce reader eligibility and keep reader requests free of recovery writes. |
| `administration.py` and `bookmarks.py` | Discover a workspace or resolve an exact bookmark, report status and manage the local list. An explicit missing target must fail. |
| `lifecycle.py` and `diagnostics.py` | Provide the owner's CLI with compatibility checks, backup, repair, restore, upgrades and diagnostics. |

Use `compare_source`, `read_passage`, `explore_bundle` or `export_bundle` in
place of the old `inspect_bundle(callback)`. Adapters pass typed values and
cannot supply code to run against a locked workspace. Keep presentation and
audit hooks at the boundary.
Workflows must remain usable without importing the application. Only the
transaction engine stages and accepts changes or recovers journal state.

Prefer a concrete function for one implementation. Add an injectable interface
when a second implementation exists or a test needs to isolate a real dependency.
For example, offline runners let tests observe a model request without sending
data to a provider. Preserve lazy imports and exercise the new seam through its
adapter, including cancellation and failure paths. Run `tests/test_architecture.py`
and `tests/test_startup.py` with the affected suites after each extraction.

## Repository map

- `src/bundlewalker/` contains the installed Python package and the layer boundaries above.
- `tests/` mirrors those boundaries with unit, contract, integration, recovery, and acceptance
  coverage.
- `evals/` contains deterministic case data consumed by the opt-in model-quality evaluations.
- `docs/superpowers/specs/` records accepted designs and architectural decisions.
- `docs/superpowers/plans/` records implementation plans and exact historical contracts.

Agent instructions are packaged as Markdown under `src/bundlewalker/agents/prompts/`.
Convention presets are packaged Markdown resources under
`src/bundlewalker/convention_presets/`. Treat both sets as versioned product inputs: review their
behavioral effect and keep their package-loading tests current.

Historical release workspaces under `tests/fixtures/historical/` preserve files byte-for-byte from
their recorded release provenance. Git and source distributions cannot represent an empty
directory directly, so release-owned empty directories are listed in the BundleWalker-owned
`empty-directories.json` sidecar outside the managed fixture roots. Historical tests must copy or
inspect fixtures through `tests.historical_fixtures.HistoricalFixtures`; do not add `.gitkeep` or
other placeholder bytes to a managed `raw/` or `wiki/` tree. When adding a historical fixture,
record any release-created empty directory in the sidecar, keep representation metadata distinct
from release provenance, and retain the explicit Hatch source-distribution inclusion contract.

## Development setup

BundleWalker development requires Python 3.13 or 3.14 on macOS or Linux, the only supported
systems. Required CI tests both versions on both. Use the locked dependency graph so local results
match CI and other contributors. Credentials are unnecessary for the default suite.
Browser-interface work additionally requires exact Node `22.22.3`; installed users do not need
Node because reviewed production assets ship in the normal Python package.

```bash
git clone https://github.com/HendrikReh/BundleWalker.git
cd BundleWalker
uv sync --locked
uv run bundlewalker --help
```

Install the locked frontend graph before running browser checks:

```bash
cd frontend
npm ci
cd ..
```

The frontend command surface is:

| Command | Purpose |
| --- | --- |
| `npm run dev` | Run Vite's contributor development server; it is not an installed-user or supported remote service. |
| `npm run format:check` | Check frontend formatting without changes. |
| `npm run format:write` | Apply frontend formatting intentionally. |
| `npm run lint` | Run the TypeScript, React Hooks, and React Refresh ESLint policy. |
| `npm run test` | Run Vitest unit, component, and contract-consumer tests. |
| `npm run test:a11y` | Run the focused keyboard, focus, announcement, and axe baseline. |
| `npm run build` | Type-check and rebuild the packaged production assets. |
| `npm run test:e2e` | Run Playwright journeys through the production smoke harness described below. |

Maintainers must follow the [Release Procedure](docs/maintainers/releases.md); contributors must
not create tags or publish package artifacts from feature branches.

## Change workflow

Work on a focused `codex/` branch or a branch following the project's normal naming convention.
For a behavioral fix, first add a focused test and observe it fail for the expected reason. Make
the smallest implementation that satisfies the contract, rerun the focused verification, then
run the full offline verification. Review the diff and create an intentional commit whose scope
and message match the change.

Documentation-only changes still require validation against live command help and checks for
broken or stale links. Do not infer CLI or MCP syntax from prose when live help and `TOOL_SPECS`
can provide the current interface.

## Test layers

- `tests/okf/`: parser, renderer, repository, derived-file, and deterministic lint behavior;
- `tests/agents/`: tool boundaries, prompt framing, model-output validation, and sanitized errors;
- `tests/workflows/`: orchestration, preconditions, no-ops, and transaction preparation;
- `tests/cli/`: Typer arguments, output, prompts, exit codes, and routing;
- `tests/application/`: facade contracts, workspace confinement, and adapter-neutral use cases;
- `tests/interfaces/`: local MCP resources, strict schemas, tool dispatch, progress/cancellation,
  `stdio` process behavior, plus local-web contracts, APIs, browser security, assets, and
  loopback lifecycle;
- `frontend/src/**/*.test.tsx`: browser client, component, workbench, contract, focus, and
  accessibility behavior;
- `frontend/e2e/`: deterministic production-stack Chromium journeys;
- `tests/test_acceptance.py`: complete offline user workflows and recovery;
- remaining `tests/test_*.py`: domain, workspace, retrieval, changes, conventions, and
  transactions; and
- `tests/evals/`: opt-in provider quality cases and deterministic refresh-quality contracts.

Use these checks for normal development:

```bash
uv sync --locked
uv lock --check
uv run pytest -m 'not eval' -q
uv run ruff format --check .
uv run ruff check .
uv run pyright
git diff --check
```

For any frontend or web-adapter change, also run:

```bash
cd frontend
npm ci
uv run python ../scripts/generate_web_contracts.py
npm run format:check
npm run lint
npm run test
npm run test:a11y
npm run build
npm audit --audit-level=high
cd ..
git diff --exit-code -- frontend/src/api/contracts.ts frontend/src/test/fixtures/contracts.json
git diff --exit-code -- src/bundlewalker/interfaces/web/static
```

`npm run build` includes strict TypeScript compilation and writes the Vite output directly to the
packaged Python static directory. Run the real-browser suite with the production loopback/session
path after installing the locked Chromium version:

```bash
cd frontend
npx playwright install chromium
cd ..
uv run python scripts/run_web_smoke.py -- npm --prefix frontend run test:e2e
```

Run the smallest relevant focused test before this standard verification gate; for example,
`uv run pytest tests/workflows/test_ask.py -q` when changing the ask workflow.

To see which lines and branches no test reaches, also in the programs that the tests start:

```bash
uv run coverage run -m pytest -m 'not eval' -q
uv run coverage combine
uv run coverage report
```

CI puts this report into the summary of its run and fails below the `fail_under` in
`pyproject.toml`. That is a floor, not a goal: look at what is missing, not at the number.

`tests/test_review_sequences.py` has Hypothesis make up sequences of reviews, edits by hand, crashes
and full disks, and checks after each that nothing is lost. An ordinary run tries the same hundred
every time. After a change to `src/bundlewalker/transactions/`, search further, which takes about a
minute for every thousand:

```bash
BUNDLEWALKER_TEST_SEQUENCES=5000 uv run pytest tests/test_review_sequences.py
```

Live quality evaluation is optional. Running
`BUNDLEWALKER_EVAL_MODEL='<pydantic-ai-model-string>' uv run pytest -m eval -v` uses the named
provider and may cost money. It complements the offline suite; it never replaces deterministic,
workflow, CLI, or acceptance coverage.

## Documentation changes

Each document has one primary job:

- `README.md` is the concise project overview and first-use entry point.
- `docs/tutorial.md` is the copy-pasteable personal-workbook walkthrough.
- `docs/user-guide.md` is authoritative for detailed user tasks, CLI behavior, and
  troubleshooting.
- `CONTRIBUTING.md` is authoritative for architecture, development, and verification practice.
- `CLAUDE.md` is the short working map for AI coding agents. It summarizes this file and the
  user guide and defers to them; keep it in step when a rule it repeats changes.

Validate documented commands against live `bundlewalker --help` output and the help for every
affected subcommand. Also check all local Markdown links whenever a document moves, gains a
section, or changes its navigation.

Historical plans and specifications are immutable project records.
Do not synchronize them with later edits to active documentation. Validate the current README,
tutorial, user guide, specialist guides, and policy files against the live product instead.

### Project website

Edit the [homepage template](pages/index.html) and assets in `pages/`. Use `{{VERSION}}`
for the package version and `v{{VERSION}}` for the release tag. The
[site builder](scripts/build_pages.py) fills them from GitHub's latest published full release.
To preview the result from the repository root with GitHub CLI installed, run

```bash
preview=$(mktemp -d)
gh api repos/HendrikReh/BundleWalker/releases/latest | uv run python scripts/build_pages.py "$preview/site"
uv run python -m http.server --bind 127.0.0.1 --directory "$preview/site"
```

The [Pages workflow](.github/workflows/pages.yml) deploys to
[GitHub Pages](https://hendrikreh.github.io/BundleWalker/) after a new final release and
when a push to `master` changes the site, builder or workflow. To redeploy, run
**Deploy GitHub Pages** from **Actions** on `master`. Keep the Pages source set to
**GitHub Actions** and allow `master` in the `github-pages` environment.

### Web source, contracts, and packaged assets

Treat `frontend/package-lock.json`, `frontend/src/api/contracts.ts`,
`frontend/src/test/fixtures/contracts.json`, and `src/bundlewalker/interfaces/web/static/` as
reviewed product inputs and outputs:

- keep the frontend dependency graph exact and update
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) whenever its production inventory changes;
- change what the server and the browser exchange in
  `src/bundlewalker/interfaces/web/contracts.py` only, then write the TypeScript types, the checks
  of responses, and the examples for the frontend tests with
  `uv run python scripts/generate_web_contracts.py`, and commit them together;
- never hand-edit compiled Vite output; change frontend source, run `npm run build`, and commit the
  new manifest, HTML shell, and content-hashed assets together; a Dependabot pull request for the
  frontend changes only the versions, so add the rebuilt assets and the notices to its branch;
- keep production source maps, remote scripts, remote fonts, analytics, credentials, bootstrap
  values, and developer-only absolute paths out of packaged assets; the only bundled fonts are
  IBM's unchanged Plex files that [License Scope](LICENSE-SCOPE.md) lists, and a new font file
  needs the same license record;
- preserve keyboard operation, visible focus, status announcements, non-color labels, reduced
  motion, narrow-screen behavior, and the serious/critical axe baseline; and
- use the Playwright smoke for cross-boundary journeys instead of replacing lower-level Python or
  component tests with browser-only assertions.

The web runtime is part of the standard Python dependency set. Distribution checks install the
ordinary wheel and source archive, run `bundlewalker-web --help`, inspect the packaged
`static/index.html`, manifest, and hashed assets, and verify that
`THIRD_PARTY_NOTICES.md` ships with the artifacts.

For every active-document change, check relative links and local heading anchors, compare affected
commands with live help, and preserve versioned statements that intentionally describe a tagged
release or reviewed evidence set.

## Security and compatibility

Use the [Security Policy](SECURITY.md) for private vulnerability reports and the
[Support Policy](SUPPORT.md) for public bug-report scope. Never disclose a suspected
vulnerability, credential, or private workspace in a public issue.

Public errors must stay bounded and must not leak source contents, protected context,
credentials, or provider details. Frame external source content and existing-knowledge payloads
as untrusted data before model use. Validate citations against the per-run read ledger, and keep
paths confined and safe at every filesystem boundary.

Preserve digest preconditions for replacements and prepared transactions, permissive OKF reading
for extension metadata and unknown consumer types, and strict producer types for BundleWalker
output. Transaction commit, discard, and authenticated recovery must remain intact across
interruption and concurrency.

BundleWalker produces [OKF v0.3](https://github.com/open-knowledge-format/open-knowledge-format). The
[OKF interoperability design](docs/superpowers/specs/2026-12-16-okf-v0.3-interoperability-design.md)
covers the separate structural and workspace checks, both citation forms and the limits of edits.
Run `uv run pytest tests/okf tests/test_okf_compatibility.py tests/test_historical_compatibility.py`
offline. To compare with the pinned validator, follow the
[upstream check](docs/superpowers/plans/2026-12-16-okf-v0.3-alignment.md#upstream-comparison).
Index regeneration must
keep the frontmatter block of `wiki/index.md` byte for byte, and a change to the produced OKF
shape must leave every existing workspace valid without rewriting it.

Never weaken any of these boundaries merely to accept a model response; reject or retry invalid
output before persistence instead.

## Licensing contributions

By intentionally submitting a contribution to BundleWalker, you agree that its inbound terms
match the license assigned to the target path in [License Scope](LICENSE-SCOPE.md):

- contributions to the five Markdown files under `src/bundlewalker/convention_presets/` are made
  under the CC0 1.0 Universal dedication, waiver, and fallback license.
- contributions to all other project-owned paths use the
  [BundleWalker Noncommercial License](LICENSE) unless the path has separate terms.

Contributors retain copyright in their contributions. BundleWalker does not require a
copyright assignment, contributor license agreement, or Developer Certificate of Origin.

## Before opening a pull request

- [ ] The change is focused, remains within v3 scope, or links to an accepted scope decision.
- [ ] Focused tests cover the behavior and were observed failing before the fix where applicable.
- [ ] The full offline suite passes.
- [ ] Frontend format, lint, unit/component, accessibility, build, audit, clean-asset, and
  Playwright checks pass when browser code or contracts changed.
- [ ] `uv run ruff format --check .` and `uv run ruff check .` pass.
- [ ] `uv run pyright` reports no errors or warnings.
- [ ] `git diff --check` is silent for the working tree.
- [ ] `git diff --check origin/master...HEAD` is silent for the branch range.
- [ ] Active documentation matches live help, local links and anchors resolve, and historical
  records remain unchanged.
- [ ] No credentials, private source material, or sensitive provider output appears in the diff.
- [ ] The pull request explicitly discloses whether any live provider evaluation was run, and
  names the configured model if it was.
