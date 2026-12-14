# CLAUDE.md

This file gives Claude Code the working rules for this repository. It is a short map, not a second
source of truth: [CONTRIBUTING.md](CONTRIBUTING.md) is authoritative for architecture, development,
and verification, and [docs/user-guide.md](docs/user-guide.md) is authoritative for user-facing
behavior.

## What BundleWalker is

BundleWalker is a local, review-first knowledge tool. It ingests one UTF-8 Markdown or text source
at a time and maintains a cited, interlinked Open Knowledge Format (OKF) bundle in `wiki/`, with
the exact accepted source bytes kept immutable in `raw/`. It ships three delivery adapters over
one application facade: the `bundlewalker` CLI, the local `stdio` MCP server `bundlewalker-mcp`,
and the loopback web cockpit `bundlewalker-web`.

## Commands

Python 3.13 or 3.14 with `uv`; always use the locked dependency graph.

```bash
uv sync --locked
uv run pytest -m 'not eval' -q          # full offline suite
uv run pytest tests/okf/test_lint.py -q  # one focused file
uv run ruff format --check .
uv run ruff check .
uv run pyright
git diff --check
```

Frontend or web-adapter changes also need the `frontend/` checks listed in CONTRIBUTING.md
(`npm ci`, `format:check`, `lint`, `test`, `test:a11y`, `build`) and a clean
`git diff --exit-code -- src/bundlewalker/interfaces/web/static`. Never hand-edit that directory.

`pytest -m eval` calls a real model provider and may cost money. Run it only when asked.

## Architecture in one paragraph

`interfaces/` (CLI, MCP, web) call the async `application/` facade, which runs `workflows/`.
Workflows call `agents/` (PydanticAI prompts with read-only tools and typed output) and hand the
typed proposal to `changes.py`, which validates it and renders a complete prospective wiki.
`transactions.py` stages that tree as one durable pending review and applies or discards it.
`okf/` owns document parsing and rendering, the repository scan, generated indexes and logs, and
deterministic lint. `domain.py` holds the bounded Pydantic models.

## Invariants

- The model proposes; deterministic code decides. Agents never write files. Application code owns
  paths, validation, rendering, citations, indexes, logs, the diff, and persistence.
- Nothing reaches live `raw/` or `wiki/` without an explicit apply of one exact review ID.
- Never weaken a validation boundary to accept a model response. Reject or retry instead.
- Reading OKF is permissive (unknown types and unknown metadata survive round trips); producing it
  is strict (only Source, Topic, Entity, and Synthesis, within the bounds in `domain.py`).
- Public errors stay bounded and never leak source content, credentials, or provider details.
- The default test suite stays offline.
- Workspace format changes and other scope changes start with a design record in
  `docs/superpowers/specs/`, not with an implementation.

## Open Knowledge Format

- BundleWalker produces **OKF v0.3**. The canonical specification is
  <https://github.com/open-knowledge-format/open-knowledge-format>. The older copies under
  `GoogleCloudPlatform/` are frozen; do not link to them from active documentation.
- Every rendered concept carries `generated` (`by: bundlewalker/<version>`, `at`) and, when it has
  citations, a `sources` list derived from them. The legacy `timestamp` key and the body
  `# Citations` list are still written, and the list stays the authority for citation lint.
- `wiki/index.md` may carry bundle metadata frontmatter (`okf_version`, `title`, `description`,
  `license`). Index regeneration must keep that block byte for byte. New workspaces declare
  `okf_version: "0.3"`; existing workspaces are never rewritten to add it.
- A change to the produced OKF shape must keep workspace format `1`, leave every existing page
  valid, and keep an equivalent Synthesis refresh a no-op for pages written by any release.
- Constants and helpers live in `src/bundlewalker/okf/provenance.py`. The decisions, the downgrade
  effects, and the deviations that remain are recorded in
  [docs/superpowers/specs/2026-12-14-okf-v0.3-adoption-design.md](docs/superpowers/specs/2026-12-14-okf-v0.3-adoption-design.md).

## Working rules

- Test first: add a focused test, watch it fail for the expected reason, then implement.
- Historical plans and specs under `docs/superpowers/` are immutable records. Add a new dated file;
  never edit an old one to match later behavior. Ruff excludes those directories on purpose.
- `tests/fixtures/historical/` preserves released workspaces byte for byte. Do not regenerate or
  reformat them; add a new fixture instead.
- Benchmark suite v1 pins the complete-tree digest of every generated fixture in
  `benchmarks/worker.py`. A generator change that alters those digests needs a new suite version.
- The web review response refuses diffs that contain absolute paths
  (`src/bundlewalker/interfaces/web/contracts.py`). New rendered content that looks like a path
  needs an explicit, tested allowance there, never a general relaxation.
- Validate documented commands against live `--help` output, and check local Markdown links and
  anchors after any documentation edit.
- Do not tag, publish, or bump the package version from a feature branch. Releases follow
  [docs/maintainers/releases.md](docs/maintainers/releases.md).
- No credentials, private source material, or provider output in the diff.
