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
(`npm ci`, `format:check`, `lint`, `test`, `test:a11y`, `build`). Never hand-edit what is
generated: `npm run build` writes `src/bundlewalker/interfaces/web/static`, and
`uv run python scripts/generate_web_contracts.py` writes `frontend/src/api/contracts.ts` and its
fixtures from `src/bundlewalker/interfaces/web/contracts.py`.

`pytest -m eval` calls a real model provider and may cost money. Run it only when asked.

## Architecture in one paragraph

`interfaces/` (CLI, MCP, web) call the async `application/` facade, which runs `workflows/`.
Workflows call `agents/` (PydanticAI prompts with read-only tools and typed output) and hand the
typed proposal to `changes.py`, which validates it and renders a complete prospective wiki.
`transactions/` stages that tree as one durable pending review and applies or discards it.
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
  citations, a `sources` list derived from them. Keep `timestamp`. Bind native footnotes to
  source IDs on new or materially edited 0.3 pages. Read legacy `# Citations` per page and
  keep the numbered writer for older bundles. Never re-render an existing pending proposal.
- `wiki/index.md` may carry bundle metadata frontmatter (`okf_version`, `title`, `description`,
  `license`). Index regeneration must keep that block byte for byte. New workspaces declare
  `okf_version: "0.3"`; existing workspaces are never rewritten to add it.
- A change to the produced OKF shape must keep workspace format `1`, leave every existing page
  valid, and keep an equivalent Synthesis refresh a no-op for pages written by any release.
- Keep OKF interpretation in `src/bundlewalker/okf/`. See the
  [interoperability design](docs/superpowers/specs/2026-12-16-okf-v0.3-interoperability-design.md)
  and [downgrade instructions](docs/workspace-compatibility.md).

## Working rules

- Test first: add a focused test, watch it fail for the expected reason, then implement.
- Historical plans and specs under `docs/superpowers/` are immutable records. Add a new dated file;
  never edit an old one to match later behavior. Ruff excludes those directories on purpose.
- `tests/fixtures/historical/` preserves released workspaces byte for byte. Do not regenerate or
  reformat them; add a new fixture instead.
- Benchmark suite v1 pins the complete-tree digest of every generated fixture in
  `benchmarks/worker.py`. A generator change that alters those digests needs a new suite version.
- Validate documented commands against live `--help` output, and check local Markdown links and
  anchors after any documentation edit.
- Do not tag, publish, or bump the package version from a feature branch. Releases follow
  [docs/maintainers/releases.md](docs/maintainers/releases.md).
- No credentials, private source material, or provider output in the diff.

<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:cdcea925 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for durable project facts — not per-tool memory files, which fragment across accounts; keep per-operator preferences in your harness's own memory

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->
