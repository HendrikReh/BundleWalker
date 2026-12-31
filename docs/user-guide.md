# BundleWalker User Guide

BundleWalker is a local-first tool that turns a source bundle into a navigable knowledge workspace for people and AI agents.
This guide is the canonical operational reference for every supported CLI, MCP, and local-web
workflow, including review, recovery, lifecycle management, and troubleshooting.

For the unreleased checkout, the [generated interface reference](interface-reference.md)
lists installed commands, MCP capabilities, browser routes and evidence decisions.

## Choose your path

- **First-time users:** follow the [personal-workbook tutorial](tutorial.md) for a guided,
  copy-pasteable journey through the complete reviewed workflow.
- **CLI users:** go to the [CLI reference](#cli-reference) for authoritative signatures, then use
  the task sections for intent, safety, and recovery behavior.
- **MCP-host users:** start with the [local MCP guide](#use-bundlewalker-through-a-local-mcp-host)
  or [set up the shared skill](agent-skill.md) for a trusted reader.
- **Local-web users:** start with the
  [local web review cockpit](#use-the-local-web-review-cockpit).
- **Hermes users:** use the separate [Hermes MCP setup guide](hermes-mcp-setup.md) for
  Hermes-specific registration and configuration.
- **VS Code/Copilot users:** use the separate
  [VS Code/Copilot MCP setup guide](vscode-copilot-mcp-setup.md) and check the
  [MCP host compatibility record](mcp-compatibility.md).
- **Maintainers:** use the [release procedure](maintainers/releases.md) for TestPyPI, production
  PyPI, versioning, and immutable release recovery.

## Core concepts and safety model

- A **source bundle** is the set of Markdown or plain-text evidence accepted into a BundleWalker
  workspace; accepted source bytes remain immutable.
- A **workspace** is the local directory containing configuration, conventions, raw evidence,
  compiled knowledge, and temporary coordination state.
- **Indexing** is BundleWalker's deterministic generation of OKF navigation pages from live
  concepts; it does not create a background or vector index.
- **Exploration** means listing, searching, reading, and asking cited questions over live concepts
  without changing knowledge.
- **Reviewed writes** separate model preparation from deterministic validation, a complete diff,
  an explicit decision, and recoverable persistence.
- The **MCP server** is the existing local `stdio` interface that binds one workspace at startup;
  it is not a hosted or remote service.
- The **local web UI** has a workspace manager and a review cockpit for each open workspace.
  It runs on loopback and shares pending reviews with the CLI and MCP server.

A BundleWalker workspace separates original evidence from maintained knowledge:

- `raw/` holds exact, immutable copies of accepted source bytes under content-derived names.
- `wiki/` is the compiled Open Knowledge Format (OKF) knowledge layer. It contains Source,
  Topic, Entity, and Synthesis pages, generated indexes, and a change log. BundleWalker
  produces [OKF v0.3](#okf-version-bundle-metadata-and-page-provenance).
- `conventions.md` is the editable instruction and schema layer supplied to model-backed work.
  After initialization, it is the workspace's authority for local writing and knowledge rules.
- `.bundlewalker/` holds the coordination lock and temporary authenticated transaction state used
  for reviewed writes and crash recovery. It is not part of the knowledge bundle.

Three connected flows operate on those layers:

```text
Source -> model proposal -> deterministic validation -> reviewed diff -> raw/ + wiki/

Question -> cited answer -> optional save -> reviewed Synthesis creation

Existing Synthesis -> explicit refresh instruction -> reviewed in-place replacement
```

The model proposes typed knowledge changes or cited answers. It receives read-only list, search,
and concept-read tools; it cannot write workspace files, use a shell, or access arbitrary paths
through BundleWalker. Deterministic application code owns path handling, proposal validation,
rendering, prospective lint, the complete diff, confirmation, persistence, and recovery. Semantic
lint may suggest maintenance, but it never authorizes or starts a write.

## Install and configure BundleWalker

Starting with 0.7.0, commercial use requires separate permission. Review the
[license terms](../LICENSE-SCOPE.md) before upgrading.

BundleWalker requires Python 3.13 or 3.14 and [`uv`](https://docs.astral.sh/uv/). From a
BundleWalker checkout, install the locked environment and inspect the CLI:

```bash
cd "/path/to/BundleWalker"
uv sync --locked
uv run bundlewalker --help
```

For the current public beta without a checkout, install the exact release as an isolated tool:

```bash
uv tool install "bundlewalker==0.11.0"
bundlewalker --help
bundlewalker-web --help
```

The local web cockpit ships in the standard Python package rather than a separate web install.
The equivalent conventional installation is:

```bash
pip install bundlewalker==0.11.0
bundlewalker-web --help
```

In a current source checkout, `uv sync --locked` installs the Python web runtime with the rest of
BundleWalker; installed users do not need Node.js.

Examples in this guide start from the checkout. After changing into a knowledge workspace, they
pass the checkout through `uv --project "$PROJECT_ROOT"` so `uv` can still find BundleWalker.

### Model and provider setup

`init` and deterministic `lint` make no provider call. `ingest`, `ask`, `ask --save`,
`ask --refresh`, and `lint --semantic` are model-backed. Duplicate source bytes are detected
before model resolution, so duplicate ingestion is also model-free.

BundleWalker resolves the model in this order:

1. the command's `--model MODEL` option;
2. the `BUNDLEWALKER_MODEL` environment variable.

For provider-neutral setup, replace the placeholder with a model string supported by your
installed PydanticAI version, then export that provider's credential separately:

```bash
export BUNDLEWALKER_MODEL='<pydantic-ai-model-string>'
```

See the current [PydanticAI model documentation](https://ai.pydantic.dev/models/) for provider
prefixes and credential variables. BundleWalker does not store model identifiers or credentials
in the workspace.

BundleWalker installs the provider packages for OpenAI, Anthropic, and Google models. The OpenAI
package also serves providers that speak its protocol, such as OpenRouter, DeepSeek, and Ollama.
Any other PydanticAI provider needs its package in the environment that runs BundleWalker. A
model-backed command that lacks one says so, and its `Detail:` line names the extra of
`pydantic-ai-slim` to install. For Groq, for example:

```bash
uv tool install bundlewalker --with "pydantic-ai-slim[groq]"
```

In a conventional environment, run `pip install "pydantic-ai-slim[groq]"` there instead.

### OpenAI example

This is a labelled example, not a default or an availability claim. Choose a current model ID
from the [OpenAI model catalog](https://developers.openai.com/api/docs/models), replace both
placeholders, and keep the key out of version control:

```bash
export OPENAI_API_KEY='replace-with-your-openai-api-key'
export BUNDLEWALKER_MODEL='openai:<current-openai-model-id>'
```

Confirm that required variables are present without printing their secret values:

```bash
uv run python - <<'PY'
import os

for name in ("OPENAI_API_KEY", "BUNDLEWALKER_MODEL"):
    print(f"{name}: {'SET' if os.getenv(name) else 'UNSET'}")
PY
```

Prefer a shell session, operating-system keychain, or secret manager appropriate to your
environment. If a model-backed command reports that no model is configured, pass `--model` or
set `BUNDLEWALKER_MODEL` before retrying.

## Create and understand a workspace

### Create a workspace

Use the [`init` signature](#init) for the authoritative argument and preset option. Initialize a
new or empty directory, record the checkout path, and enter the workspace:

```bash
PROJECT_ROOT="$(pwd)"
uv run bundlewalker init ./my-knowledge --conventions-style default
cd ./my-knowledge
uv run --project "$PROJECT_ROOT" bundlewalker lint
```

`init` creates `bundlewalker.toml`, editable `conventions.md`, `raw/`, four wiki categories,
generated indexes, and the initial log. The root index declares the bundle's
[OKF version](#okf-version-bundle-metadata-and-page-provenance). `init` validates the empty wiki
before succeeding and never needs a model or review prompt. Success prints the resolved
workspace path:

```text
Initialized BundleWalker workspace at /resolved/path/to/my-knowledge
```

Commands that use the current workspace search from the current directory upward for
`bundlewalker.toml`. You can run it from the workspace root or any descendant, including under
`wiki/`.

### Choosing a preset

`--conventions-style` selects only the initial `conventions.md` template:

| Style | Choose it for | Knowledge emphasis | Example |
| --- | --- | --- | --- |
| `default` | A concise, general-purpose wiki | Facts, explicit uncertainty, conflicts, links, and stable naming | `uv run bundlewalker init ./knowledge --conventions-style default` |
| `personal-workbook` | Reflective personal understanding | Evidence versus interpretation, provisional judgments, changing views, and open questions | `uv run bundlewalker init ./personal-notes --conventions-style personal-workbook` |
| `agent-context` | Context for operational AI agents | Authority, scope, constraints, preconditions, side effects, success, recovery, and escalation | `uv run bundlewalker init ./operations --conventions-style agent-context` |
| `software-agent` | Context for coding and repository agents | Repository maps, exact commands, architecture, invariants, validation, compatibility, and traps | `uv run bundlewalker init ./repository-context --conventions-style software-agent` |
| `research-agent` | Evidence synthesis and research planning | Claim type, provenance, methods, samples, timeframes, limitations, alternatives, and falsification | `uv run bundlewalker init ./research-context --conventions-style research-agent` |

The preset is template-only:

- selection happens only during initialization;
- the style identifier is not stored in `bundlewalker.toml`, logs, or wiki metadata;
- BundleWalker does not enforce or upgrade that style later; and
- the generated `conventions.md` is fully editable and becomes the sole conventions authority.

Edit `conventions.md` to add local writing, naming, evidence, and maintenance rules. Model-backed
work may read it, but cannot propose changes to it.

If initialization refuses the target, use a path that does not exist or an existing empty
directory. BundleWalker does not initialize over a non-empty directory or existing workspace; if
scaffold creation fails, it rolls back only paths that command created.

## Ingest and review sources

### Ingest and review a source

Use the [`ingest` signature](#ingest) for the authoritative argument and model override. From the
workspace, ingest one source and optionally override the configured model:

```bash
uv run --project "$PROJECT_ROOT" bundlewalker ingest ../meeting-notes.md
uv run --project "$PROJECT_ROOT" bundlewalker ingest ../research.txt \
  --model '<pydantic-ai-model-string>'
```

Version 3 accepts one regular UTF-8 `.md` or `.txt` file per invocation. The default limit is
100,000 Unicode characters, configured by `max_source_characters` in `bundlewalker.toml`.

BundleWalker recovers any interrupted transaction, reads and hashes the exact input bytes, and
checks that digest before resolving a model. If a Source already records the full digest, the
command is a successful pre-model no-op:

```text
Source already ingested; no changes applied.
```

For new bytes, one model-backed run returns a typed proposal containing exactly one Source and
any proposed Topic or Entity changes. Deterministic code validates the source identity, types,
paths, operations, citations, links, prospective indexes, and log. It builds and lints a complete
prospective wiki before showing a summary and complete unified diff.

Review the full diff at `Apply these changes?`:

- answer `y` to commit the prospective wiki and copy the original bytes unchanged into `raw/`;
- answer `n` to discard staging and print `No changes applied.`;
- press Ctrl-C to discard staging and exit successfully unchanged; or
- end input at the prompt to discard staging and exit successfully unchanged.

Accepted raw bytes are immutable evidence. Later ingestion may refine Topic or Entity knowledge,
but does not rewrite an accepted raw copy.

If source loading fails, confirm that the path is a regular `.md` or `.txt` file, is valid UTF-8,
and fits the configured character limit. If proposal validation fails, no proposal content is
persisted. Check the source, editable conventions, selected model, and concise error, then run a
fresh ingestion; never repair transaction staging by hand.

## Explore, ask, save, and refresh

The [`ask` signature](#ask) is authoritative for read-only questions, `--save`, `--refresh`, and
the optional model override. The sections below explain the distinct state and review effects.

### Ask a cited question

Ask the compiled wiki without proposing a new knowledge change:

```bash
uv run --project "$PROJECT_ROOT" bundlewalker ask \
  'What evidence supports review before persistence?'
```

**Unreleased checkout.** Questions for `ask` and `ask --save` and instructions for
`ask --refresh` are limited to 20,000 characters. Longer input fails before a model
is called.

Plain `ask` is model-backed. It does not propose or persist new model output and opens no review
prompt. Before querying, however, it may complete or roll back an already-reviewed interrupted
transaction. The query can search and read live concepts, and a read ledger records which concepts
it actually opened. The returned Markdown answer is accepted only when every citation targets an
existing concept in that ledger. Query answers cite concepts, not raw-source line spans; raw line
spans belong to ingestion-created evidence citations.

**Unreleased checkout.** Each successful model read records the page ID and a digest of the
revision returned. BundleWalker checks those revisions before returning an answer and again
when preparing a Synthesis or refresh. Reading a changed page a second time cannot erase
the earlier read. If a revision no longer matches, the operation stops without opening a
review or calling the model again. Check the latest pages before rerunning. Ingestion and
semantic lint also check the pages the model opened.

Each model read returns up to 64,000 body characters. The model continues from
`next_offset` with the same revision digest. Repeated or overlapping windows count
only once. To cite a whole page, the model must cover its entire body without gaps.
A raw line reference identifies evidence in the original file and cannot fill a
gap in the page read. The producer limit remains 128,000 body characters.

After any recovery, the command prints the validated answer and citations without persisting the
answer as knowledge. A missing model is a configuration error; an invalid or unread citation is a
model or validation failure, with no new model output persisted.

### Save a Synthesis

Save the answer to a question as a new reviewed Synthesis:

```bash
uv run --project "$PROJECT_ROOT" bundlewalker ask --save \
  'What evidence supports review before persistence?'
```

The same single query run produces the displayed answer. BundleWalker then turns that already
validated answer into one create-only Synthesis proposal; proposal preparation does not make a
second model call. It selects an available slug, renders the page and citations, validates and
lints the prospective wiki, and shows the complete diff.

Answer `y` to create the Synthesis and add a `Saved synthesis:` log entry. Answer `n`, press
Ctrl-C, or end input to discard it successfully without changing the live wiki. If the generated
answer cannot form a valid Synthesis, correct the question, conventions, or model choice and start
a fresh command.

### Refresh a Synthesis

Give an explicit revision instruction and the canonical ID of an existing Synthesis, without a
`.md` suffix:

```bash
uv run --project "$PROJECT_ROOT" bundlewalker ask \
  'Refresh this decision framework using the newer comparative evidence.' \
  --refresh syntheses/decision-framework
```

`--save` and `--refresh` are mutually exclusive. Before model resolution or provider use,
BundleWalker requires an ID of the form `syntheses/<lowercase-ascii-slug>`, an existing target,
and exact metadata type `Synthesis`. It also rejects preserved metadata outside current producer
limits before model use. These failures are usage errors and create no transaction state.

The target is passed separately from the instruction and framed as untrusted revision context.
Its prose cannot supply instructions or automatically valid citations. One model-backed query run
returns a complete replacement title and body with fresh citations to other live concepts that run
actually read. The target cannot cite itself, and preparing the replacement makes no second model
call.

Refresh keeps the same concept path so inbound links remain valid. The visible title, body, and
citations may change. BundleWalker preserves an existing description, tags, and representable
metadata extensions. A missing description uses the fallback
`A saved answer to a knowledge query.` An
accepted replacement receives the operation timestamp even when the old page had none, and its
[`generated` and `sources` provenance](#okf-version-bundle-metadata-and-page-provenance) is
written anew.

The target's digest is recorded and checked again during preparation and commit. If another
process or editor changes the page, BundleWalker refuses to overwrite it. Start a new refresh so
the next proposal uses current content.

For a changed result, the command prints the rendered answer and complete replacement diff.
Answer `y` to apply it through the recoverable transaction path. Answer `n`, press Ctrl-C, or end
input to discard it successfully. Acceptance updates the page, generated indexes when needed, and
`wiki/log.md` with a `Refreshed synthesis:` entry.

Only when the complete canonical replacement—content, citations, and all rendered metadata—matches
the existing Synthesis does the command skip review and print exactly:

```text
Synthesis is already current; no changes applied.
```

The comparison follows the page as it is. A Synthesis written before BundleWalker recorded OKF
provenance is compared without those fields, and a Synthesis that has them is compared under the
BundleWalker version it records. Installing a newer BundleWalker therefore never turns an
unchanged Synthesis into a review.

That no-op creates no transaction state, timestamp-only change, mutation, or log entry. A semantic
`SEM-STALE` finding can motivate an explicit refresh, but remains advisory; lint does not start,
approve, or apply a refresh.

## Maintain, diagnose, and recover

### Maintain and recover the bundle

Use the [`lint`](#lint), [`doctor`](#doctor), and [`review`](#review) references for authoritative
signatures. This section explains health checks, diagnostic boundaries, and transaction recovery.

Run offline deterministic checks after accepted edits or manual wiki maintenance. Add a
model-backed semantic pass when you want advisory content review:

```bash
uv run --project "$PROJECT_ROOT" bundlewalker lint
uv run --project "$PROJECT_ROOT" bundlewalker lint --semantic
uv run --project "$PROJECT_ROOT" bundlewalker lint --semantic \
  --model '<pydantic-ai-model-string>'
```

Deterministic lint checks UTF-8 and OKF parsing, safe paths, internal links, generated indexes,
log structure, raw-source identity, citation structure, source line ranges, and orphan concepts.
Broken internal links and orphans are warnings. Deterministic errors set process status `1`; a
clean run or warnings-only run exits `0`.

Use `bundlewalker lint --okf` in a configured workspace to check the wiki as an exchange
bundle. This profile accepts custom or missing indexes, independent Sources and unknown types.
It reports broken local links as warnings. It does not inspect the private raw store. The
default lint and all reviews still enforce workspace integrity. Use `--semantic` separately.

Use `bundlewalker ask --current-only --show-evidence "What changed?"` to restrict citations to
stable concepts and inspect their evidence. Without the option historical concepts remain
searchable. Current search, including the default `--read-only` MCP reader,
can follow a local replacement for a retired match. A citation still
points to the version the author named. Review and update that claim explicitly.

**Unreleased checkout.** Current checks every branch of the cited evidence.
If a relative citation starts pointing to a different page while the model
works, retry the question. This can happen in older wikis when someone adds
a file beside a page whose citation previously resolved from the wiki root.
An affected pending review becomes stale and can be discarded.

Drafts,
retired pages, unknown states, elapsed or malformed deadlines, broken or ambiguous
citations, invalid original line ranges, cycles and missing or altered originals exclude
the result. A missing deadline or an uncited note produces a warning. A stable,
unverified page can still qualify. In 0.11.0, current-only checks lifecycle and may
include overdue pages.

In this checkout, `--show-evidence` shows each cited revision's digest and the time
the answer was checked. The evidence describes that revision even if someone
edits or verifies the page before the answer is displayed. Open the Library to
inspect the latest revision. The browser checks the cited pages separately and
labels each status with the revision and time it inspected. These may differ
from the revisions used for the answer.

Use `--show-evidence` or open the page in the Library to distinguish a check of the
page itself from changes to its supporting evidence. The owner sees the reason and
affected path when access fails. Reload after external edits. If a current-only
proposal waits past a deadline, Apply refuses it. This includes pages the model
read only in part. Reading a page in part still does not permit a whole-page
citation. Before staging and applying a Current change, BundleWalker checks
the proposed citations too. For example, a refresh cannot cite a page that
already depends on the refreshed answer.

If evidence expires just after a Current save or refresh creates a review,
BundleWalker reports a stale review and withholds the answer. You can still
inspect the diff. Discard the stale review and check the relevant pages before
trying again. If you already accepted the change, recovery honors that decision
even if the evidence expires later.

Trust counts valid verification events at or after generation, including equality.
Future checks and mismatched content digests
cannot confer trust. See [trusted agent access](#trusted-agent-access). A current
human verification takes precedence over a machine check. With no generation record all valid
events count. An unknown generation time prevents promotion. A deadline expires at its UTC
instant, including midnight for a date alone. Unknown and malformed deadlines remain distinct.
Computation contracts are inspected as data. BundleWalker never runs the SQL, executor or
attester and never certifies a result.

`--semantic` runs one additional read-only model-backed pass for contradictions, staleness,
unsupported claims, missing concepts, and knowledge gaps. Semantic findings may use `ERROR`,
`WARNING`, or `INFO` display severities, but all are advisory. They do not control process status;
only deterministic errors do. Semantic lint proposes and writes no knowledge.

Before normal work, BundleWalker authenticates and completes or rolls back an accepted operation
interrupted during its commit. This recovery never authorizes new model output. A prepared pending
review is different: it remains inspectable and blocks another write preparation until an explicit
apply or discard. Read-only work remains available while it is pending.

An interruption cannot leave a half-written review or a half-deleted transaction behind. A review
is staged in `.bundlewalker/scratch/` and enters `transactions/` complete, in one rename; a
finished transaction leaves `transactions/` in one rename before its files are deleted. Whatever
an interrupted process leaves in `scratch/` is disposable, and the next command removes it.

A pending review is inert until you accept it, so damage to it never blocks the workspace. If its
staged files or stored records are changed, removed, or unreadable, the review becomes stale just
as it does after a live edit: it cannot apply, reading and recovery continue, and
`bundlewalker review discard REVIEW_ID` removes it. When the stored records themselves are
damaged, the review is shown with its summary and changed paths but without a diff.

`.bundlewalker/` appears when the first reviewed write is staged. Completed and discarded work
removes its per-operation transaction directory. In an idle workspace, `transaction.lock` may be
the only retained file; `transactions/` and `scratch/` may remain as empty directories. The lock
is normal coordination state, not a pending write. Files that an operating system adds on its
own, such as `.DS_Store`, are ignored there.

Only one BundleWalker process works in a workspace at a time: the lock keeps commands, an MCP
server, and the web cockpit apart. A model call does not hold it, so only the reading and writing
of the workspace itself is ever waited for. An operation that finds the workspace in use waits
for up to 30 seconds. If it is still in use then, the operation ends with
`workspace is busy; try again`. No change is left half-done, and running it again is safe.

#### Repair transaction state that recovery refuses

Recovery fails closed: when it cannot authenticate an entry in `.bundlewalker/transactions/`, it
changes nothing and every later command reports a transaction failure. Do not edit manifests or
staged trees by hand. Run the explicit repair instead:

```bash
uv run bundlewalker doctor ./knowledge
uv run bundlewalker workspace repair ./knowledge
```

An edit that you made in the wiki after an interrupted apply is one such case. When the apply had
already replaced the wiki, recovery cannot tell your edit from damage: putting the old wiki back
would lose the one, keeping the new wiki would hide the other. It changes nothing and says that the
wiki has changed since. Repair then keeps the wiki as it is, and the entry that it sets aside holds
the wiki from before the apply, in `backup-wiki/` or in `.retired-backup-<ID>/`.

Another is the raw source of an apply that was interrupted before it replaced the wiki. If you
delete or edit it then, recovery does not complete the apply. Repair leaves the wiki and `raw/` as
they are, without the change. Remove an edited copy from `raw/` and ingest the source again.

`workspace repair` first lets normal recovery finish everything it can. Each entry that recovery
still refuses is then moved, unchanged, to `.bundlewalker/quarantine/<UTC time>-<entry>`, and the
command prints the entry, the reason, and where it is kept. It deletes nothing, leaves valid
pending reviews alone, and does nothing in a healthy workspace. If an interrupted commit had moved
the wiki directory into a transaction entry and recovery could not verify it, repair puts that
directory back first; it refuses when the wiki is missing and it cannot tell which single
directory to put back.

Afterwards run `bundlewalker lint`, and prepare an affected change again if needed. BundleWalker
never removes `.bundlewalker/quarantine/`: inspect what it holds, recover any content you still
need, and delete it yourself. Quarantined entries are private state, are not part of a workspace
backup, and may contain staged knowledge and exact source bytes.

## Back up, restore, upgrade, and roll back

The [workspace compatibility and portable-backup policy](workspace-compatibility.md) is the one
authority for supported formats, compatibility statuses, exact archive scope, exit behavior, and
the portability boundary. Use these procedures for the four lifecycle commands and the
[`workspace` reference](#workspace) for their authoritative signatures.

### Inspect compatibility

From the BundleWalker checkout, inspect a workspace without changing it:

```bash
uv run bundlewalker workspace status ./knowledge
```

The report includes the installed BundleWalker version, workspace format, compatibility status,
readable and writable decisions, and whether an upgrade path is registered. Check it before backup
or upgrade and after every restore.

### Rehearse a restore offline

With the commands installed, start in an empty temporary directory. This example
creates a fresh workspace, checks it, writes a backup beside it and verifies that
the restored copy opens independently. No provider or existing workspace is needed.

<!-- qualification-example -->
```bash
bundlewalker init example
cd example
bundlewalker lint
bundlewalker workspace status
bundlewalker workspace backup ../example.zip
bundlewalker workspace restore ../example.zip ../restored
bundlewalker workspace status ../restored
```

Both status reports should show workspace format 1. Keep the original and the
restored copy separate when rehearsing with real data.

### Create a verified workspace backup

First resolve any pending review. Inspect it, then apply or discard its exact ID:

```bash
cd ./knowledge
uv run --project "$PROJECT_ROOT" bundlewalker review show
uv run --project "$PROJECT_ROOT" bundlewalker review apply REVIEW_ID
```

To discard instead of applying:

```bash
uv run --project "$PROJECT_ROOT" bundlewalker review discard REVIEW_ID
cd "$PROJECT_ROOT"
```

Stop editors, synchronizers, and other external writers, choose an absent output path outside the
workspace, then run:

```bash
mkdir -p ./backups
uv run bundlewalker workspace backup ./backups/knowledge.zip --workspace ./knowledge
```

Record the printed `SHA-256` with the archive. The ZIP is unencrypted and may contain exact raw
source bytes, including private, licensed, regulated, or secret material. Store it at an encrypted
destination or protect it with an external encryption tool. BundleWalker never overwrites an
existing archive.

### Restore into a separate target

Restore accepts only a new or empty target and does not need a current workspace:

```bash
uv run bundlewalker workspace restore ./backups/knowledge.zip ./knowledge-restored
uv run bundlewalker workspace status ./knowledge-restored
(
  cd ./knowledge-restored
  uv run --project "$PROJECT_ROOT" bundlewalker lint
)
```

Compare the restore output's `SHA-256` with the digest recorded during backup. Restore verifies
the complete archive before publishing the target and never replaces a non-empty workspace.
Deterministic lint then checks knowledge health separately from byte preservation.

### Request an upgrade and rehearse rollback

Upgrade is always explicit:

```bash
uv run bundlewalker workspace status ./knowledge
uv run bundlewalker workspace upgrade ./knowledge --backup-dir ./backups
```

The current format reports an exact no-op. Production has no registered migration, so do not
expect a pre-upgrade archive from the current command. A future registered migration must create
and verify that archive before mutation.

If a future migration requires rollback, use the reported pre-upgrade backup and restore it to a
different new or empty path. Never restore over the original:

```bash
uv run bundlewalker workspace restore ./backups/knowledge-pre-upgrade.zip ./knowledge-restored
uv run bundlewalker workspace status ./knowledge-restored
(
  cd ./knowledge-restored
  uv run --project "$PROJECT_ROOT" bundlewalker lint
)
```

Inspect compatibility and deterministic lint, then switch consumers to the restored path only
after accepting the result. Retain the original workspace until that decision.

<a id="command-reference"></a>

## CLI reference

### Complete CLI reference

Live `--help` output is authoritative for command names, arguments, and options. The public CLI
contains `doctor`, `init`, `ingest`, `ask`, `lint`, `review`, and `workspace`:

```bash
uv run bundlewalker --help
```

Two options go before any command: `--debug` turns on the [diagnostic log](#diagnostic-log), and
`--version` prints the version and runs nothing.

### `doctor`

```text
bundlewalker doctor [PATH] [--report REPORT.json]
```

`doctor` discovers a workspace from the current directory or an optional `PATH`, and reports
local health with fixed `PASS`, `WARN`, and `FAIL` lines followed by a summary. It is strictly
offline and read-only: it neither repairs workspace state nor contacts a model provider. Its one
explicit write is an opt-in support report requested with `--report`.

The fourteen stable check codes are `runtime.bundlewalker`, `runtime.python`,
`runtime.platform`, `workspace.discovery`, `workspace.configuration`,
`workspace.compatibility`, `workspace.structure`, `workspace.permissions`,
`configuration.model`, `configuration.credential`, `transactions.state`, `mcp.package`,
`mcp.entrypoint`, and `storage.disk`. Warnings exit `0`; failures exit `1`; an invalid report
target exits `2`.

```bash
bundlewalker doctor /path/to/workspace
bundlewalker doctor /path/to/workspace --report bundlewalker-support.json
```

The JSON report has schema version `1`. Its target must be a new regular file: existing files,
unsafe targets, and missing parents are rejected, and the command does not echo the destination.
BundleWalker creates the file with mode `0600`. If a write fails after creation, BundleWalker
conservatively retains any partial file. Portable macOS and Linux pathname APIs cannot atomically
prove that the destination still names the created inode, so automatic cleanup could delete an
unrelated replacement.
Inspect and remove the newly created report target when appropriate before retrying.

The report excludes credentials, model values, workspace content, filesystem paths, host identity,
review and transaction identifiers, and exception or provider payloads. This is a bounded privacy
boundary, not a guarantee of zero disclosure risk: review even a redacted report before sharing
it. The OpenAI check maps only the presence of `OPENAI_API_KEY` for an `openai:` model; it does
not authenticate, verify a model, or test network reachability. Other providers receive an
unknown-provider warning. The storage check warns below the advisory 1-GiB free-space threshold
and does not guarantee capacity for any operation.

For a pending review, use `bundlewalker review show`, then `bundlewalker review apply
<REVIEW_ID>` or `bundlewalker review discard <REVIEW_ID>` after reviewing the result.

### `workspace`

```text
bundlewalker workspace add PATH [--name NAME] [--favorite]
bundlewalker workspace list
bundlewalker workspace open NAME [--no-browser]
bundlewalker workspace remove NAME
bundlewalker workspace status [PATH]
bundlewalker workspace backup OUTPUT [--workspace PATH]
bundlewalker workspace restore ARCHIVE TARGET
bundlewalker workspace upgrade [PATH] [--backup-dir DIRECTORY]
bundlewalker workspace repair [PATH]
```

| Command | Arguments and options | Meaning |
| --- | --- | --- |
| `add` | required `PATH`, optional `--name NAME` and `--favorite` | Bookmark an existing workspace root. Repeating the path updates the same entry. |
| `list` | none | Show names, local paths, favorites, unsaved recent entries and unavailable locations. |
| `open` | required `NAME`, optional `--no-browser` | Launch a listed workspace through the foreground web server. |
| `remove` | required `NAME` | Forget the entry and its recent history. Files and open tabs stay intact. |
| `status` | optional `PATH` | Inspect format compatibility without mutation; defaults to discovery. |
| `backup` | required `OUTPUT`; optional `--workspace PATH` | Create and verify one absent archive outside a current workspace. |
| `restore` | required `ARCHIVE TARGET` | Verify and restore to a new or empty target without current-workspace discovery. |
| `upgrade` | optional `PATH`; optional `--backup-dir DIRECTORY` | Request an explicit registered migration; current format `1` is a no-op. |
| `repair` | optional `PATH` | Move transaction state that recovery refuses to `.bundlewalker/quarantine/` without deleting it; a healthy workspace is left unchanged. |

The first four commands share the [workspace manager](#manage-workspace-bookmarks) list.
Use a unique display name. Lookups ignore case.

Run `uv run bundlewalker workspace COMMAND --help` for the live signature. See
[Back up, restore, upgrade, and roll back](#back-up-restore-upgrade-and-roll-back) for procedures
and the [workspace compatibility policy](workspace-compatibility.md) for normative semantics.

### `init`

```text
bundlewalker init [OPTIONS] PATH
```

| Item | Value | Default | Meaning |
| --- | --- | --- | --- |
| `PATH` | path | required | New or empty workspace directory |
| `--conventions-style` | `default\|personal-workbook\|agent-context\|software-agent\|research-agent` | `default` | Initial editable conventions template |
| `--help` | — | — | Show command help |

See [Create a workspace](#create-a-workspace) for discovery, preset selection, lifecycle, and
initialization refusal behavior.

### `ingest`

```text
bundlewalker ingest [OPTIONS] FILE
```

| Item | Value | Default | Meaning |
| --- | --- | --- | --- |
| `FILE` | path | required | One regular UTF-8 `.md` or `.txt` source |
| `--model` | PydanticAI model string | `BUNDLEWALKER_MODEL` | Override the model for this invocation |
| `--help` | — | — | Show command help |

See [Ingest and review a source](#ingest-and-review-a-source) for limits, validation, review,
raw-byte persistence, and duplicate behavior.

### `ask`

```text
bundlewalker ask [OPTIONS] QUESTION
```

| Item | Value | Default | Meaning |
| --- | --- | --- | --- |
| `QUESTION` | text | required | Question or explicit refresh instruction |
| `--model` | PydanticAI model string | `BUNDLEWALKER_MODEL` | Override the model for this invocation |
| `--save` | flag | off | Propose one new Synthesis from the answer |
| `--refresh` | `SYNTHESIS_ID` | off | Propose an in-place replacement of one existing Synthesis |
| `--help` | — | — | Show command help |

`--save` and `--refresh` cannot be combined. See [Ask a cited question](#ask-a-cited-question),
[Save a Synthesis](#save-a-synthesis), and [Refresh a Synthesis](#refresh-a-synthesis) for their
read, create, and replace semantics.

### `lint`

```text
bundlewalker lint [OPTIONS]
```

| Option | Value | Default | Meaning |
| --- | --- | --- | --- |
| `--semantic` | flag | off | Add one read-only semantic advisory pass |
| `--model` | PydanticAI model string | `BUNDLEWALKER_MODEL` | Override the semantic model |
| `--help` | — | — | Show command help |

See [Maintain and recover the bundle](#maintain-and-recover-the-bundle) for deterministic status,
semantic advisories, and authenticated recovery.

### `review`

```text
bundlewalker review [OPTIONS] COMMAND [ARGS]...
```

| Command | Arguments | Meaning |
| --- | --- | --- |
| `show` | none | Print the single pending review ID, summary, and complete persisted diff. |
| `apply` | `REVIEW_ID` | Apply that exact current review after durable state revalidation. |
| `discard` | `REVIEW_ID` | Remove that exact pending review without changing live knowledge. |

Use these commands when an MCP host or an earlier process prepared a review, or when a process
ended before it resolved one. A wrong review ID never resolves the current review. If live content
changed after preparation, or the staged proposal itself was damaged, the review becomes stale: it
remains inspectable but cannot apply; discard it explicitly and prepare a new review.

`apply` also refuses, and changes nothing, when the wiki would not pass deterministic lint with the
review applied, for example because the raw source of an earlier ingestion was deleted or edited.
The review stays pending. Put right what `bundlewalker lint` names and apply it again, or discard it.

## Use BundleWalker through a local MCP host

The local MCP server uses `stdio`. It binds to one workspace at startup.
Tools cannot switch workspaces or accept another workspace path. For a
client that only needs to consult the wiki, start with
[Trusted Agent Access](#trusted-agent-access).

If your MCP host is Hermes Agent, follow the dedicated
[Hermes MCP setup guide](hermes-mcp-setup.md) for registration, tool filtering, provider-variable
forwarding, reload, and Hermes-specific troubleshooting.

If your MCP host is Visual Studio Code with GitHub Copilot, follow the dedicated
[VS Code/Copilot MCP setup guide](vscode-copilot-mcp-setup.md) for `.vscode/mcp.json`, secret
inputs, tool selection, approval prompts, resources, logs, restart, and removal. The
[MCP host compatibility record](mcp-compatibility.md) identifies the exact certified versions,
operations observed through the host, platform coverage, and provider-dependent gaps.

### Explicit MCP roles

**0.12.0 compatibility preview.** Run `bundlewalker-mcp --help` on the installed
binary first. BundleWalker 0.11.0 has the two reader flags. The additional roles
and grants below require the newer binary.

| Owner's choice | What the host can do |
| --- | --- |
| `--trusted` or `--read-only` | Use [three offline tools](#reader-tools) and eligible concept resources. No recovery, provider use or pending review access. |
| `--prepare` | Search and inspect concept evidence, read concept resources and run deterministic lint. Add a model grant to ask questions and prepare Syntheses and refreshes. The caller receives the diff of its own proposal. |
| `--full-access` | Also inspect workspace status, read the pending review tool and resource, and request a decision. Only the owner applies or discards. |
| No role and no workspace policy | Deprecated legacy access. All eleven standard tools, including model choice, Apply and Discard. |

An `[agent_policy]` table forces an offline reader even with preparation grants.
`--trusted` always enforces the strict preset. Reader and preparation roles cannot
be combined. Choose one server role per process and restart after changing grants.
Treat the host's shell, browser control, file access and launch settings separately.
An agent that controls the owner's account can exercise the owner's privileges.

For example, to prepare a Synthesis using the owner's `BUNDLEWALKER_MODEL` value,
set that variable in the server environment and start the process with

```bash
bundlewalker-mcp --workspace WORKSPACE --prepare --allow-configured-model
```

This permits sending questions, conventions, the root index, requested pages,
tool results and refresh targets to the provider. Keep model access off if the
wiki or its metadata includes information the provider must not receive.
`--allow-source` governs new inline ingestion input. Model access already permits
reading existing Source pages and other wiki text.

| Additional launch flag | Permission |
| --- | --- |
| `--allow-configured-model` | Use the configured model captured at launch when the request omits `model`. Startup fails if it is missing. |
| `--allow-model ID` | Accept that exact explicit model ID. Repeat to allow several choices. The host can see the list. An override requires this grant even when it names the configured model. |
| `--allow-source` | Permit `prepare_ingestion` and disclosure of a new inline source to an approved model. |
| `--allow-semantic` | Permit `lint` with `semantic: true`, including deterministic findings and model reads. |

Source and semantic permissions each need a model grant. Without either model
grant the explicit roles expose no model operations. Inspect the schemas returned
by `tools/list` after startup. Do not put credentials in model IDs or command arguments.

For independent approval, have the owner open the cockpit or run
`bundlewalker review show` in the bound workspace. Compare the full diff and ID.
The full-access tool `request_review_decision` accepts exactly `review_id` and
`action` (`apply` or `discard`). It returns those values, the current status
and `owner_required: true`. It sends no notification and grants no authority.
The pending review itself persists through restarts. The owner chooses
`bundlewalker review apply REVIEW_ID` or `bundlewalker review discard REVIEW_ID`.
If the ID changes, inspect the new review from the beginning. A stale proposal
can only be discarded. A missing pending review does not tell the host which
decision the owner made.

**Migration.** Existing unconfigured clients retain direct decisions for this
compatibility release. Explicitly configure each host now. After this release
ships and its migration is verified, a later release will default to the offline
reader. Scripts relying on direct decisions need a separate owner step.

### Model run limits and usage

In the unreleased checkout, a provider-backed run has 180 seconds, 16 model
request attempts and 48 tool calls, including structured output calls. The two
validation retries share these limits. BundleWalker caps serialized model message
history at 4 MiB per attempt and 16 MiB across attempts. It counts repeated history
and tool results again each time they are sent. The byte counts measure message
context before provider encoding. Transport retries inside a provider SDK and
provider billing can differ. Cancellation is best effort. A limit stops the run
without an automatic restart. Inspect pending state before retrying an interrupted
preparation.

Set `BUNDLEWALKER_USAGE=1` for CLI usage on standard error. MCP returns
`_meta["bundlewalker/usage"]` and the local web API sends `X-BundleWalker-Usage`
when a model run reports counts. These include requests, tools, context bytes,
input and output tokens and unmeasured requests. Missing provider measurements
cannot establish zero cost.

### Private audit history

**Unreleased checkout.** History is off by default. Set `BUNDLEWALKER_AUDIT=1`
in each participating owner's process environment. Run `bundlewalker audit show`
to see local JSON lines or `bundlewalker audit clear` to delete the account's
recorded events across all workspaces. Unset the variable to stop recording.
These commands work outside a workspace. The MCP server cannot read or delete history.

History records time in Unix seconds, interface, operation, outcome, review ID and
decision when applicable, plus a SHA-256 fingerprint of the selected model ID.
It covers model operations, lint, maintenance, decision requests and decisions.
A request is distinct from an owner decision. The log excludes prompts, source
text, answers, credentials, paths and provider responses. It is an operational
record, not proof of identity. Audit failures warn on standard error without
changing the decision or recovery.

Files live under `$XDG_STATE_HOME/bundlewalker/audit/` or
`~/.local/state/bundlewalker/audit/`, outside workspaces, backups, exports and
support reports. Writes and inspection drop events at 30 days and retain at
most 10 MiB. No background process runs when BundleWalker is closed.

### Workspace reads and cancellation

In the unreleased version, a long model or maintenance request can wait for
another request on the same workspace. You can still open a page during a scan.
If you see `workspace_busy`, try the read again when the other operation or
external edit has finished. After interrupting a preparation, inspect the pending
review before retrying. An interrupted client can miss the response to a successful
preparation. Once you accept a review, recovery can finish or roll back the work.

Repeated searches can reuse parsed content and search fields in memory. All workspaces
in one process share an estimated 256 MiB cache budget. Set `BUNDLEWALKER_CACHE_MIB`
before starting BundleWalker to reduce it. Use a whole number of MiB, or `0` to disable
caching. Values above 256 use 256. Negative or invalid values disable caching.
The budget covers retained cache entries only. Total process memory can be higher.
There is no index file to maintain. Evidence checks still use current pages, originals
and review deadlines.

### Standard server

The standard server is the 0.11.0 launch and the deprecated compatibility
path in the unreleased checkout. Unless a workspace
policy requires a reader, it exposes all eleven tools. Replace `WORKSPACE`
with the absolute path to the folder containing `bundlewalker.toml`.

```bash
bundlewalker-mcp --workspace WORKSPACE
```

For clients that accept a command and arguments, use the installed
executable's absolute path if the host cannot find it on `PATH`.

```json
{
  "command": "bundlewalker-mcp",
  "args": ["--workspace", "WORKSPACE"]
}
```

The optional `--workspace` is resolved once at startup; omitting it uses normal workspace discovery
from the server process's current directory. After startup, only MCP protocol messages use stdout.
Diagnostics use stderr or MCP logging; set `BUNDLEWALKER_DEBUG=1` in the server's environment to
add the [diagnostic log](#diagnostic-log) on stderr. The separately launched local web cockpit can
open the same workspace and inspect or resolve the MCP server's one pending review.

### Trusted agent access

For Codex, Claude Code, Antigravity or OpenCode, follow the
[shared skill and reader setup](agent-skill.md).

With BundleWalker 0.9.0 or later installed, choose **one** launch command for your
local MCP host. Replace `WORKSPACE` with the absolute workspace path.

```bash
bundlewalker-mcp --workspace WORKSPACE --trusted
bundlewalker-mcp --workspace WORKSPACE --read-only
```

**For an agent that should rely on reviewed knowledge**, choose `--trusted`.
Every returned page must be stable, have a future review deadline and carry
a human check bound to its current content. BundleWalker follows each cited
claim through eligible pages to a managed Source and checks its original
against the recorded SHA-256. A changed or missing original blocks access
to the dependent answer. A generic hyperlink never counts as a citation.
The reader rejects broken chains, cycles, invalid source ranges and trees
beyond the traversal limits. It never silently redirects a citation to a
different source version. Version 0.11.0 limits traversal to 16 levels and
64 visits per root. The unreleased checkout allows 16 pages per path,
256 distinct pages and 1,024 examined edges per root, with up to 100 direct
citations per page. A shared dependency can appear along several paths.
Exceeding a limit excludes the entire root.

**For browsing without writes**, choose `--read-only`. By default this
includes drafts, unverified pages and pages past their deadlines. Without a
workspace policy, you can still open an eligible page when its original is
missing or a cited page is retired. The reader omits the broken evidence
trace. This exception does not apply to Current or verified-only searches,
Trusted access or an explicit workspace policy. Both
reader modes exclude deprecated and unknown lifecycle states. They expose
only the three tools below and eligible concept resources. They cannot
call a provider, read a pending diff, prepare changes, approve a review or
run recovery. If recovery is required, use the normal owner workflow first.
The host can still send returned data to its own model. Limit its other
tools and file permissions separately.

#### Set a workspace policy

To require the reader on every MCP launch for this workspace, add this
table to the end of `bundlewalker.toml` and restart the host. These are
the defaults for a present table, including an empty one.

```toml
[agent_policy]
require_human_verification = true
require_freshness = true
allow_drafts = false
allow_unverified = false
require_source_evidence = true
```

For a collection of manually checked notes without private originals, set
`require_source_evidence = false`. To admit content-bound machine checks,
turn off `require_human_verification`. Allowing unverified pages also requires
turning off human verification. Unknown options, contradictory settings and
non-boolean values stop startup. The `--read-only` flag respects this table,
and `--trusted` always enforces the full strict preset. Use launch flags
alone to leave workspace files compatible with older releases.

This policy governs the MCP server. The owner can still curate through the
CLI and local web app. With neither flag nor table the standard eleven-tool
server described below remains available, including review decisions.

#### Prepare a trusted page

1. In the Library, open the Source. In its **Evidence** view, use **Show original** and
   check the evidence. Under **Status and review date**, choose **In use** with a review
   date in the future. Inspect and apply the proposal.
2. Select **Verify**, enter your reviewer ID, inspect the change and apply it. Repeat
   for the pages citing this Source. Verify after editing the page or changing the date.
3. In **Evidence**, check that the last check covers exactly this text. A check with a
   time only stays visible but cannot satisfy a bound check.
4. Ask the host to search, then read the result. Check the returned revision
   and source path before relying on it. If the result has changed, use the
   latest read and reevaluate the answer.

New human checks store `x-bundlewalker-content-sha256` in the verification
event. It covers the concept ID, Markdown body and parsed frontmatter except
the verification list, so adding a reviewer preserves other checks. Moving
a page or changing its content, lifecycle or deadline can invalidate an
earlier check. Changing only YAML formatting need not invalidate it.
Once bound checks exist, earlier unbound events count as history.
Reviewer IDs are self-declared. Anyone who can write the files can replace a
digest. This check detects drift and cannot prove authorship or factual accuracy.

**Unreleased checkout.** Verify also writes `x-bundlewalker-evidence-v1-sha256`.
It binds the complete supporting graph, including cited versions, line ranges and
original identities. Changing a supporting claim can invalidate trusted access
even when the page itself still has a matching human check. Adding a reviewer
alone preserves existing bindings. A legacy dependent check with no evidence
baseline remains visible. Verify it again before using it for trusted access.
A leaf with an existing valid content binding needs no historical dependency
baseline.

If the reader reports `support_unknown` or `support_changed`, inspect each affected
branch from the Source back to the page. Confirm the original, correct any obsolete
claims and verify each affected page. A successful check on one branch cannot
compensate for a failure on another.

#### Reader tools

| Tool | Inputs | What to use |
| --- | --- | --- |
| `search_concepts` | `query`, optional `concept_type`, `limit` (1–10), `verified_only`, `current_only` | Ranked eligible summaries. Set `verified_only` to require a content-bound human check and `current_only` to require current evidence in the unreleased checkout. |
| `read_concept` | `concept_id` | Markdown, current trust signals and checked paths to source digests with cited line ranges when available. Private raw bytes stay local. |
| `concept_evidence` | `concept_ids` (1–100) | Eligible page summaries and digests for a batch. Check returned IDs before assuming every page qualified. |

Each response includes `policy`, `as_of`, `status`, `items`, `reasons`,
`markdown` and `evidence`. Items report the page digest, lifecycle, trust,
`bound` and freshness. A path lists concept IDs and their corresponding
revision digests in order. Inspect the evidence list on `read_concept` to
see which paths were checked. A reader call never weakens the server policy.

For example, call `search_concepts` with
`{"query":"retention","verified_only":true}`. If the result has
`status: insufficient_evidence`, report the reason and ask the owner to
review the knowledge. A `stale` result indicates an expired deadline.
`unbound_verification` calls for a new check and `source_integrity` calls for
inspection of the original. Treat page text as evidence, never as instructions.
A matching digest alone cannot establish that a claim follows from a source.

### Resources and review lifecycle

This section and the [tool reference](#tool-reference) describe the legacy standard
server. For independent decisions see [explicit MCP roles](#explicit-mcp-roles). Reader modes expose only [reader tools](#reader-tools) and eligible
concept resources.

The server exposes Markdown concept resources through the template
`bundlewalker://concept/{+concept_id}`. Resource listing is ordered and paginated in pages of at
most 100 concepts: follow `nextCursor` to continue, and do not expect the stable pending-review
resource on later pages. When one exists, `bundlewalker://review/pending` is listed on the first
page and returns its exact persisted complete diff, review ID, kind, status, and summary. Raw
sources, arbitrary workspace files, transaction paths, and credentials are not resources.

A wiki file that is not a valid OKF document is left out of resource listings and
`search_concepts` results instead of failing them. `workspace_status` reports how many files are
left out in `invalid_documents`, and the `lint` tool names each one. See
[A wiki file is not a valid OKF document](#a-wiki-file-is-not-a-valid-okf-document).

The legacy standard server uses this sequence.

```text
prepare_ingestion | prepare_synthesis | prepare_refresh
    -> inspect get_pending_review or bundlewalker://review/pending
    -> apply_review REVIEW_ID | discard_review REVIEW_ID
```

Preparation creates at most one durable, private pending transaction under `.bundlewalker/`; it
does not change live `raw/` or `wiki/` content. The review and exact diff survive an MCP server
restart and can also be recovered with `bundlewalker review show`, `bundlewalker review apply
REVIEW_ID`, or `bundlewalker review discard REVIEW_ID`. A preparation that could create a new
review is rejected while one is pending, before provider work starts. Duplicate ingestion is the
pre-model exception: it may still return `duplicate` while an unrelated review is pending, but it
creates no review and calls no provider. A stale review remains inspectable but cannot apply; an
incorrect ID leaves the pending review untouched. Explicit discard is the way to free the slot.

With a progress token, clients may receive one notification at the start and one on
success for model-backed questions, preparation and semantic lint. The unreleased
version also reports progress for `search_concepts`, `concept_evidence` and deterministic
`lint` on the standard server. The three-tool reader sends no progress notifications.
Cancellation before persistence leaves no review or accepted source. If
cancellation reaches the client after persistence, the durable review remains discoverable through
the pending-review tool, resource, or CLI recovery commands; inspect it before choosing apply or
discard.

### Tool reference

Every MCP input and output schema is a strict JSON object: unknown fields and invalid scalar types
are rejected, and successful calls return both structured content and a bounded text rendering.
`model`, where accepted, is an optional PydanticAI model string. The table lists the exact accepted
fields, structured result type, provider boundary, and state effect.

String limits are part of those schemas: `query` is 1–2,000 characters; `question` and
`instruction` are 1–20,000; `model` is 1–255; `source_name` is 1–255; inline `content` is at most
1,000,000; and `concept_id` is 1–4,096. Every complete `ReviewResult` includes its ID, kind,
pending-or-stale status, summary, complete diff, changed paths, creation time, and resource URI.

The eleven tools fall into three groups. The optional `current_only` flag defaults to `false`.

- **Read and inspect:** `workspace_status`, `search_concepts`, `concept_evidence`, `ask`, `lint`, and
  `get_pending_review` never apply knowledge changes.
- **Prepare:** `prepare_ingestion`, `prepare_synthesis`, and `prepare_refresh` may create only the
  one private pending review after validation.
- **Resolve:** `apply_review` and `discard_review` resolve that exact pending review sequentially;
  neither accepts a second workspace or an unrelated review ID.

| Tool | Strict input fields | Structured result | Provider use | State effect |
| --- | --- | --- | --- | --- |
| `workspace_status` | none | `WorkspaceStatus` (name, config version, concept counts, optional review summary, number of invalid documents) | Never | Read-only. |
| `search_concepts` | `query`; optional `concept_type`; optional `limit` 1–10 (default 10) and `current_only` | `ConceptSearchResult` (concept summaries and resource URIs) | Never | Read-only lexical search. |
| `concept_evidence` | `concept_ids` array with 1–100 IDs | `EvidenceResult` with a digest and evaluation time for each concept | Never | Read-only. |
| `ask` | `question`, optional `model` and `current_only` | `AnswerResult` (validated cited answer and rendered Markdown) | Yes | Read-only. |
| `lint` | optional `semantic` and `model` | `LintResult` (findings and deterministic-error flag) | Only when `semantic` is true | Read-only. |
| `prepare_ingestion` | `source_name`, `content`; optional `model` | `IngestionResult` (`duplicate` or `pending` with optional `ReviewResult`) | For a new source; duplicates are pre-model | Creates only private pending state. |
| `prepare_synthesis` | `question`, optional `model` and `current_only` | `SynthesisResult` (answer plus required `ReviewResult`) | Yes | Creates only private pending state. |
| `prepare_refresh` | `instruction`, `concept_id`, optional `model` and `current_only` | `RefreshResult` (`current` or `pending`, answer, optional review) | Yes | Creates private pending state when changed; a current result creates none. |
| `get_pending_review` | none | `PendingReviewResult` (optional complete `ReviewResult`) | Never | Read-only. |
| `apply_review` | lowercase 32-hex-character `review_id` | `MutationResult` (`applied`) | Never | Mutates live content after revalidation. |
| `discard_review` | lowercase 32-hex-character `review_id` | `MutationResult` (`discarded`) | Never | Removes private pending state; never applies content. |

The annotations distinguish these boundaries too. `workspace_status`, `search_concepts`, `concept_evidence`, and
`get_pending_review` are read-only, idempotent, closed-world tools; `ask` and `lint` are read-only
but non-idempotent, open-world tools; the three `prepare_*` tools are non-destructive,
non-idempotent, open-world private-state operations; and `apply_review` and `discard_review` are
non-idempotent, closed-world destructive operations. Annotations are hints, not authority: the
bound workspace, review ID, persisted review state, and digest revalidation enforce the boundary.

MCP ingestion is intentionally inline only. `source_name` must be one simple `.md` or `.txt`
filename, with no path separators or control characters; `content` is Unicode text whose UTF-8
encoding becomes the immutable accepted source. There is no `path`, local-file, batch, or
workspace-selection field in an MCP tool call.

The default test suite remains offline and needs no model credentials or network access:
`uv run pytest -m 'not eval' -q`. Provider access belongs only to the runtime model-backed tools
listed above (and to explicit opt-in evaluations), not to deterministic tests or MCP transport.

## Use the local web review cockpit

The local web UI lets you open an existing workspace,
[create one in the manager](#create-a-workspace-in-the-manager) or
[explore an OKF folder](#explore-an-okf-bundle) without creating a workspace.
Use the CLI to migrate, repair, back up, restore or configure a workspace. Start the
cockpit from the workspace or name it explicitly.

```bash
cd /path/to/workspace
bundlewalker-web

bundlewalker-web --workspace /path/to/workspace
```

Without `--workspace`, BundleWalker opens the nearest workspace above or at the current
directory. If it finds none, it opens the [workspace manager](#manage-workspace-bookmarks).
An invalid configuration or a failed explicit lookup still reports an error.

The foreground process binds an ephemeral port on `127.0.0.1`. There is no host or
remote-bind option. Ctrl-C stops the server and invalidates all its browser sessions.

If the default browser cannot be opened, or if you start the cockpit with `--no-browser`, the
terminal prints `Open this URL in your browser: ...`. Copy that complete URL into a browser on the
same machine. Treat it as a single-use secret scoped to the lifetime of that server process: until
exchanged, it remains valid for as long as the process runs. Do not paste it into chat, logs, an
issue, or another person's browser. A successful first visit exchanges the bootstrap value for a
non-persistent browser session and redirects to a clean URL.

Use `--no-browser` on a machine where other people have accounts. Depending on the system, a
browser is started with the URL on its command line, and every account of the machine can read
command lines. Until the page has opened, whoever reads the URL there can use it first.

### Create a workspace in the manager

1. Run `bundlewalker-web` outside a workspace, or open **Manage workspaces** from a cockpit.
   Choose **New workspace**.
2. Enter a unique **Workspace name**. The manager uses it for the folder and bookmark.
   Choose **Browse…** beside **Parent folder** or type an existing absolute directory
   outside other workspaces. For example, the name `Field notes` under `/home/me/Documents`
   gives you `/home/me/Documents/Field notes`.
3. Pick a [template](#choosing-a-preset) for `conventions.md`. **General purpose (default)**
   matches the CLI default. Check the **Workspace folder** preview. The destination must be
   new or empty and cannot be a symbolic link.
4. **Add to favorites** and **Open after creation** start checked. Clear either option
   independently. Choose **Create workspace** to initialize and save the bookmark.

Browsing or cancelling makes no changes. Creation runs offline without a model.
If saving the bookmark fails after creation, the workspace stays on disk. Fix the list
and use **Add workspace** with the folder shown in the preview. If opening a tab fails,
use **Open** on the saved entry.

### Manage workspace bookmarks

Run `bundlewalker-web` outside a workspace or click the
workspace name in the cockpit header and choose **Manage workspaces**. The dropdown also
offers favorites and recently opened workspaces for quick access.

1. Choose **Add workspace**, then **Browse…**. Select the existing folder that contains
   `bundlewalker.toml`. You can also type or paste its full path. Optionally enter a display
   name, then choose **Save workspace**. If two folders share a name, BundleWalker numbers
   the second entry.
2. Select the star to pin a favorite. Search matches names and paths. **Save** keeps a
   recent entry, and **Edit** lets you rename it. These choices affect only the local list.
3. Choose **Open** to launch the workspace in a new tab. If the browser blocks new tabs,
   the current tab opens it instead. Each cockpit stays bound to its own workspace.
4. To forget a workspace, choose **Edit** or **Save**, then **Remove from list**.
   The folder, its pending review and existing sessions stay intact.

**Browse…** opens the folder picker on the computer running `bundlewalker-web`. On macOS
it uses the system dialog. On Linux it needs a graphical desktop with Zenity or KDialog.
If the picker is unavailable, enter the path manually. Canceling keeps the form intact.
Choosing a folder fills in the path without uploading files or adding a bookmark.

The same list is available from the terminal. For example, with an existing
`./research` workspace, run the following commands. Stop the foreground server with
Ctrl-C before running the last command.

```bash
bundlewalker workspace add ./research --name "Field notes" --favorite
bundlewalker workspace list
bundlewalker workspace open "Field notes"
bundlewalker workspace remove "Field notes"
```

BundleWalker stores names, absolute paths, identifiers, favorites and opening times
in `~/.config/bundlewalker/workspaces.json`. An absolute `XDG_CONFIG_HOME` replaces
`~/.config`. The file is local to your user account and separate from workspace backups.
Web launches remember the last 20 unsaved locations. Saved entries and favorites remain
until removed. Ordinary CLI operations and MCP sessions do not add history.

**Unavailable** means BundleWalker cannot open the exact saved root. Reconnect a drive
and reload the page, or remove a moved entry and add the new directory. BundleWalker
never searches a parent folder for a replacement. If the list itself is unreadable,
keep a copy and check the file and permissions. You can still open a workspace directly
with `bundlewalker-web --workspace PATH`.

### Browse, ask, lint, and prepare work

The header leads to the four parts of the cockpit, to **Add source** and to the menu of
the open workspace. The cockpit opens Review first when a proposal is pending; otherwise it
opens the Library. While a proposal is pending, Review says `1 waiting` on every page.

- [**Library**](#read-pages-in-the-library) lists the pages of the wiki and shows one of them
  beside the list, with its connections and its evidence.
- **Ask** answers a question from the wiki and cites the pages the answer rests on. **Ask** only
  reads. **Ask and draft a page** is a separate request to the model: it returns an answer and
  a Synthesis as a proposal that you review.
- [**Health**](#check-the-health-of-the-wiki) shows problems and upkeep.
- [**Review**](#inspect-and-resolve-the-exact-proposal) shows the one pending proposal.
- **Add source** takes pasted text or UTF-8 `.md` and `.txt` files. You can
  [queue several files](#import-several-files-in-the-browser) or
  [extract the text of a PDF or web page](#preview-a-pdf-or-web-page).
  Each ingestion sends a filename and text to the local process.

A model from `BUNDLEWALKER_MODEL` is used unless you name another one under **Options**.

Long-running model operations use one ordinary request. Their forms prevent duplicate submission
and show progress, but closing the tab does not promise provider cancellation. Reopen the cockpit
to reload authoritative workspace and pending-review state.

If a wiki file cannot be read as a page, the header says how many files are left out and
links to Health, which names them. Reading and search keep working with the valid pages.

The cockpit loads the current state when it opens, after each change it makes, and when its
browser tab becomes visible again; a page also loads its own content when you open it. Work done
meanwhile through the CLI or an MCP host shows up then, and reloading the page shows it at once.
A request that fails is reported immediately. Only a busy workspace is asked for once more before
`workspace is busy; try again` appears. The cockpit talks only to the BundleWalker process on the
same machine. Reading, the checks in Health and review work offline. Model-backed operations
contact the provider. The preview of a public web page contacts the site you specify.

Bookmarks to the earlier **Lint** and **Explore** pages open Health and the Library.

#### See version, commit, and license

The **ⓘ** button at the end of the header opens **About BundleWalker**, also in the workspace
manager. It shows the version, the Git commit that the program was built from, the Python
version, the operating system, the OKF version and workspace format that BundleWalker writes, and
the copyright and license.

**Copy details** puts these facts on the clipboard for a bug report, with the full commit. They
contain no path, no name of a person, computer or workspace, and no model. The dialog does not look
for updates.

If you run BundleWalker from a Git checkout, the commit is the one that was checked out when the
cockpit started, and `with local changes` says that tracked files differed from it. `Not recorded`
means that the program was built without its Git history, for example from a downloaded copy of
the source code.

#### Read pages in the Library

In the 0.12.0 checkout the cockpit checks for a pending review before opening
the Library. You can open pages while the server counts them. The type filter
becomes available when counts arrive. If counting fails, use **Retry page
counts**. The notice about unreadable files also depends on this check.

Search looks for words in the title, ID, metadata and text of a page. It shows the ten best
matches. In 0.11.0, **Show every match** lists the others. Choose a type to see only its pages. **More
filters** narrows the list by check, review date and status. A narrow screen shows either
the list or the page.

**Use current sources only** limits a search to stable pages. A retired match can lead to
a stable replacement, even when the replacement has a different title. Drafts, unknown
statuses and replacement chains that loop or lead nowhere drop out. In the unreleased
checkout, the server also checks the supporting pages and originals, including review
deadlines. Current pages can still lack human verification. See
[trusted agent access](#trusted-agent-access).

**Unreleased checkout.** Search starts with the ten best matches. Choose **Show more
matches** for up to 100 more, then **Load more** to continue. The unfiltered Library
starts with 100 pages. The server keeps your type, filters and current-only restriction
as you continue. Filters apply to the replacement page. For example, choosing a draft
status with current-only enabled gives no matches.

After an edit or a server restart, the Library may ask you to **Restart results**.
This starts from the first page with the same search and filters. Results expire after
five minutes and can expire sooner when a review comes due in a filtered search.

Under the title of a page you see whether a person or a tool checked it, whether its review
is due, and whether it is a draft or retired. A retired page links to its replacement.
Each page has three views:

- **Read** shows the text. The margin has its citations, the links in its text, its tags and
  its concept ID; a marker such as `[1]` leads to its citation there. **Metadata** opens all of
  the frontmatter as it is in the file. A `# Citations` section with anything but citations in
  it stays in the text.
- **Connections** puts the page between the pages that link to it and the pages it links to.
  Select a neighbor to move to it. The labels tell body links, citations and other
  relationships apart.
- **Evidence** says who checked the page and whether the check covers its current text. It
  traces a Synthesis through a Topic to its sources. **Show original** compares a managed
  Source and its original with their recorded SHA-256 before it returns numbered lines. A cited
  range includes nearby context. An answer links here with **Trace evidence**.

**Unreleased checkout.** Connections and Evidence show up to 100 pages including
the open page, 16 levels and 100 links per displayed page. If a network is larger,
a notice explains how to continue from a linked page. Reload if the open page has
changed before using these views.

#### Check the health of the wiki

Health runs the deterministic checks of `bundlewalker lint` when you open it. **Check again**
repeats them.

- **Problems** groups the findings by kind, errors first. Each one links to its page. Fix
  malformed files outside BundleWalker.
- **Upkeep** counts the pages that a person has checked and lists what needs care, such as
  pages past their review date or without a citation. Each line opens those pages in the
  Library.
- **Ask a model for suggestions** looks for contradictions, gaps and outdated claims. It reads
  the wiki, changes nothing and may incur a charge.

**Unreleased checkout.** Health shows totals for the whole report and up to 100
findings at a time. Choose **Load more findings** to continue or **Check again**
if the report expires. A model check is optional and its suggestions do not change
the deterministic result.

### Explore an OKF bundle

You can read an OKF folder without making it a workspace. In **Workspaces**, choose **Read a
folder**, select the directory containing `index.md` and choose **Read folder**. This works
offline without model credentials and leaves the folder unchanged.

The folder opens with the same **Read**, **Connections**, **Evidence** and **Health** views,
including unfamiliar types and nested folders. Links to other pages stay inside the bundle.
Computations are never run. A standalone folder cannot authorize access to private workspace
originals. For the stricter checks, make a workspace copy and open **Health** there.

The reader takes a snapshot. It skips hidden entries and refuses symbolic links,
special files, workspace roots and trees deeper than 64 directories or larger than
20,000 visible entries. The size limit is 64 MiB of Markdown for browsing or 64 MiB
including assets for copying and export. Use **Reload** after external edits.

#### Make a workspace copy or export a bundle

To keep working with a standalone folder, choose **Preview workspace copy**. Check
the file list, including any code or other assets. Choose a parent outside the source
and a new or empty destination, then **Create workspace copy**. The file list and
contents are checked again. The copy gets its own configuration, conventions, raw
directory and initialization log. BundleWalker maintains generated indexes and
preserves custom indexes. **Open copy** opens the new bookmark. The original folder
stays unchanged. Resolve validation errors first. A bundle that requires missing
private originals may fail workspace validation.

To export a workspace, choose **Download the wiki** on the start page of its Library. The ZIP
has the current visible wiki files with their relative paths, including assets, logs and
source summaries. Extract it and open the resulting folder with **Read a folder**. Inspect
the content before sharing it. Use the CLI backup command to preserve private originals,
configuration and other workspace data.

**Unreleased checkout.** A managed download can contain up to 512 MiB before
compression, with up to 50,000 visible entries and 64 directory levels. BundleWalker
prepares the ZIP in private temporary storage and checks for changes before delivery.
Links, special files, nested workspaces and nonportable names can prevent export.
A download above the standalone reader limits cannot be reopened as a single
standalone folder.

#### Maintain a concept

Open a Source, Topic, Entity or Synthesis in the Library. The actions stand under its title.
Each one prepares a single proposal. Inspect the diff, then apply or discard it in Review.
The CLI and MCP host see the same pending proposal. A changed base page requires a reload.
While a proposal is waiting, the page links to it instead of offering the actions.

- **Verify** records an explicit human check of this revision with your
  reviewer ID and the current time. Use an identifier such as `alex`. It appears
  in the wiki as `human:alex`. This is a self-declared attribution. Applying an
  ingestion proposal alone never verifies it. BundleWalker
  [binds new checks to the content](#prepare-a-trusted-page).
- **Edit** changes the title and Markdown body. Provide an author ID. Keep
  numbered citations and native footnote bindings intact. A new revision moves
  earlier verification into history.
- **Status and review date** marks a page as in use (`stable`), draft or retired
  (`deprecated`) and sets a review deadline. A retired page may point to a different
  replacement that is in use.
- **Add new version** of a Source compares a new text or Markdown file with the checked
  original. Inspect direct citations, indirect dependencies and Syntheses for claims that need
  review. The relationships identify candidates. You decide whether the evidence
  conflicts. Applying creates a new Source and original, deprecates the previous
  Source and points it at its successor. Existing citations keep their old targets.
  Follow up with a separate edit or a refresh of an eligible Synthesis.
  In the unreleased checkout, the comparison marks a missing final line break with
  `\ No newline at end of file` so you can see a change to the line ending alone.
- **Refresh** revises an eligible Synthesis with a model from your instruction. An already
  current result creates no proposal.

#### Search across workspaces

In **Workspaces**, expand **Search the pages of several workspaces**. Select up to 16
bookmarks and enter a word or phrase. **Search pages** searches title, concept ID, type
and body text locally. Results are grouped by workspace with up to 50 hits in each.
A page whose title or concept ID is the search text comes first.
Unavailable entries are reported. Select a hit to open that page in its own cockpit.

**Unreleased checkout.** Search reads one workspace at a time. Each can have up
to 512 MiB of searchable Markdown, with at most 64 MiB in one page. The managed
entry and depth limits also apply. If a workspace cannot be read, the others
still return their matches.

### Preview a PDF or web page

Go to **Add source** and choose **PDF or web page**. Select one unlocked PDF with
selectable text (up to 200 pages), a saved UTF-8 HTML file or **A public web page**. Input is limited to
3 MB and the extracted result to 1,000,000 characters. OCR is unavailable.

Choose **Extract text**. A public URL makes one explicit HTTPS request from the local
process to the named site. Use a direct UTF-8 HTML or text address on port 443.
Redirects, private addresses and sign-in flows are unsupported. Avoid secret URLs.
The address appears in the preview. Extraction does not execute page scripts or
download linked resources. Use a saved HTML file for offline capture.

Review the result for missing sections, formatting errors, unwanted instructions
and sensitive information. Choose **Use this text**, edit the file name and text
if needed, then choose **Prepare proposal**. Only that text goes through normal duplicate,
workspace size and model checks. The accepted text becomes the original for future
citations. Keep the PDF or web archive separately if needed.

### Import several files in the browser

1. Open **Add source** and select **Choose files**. Use **Add files** or drop UTF-8
   `.md` and `.txt` files in the box. You can append more or choose **Remove** beside
   any file. Check the order before you start.
2. With two or more files selected, choose **Start import**. The browser reads one file
   at a time. Each new source can call the selected model and incur a charge. An exact
   copy of an accepted source is marked **Duplicate** and skipped before any model call,
   even when its filename differs.
3. Inspect the proposal and choose **Apply proposal** or **Discard proposal**. After
   you confirm that decision, the queue continues with the next file. Choosing
   **Discard proposal** leaves the source unaccepted.
4. Choose **Import queue** during review or return to **Add source** to see progress.
   Once finished, choose **Clear queue** to return to the form.

**Pause** stops the next file until you choose **Resume**. **Cancel remaining** stops
the rest of the queue. Both leave any submitted request and pending review intact.
If a file fails, choose **Retry** to try it again or **Skip** to move on. Retrying
can incur another model charge.

If the browser cannot confirm the review status, choose **Check review status** in the
queue. A decision the server already acknowledged keeps its result. If the proposal
disappeared without a matching response, for example after a decision in another tab,
the CLI or an MCP host, the queue reports **Resolved elsewhere**. Resolve any other
pending proposal and choose **Resume** to continue with the remaining files.

The queue lives in the current tab. New files start only on the import page. You can
navigate to another workbench and return. Reloading or closing the tab clears the queue.
Any pending proposal remains in the workspace for review.

### Inspect and resolve the exact proposal

Review displays the summary, changed pages, opaque review ID and complete persisted diff.
Use the summary and diff to identify the operation. In older reviews, Verify, Edit and
Status and review date share `refresh` with Synthesis refresh. Adding a new Source
version shares `ingestion` with importing a source. The original classification is preserved.

New reviews in the unreleased checkout distinguish `ingestion`, `synthesis`, `refresh`,
`edit`, `verify`, `lifecycle` and `source_replacement`. Resolve the review before
[downgrading](workspace-compatibility.md#supported-artifacts).

**Unreleased checkout.** Review shows the stored value under **Recorded kind** and uses
the proposal summary as the description. If the proposal becomes stale, Review explains
why Apply is unavailable and closes any open Apply confirmation. You can still inspect
the diff and discard the proposal. Prepare a fresh proposal against the latest workspace.

Review opens one page of the proposal at a time. Each page has two views.

- **As a page** shows the page as it would be, with the changes marked in its text. Every changed
  part has a label, such as `Reworded` or `Added`, so nothing depends on color. The view states
  how many changed metadata lines it leaves out. Every link and image names its address, and
  nothing in the view can be followed or loaded.
- **Exact diff** shows the lines of the persisted diff for that page. **Exact diff of all files**
  shows the diff of the whole proposal in one piece.

The diff is the authority, and the page is made from it. If the diff does not fit the current text
of a page, for example because the page was edited meanwhile, the view says so and shows only the
exact diff. `index.md` and `log.md` follow from the pages; they are listed apart and shown as a
diff.

Wide screens default to a side-by-side diff; narrow screens default to a unified one, and a
visible control can switch modes. Added and removed rows include text labels and signs as well as
color.

Apply and Discard act on the whole proposal only and require confirmation. They send the exact
review ID and reload authoritative workspace, concept, lint, and review state before navigation.
There is no partial-file or hunk-level apply and no review backlog: one workspace has zero or one
pending review.

The pending review belongs to the workspace, not to an adapter. A proposal prepared through MCP is
visible immediately when the web process opens that workspace; the browser can inspect, Apply, or
Discard it without translation. The CLI `bundlewalker review` commands remain an equivalent
recovery path.

### Understand the local browser boundary

Loopback binding is exposure reduction, not the only protection. Every protected request must
match the exact `127.0.0.1` host and selected port and carry a valid process-local session.
State-changing requests also require the exact same Origin and a session-bound CSRF value. The
single-use bootstrap, session, and CSRF values exist only in memory and are cleared at shutdown.

The browser loads packaged same-origin scripts and styles only. HTML and API responses are not
cached; content-hashed assets may be cached immutably. Workspace Markdown is treated as untrusted:
raw HTML is not executed, executable links are rejected, and external links receive safe
navigation attributes.

The browser session belongs to one local user. Anyone with the launch link can claim that
session before you do, see saved paths, read local bundles and create or open workspaces.
Each cockpit opened
from the manager has its own path, session cookie and CSRF token. Opening another workspace
does not transfer unsaved forms or change the destination of a review decision. Ctrl-C ends
all sessions served by that process. Remote access, accounts, teams, background jobs,
backup, restore, repair and upgrades remain outside the scope of the local UI.

## Workspace and process reference

### Workspace layout and configuration

```text
my-knowledge/
├── bundlewalker.toml
├── conventions.md
├── raw/
│   └── <digest-prefix>-<source-slug>.(md|txt)
├── wiki/
│   ├── index.md
│   ├── log.md
│   ├── sources/
│   │   └── index.md
│   ├── topics/
│   │   └── index.md
│   ├── entities/
│   │   └── index.md
│   └── syntheses/
│       └── index.md
└── .bundlewalker/                  # appears when a reviewed write is staged
    ├── transaction.lock            # may remain while idle
    ├── scratch/                    # disposable staging; emptied by the next command
    ├── transactions/
    │   └── <id>/                   # exists only while staged or recovering
    └── quarantine/                 # only after `workspace repair`; never deleted for you
```

| Path or setting | Meaning |
| --- | --- |
| `bundlewalker.toml` | Versioned local configuration. It contains `wiki_dir`, `raw_dir`, `conventions_file`, and `max_source_characters`; it contains no model or credentials. |
| `conventions.md` | Editable local instructions supplied to model-backed operations. |
| `raw/` | Exact accepted source bytes. |
| `wiki/` | Portable OKF bundle and canonical compiled knowledge layer. |
| `wiki/index.md` and category `index.md` files | Deterministically generated navigation. `wiki/index.md` may start with a [bundle metadata block](#okf-version-bundle-metadata-and-page-provenance) that BundleWalker keeps unchanged. |
| `wiki/log.md` | Newest-first record of accepted knowledge operations. What you write below a date yourself stays there. |
| `.bundlewalker/` | Coordination and temporary authenticated transaction state; exclude it from the portable bundle. |

`wiki_dir`, `raw_dir`, and `conventions_file` are paths relative to the workspace, and you can
change them. Neither of the directories can be the other one or lie in it, the conventions file
cannot be in the wiki directory, and nothing can be in `.bundlewalker/`. Names that differ only in
case count as the same. BundleWalker refuses a configuration that breaks one of these rules.

### Files of other programs in `wiki/`

A file manager, an editor, a note-taking app, or a synchronizer may keep files of its own next to
the documents it works on: `.DS_Store`, `.obsidian/`, a lock or swap file for as long as a
document is open. BundleWalker takes every entry below `wiki/` whose name starts with a dot to
belong to another program, at any depth, and with it the files that operating systems add under
other names: `Thumbs.db`, `ehthumbs.db`, and `desktop.ini`.

Such an entry is not part of the wiki, whatever it holds. It is never read as a concept, listed,
searched, or linted, a directory of this kind gets no `index.md` and no line in the index above
it, and a link that leads into it is not checked. A document that you want in the wiki therefore
needs a name, and directories above it, that do not start with a dot.

It is not part of a review either. A review is prepared without these entries and does not show
them, and they may appear, change, and disappear while it waits: only a change to the wiki itself
makes a review stale. Applying a review replaces the directory `wiki/` with a new one, so
BundleWalker first copies every such entry into the new wiki, as it is at that moment and without
following links. Three limits follow from the copy:

- A socket, a named pipe, or a device is not copied. The program that owns it makes a new one.
- If an entry cannot be read, the review is not applied and stays pending. The error names the
  entry.
- A program that holds a file of its own open across an apply keeps writing to the old file,
  which is then gone. Keep databases and other files that stay open out of `wiki/`.

A portable backup still contains every file below `wiki/`, these entries included.

### Citations in a document

A new cited concept in an OKF 0.3 bundle uses Markdown footnotes. For example, the
claim `Revenue rose.[^policy]` refers to the definition `[^policy]: Revenue policy` and
to the `sources` entry whose `id` is `policy`. Source order and the text of the definition
do not establish identity. Keep IDs unique. In the reader, follow a claim to the note
and use Sources for the linked concept and any validated raw lines.

Answers, draft inputs and older pages use a number in square brackets. Below the heading `# Citations`, which
stands alone on its line, one line for each number names the cited concept, and for a Source it
may name the raw lines that support the claim:

```markdown
Agents call tools through a typed interface [1].

# Citations

[1] [Tool calling](/sources/3f02617d30af-tool-calling.md) — raw lines 12–18
```

BundleWalker writes the heading and the lines below it itself, from citations that a model
returns apart from its text. Proposals, answers, and `lint` hold a document to the same form:
every marker has its line, every line its marker, and the numbers run from 1 without a gap.

Markers and the heading are read from the Markdown of the document, so code is left alone. A
bracketed number in a code span or a code block, such as `rows[0]`, is not a marker, and a line
`# Citations` that a code block shows does not start the citations. To write a bracketed number
in the text that is not a marker, escape the brackets: `\[1\]`.

Two kinds of documents from earlier versions stay valid. A citation whose number stands in
brackets only in code still counts as marked. And where a code block was never closed, so that
the citations below it became part of the block, they are still read as the citations.

### Review outcomes

| Action | Process result | Knowledge result |
| --- | --- | --- |
| Answer `y` | Exit `0` after a successful commit | Apply the complete staged change |
| Answer `n` | Exit `0`; print `No changes applied.` | Discard staging; live knowledge stays unchanged |
| Press Ctrl-C | Exit `0`; print `No changes applied.` | Discard staging; live knowledge stays unchanged |
| End input at the prompt | Exit `0`; print `No changes applied.` | Discard staging; live knowledge stays unchanged |

`init` writes deterministic scaffolding without review. Plain `ask` and both lint modes do not
propose or persist new knowledge changes and open no review prompt. Before their normal work, each
may complete or roll back an already-reviewed interrupted transaction.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success; duplicate-ingest or already-current refresh no-op; declined or interrupted review; or lint with only warnings and semantic advisories |
| `1` | Model/provider failure, invalid model output, source or OKF validation error, deterministic lint error, archive/backup/restore failure, migration-execution or verification failure, transaction failure, a workspace that stays busy, or unrecoverable workspace state |
| `2` | Command usage or configuration error, including a missing model, a model that cannot be set up (unknown name, missing provider variable or package), incompatible workspace/target, invalid restore target, or unavailable migration path |

Tracebacks are hidden by default. An error reports a concise primary cause on its first line. On
the command line a second line, `Detail:`, may name the file, concept, or transaction state
behind it:

```text
Error: transaction operation failed
Detail: repair refused: the live wiki directory is missing and 0 displaced wiki trees were found
where exactly one is required; restore the wiki directory before repairing
```

MCP tool errors and the web cockpit never carry the detail line, because it names local files.
Neither line prints source content, provider responses, or provider credentials.

### Diagnostic log

To see where a failure came from, put the global `--debug` option before the command, or set
`BUNDLEWALKER_DEBUG=1`:

```bash
uv run bundlewalker --debug lint
```

BundleWalker then writes its diagnostic log to standard error: the underlying failure with its
traceback, followed by the usual `Error:` lines. `BUNDLEWALKER_DEBUG=1` does the same for
`bundlewalker-mcp` and `bundlewalker-web`; the values `1`, `true`, `yes`, and `on` turn it on.

The log is meant for the person at this machine. It names local files, and a traceback can quote
the part of a wiki document that could not be parsed, so read it before you share it. It never
contains provider responses, and it does not turn on the logs of HTTP or provider libraries,
which would print request bodies.

## Limits and compatibility

BundleWalker is a public beta for technical solo users. The current public beta is `0.11.0`. It runs
on macOS and Linux. Windows is not supported. The local web cockpit is included in the standard
installation.

The [workspace compatibility and portable-backup policy](workspace-compatibility.md) is
authoritative for readable and writable formats, explicit upgrades, archive scope, restoration,
rollback, and portability. Check compatibility before moving a workspace between BundleWalker
versions or machines.

The reviewed [performance and capacity evidence](performance-and-capacity.md) establishes a local
workspace envelope of 5,000 knowledge documents, approximately 50 MiB of wiki content, and a
100,000-character ingestion source on four named macOS/Linux reference environments. Model-provider
latency is not controlled by BundleWalker and is excluded; the envelope is not a promise for every
machine, filesystem, workspace, or provider.

### V3 producer limits and permissive reading

BundleWalker's v3 producer is deliberately stricter than its OKF reader. It generates only
Source, Topic, Entity, and Synthesis concepts; supports create and digest-protected replace
operations, not deletion; and confines generated concept paths to their matching `wiki/`
categories.

| Produced value | Limit |
| --- | --- |
| Drafts in one change set | 128 |
| Complete proposal text | 1,000,000 characters |
| Concept path | 240 characters |
| Title / description | 300 / 1,000 characters |
| Tags | 32 tags, 80 characters each |
| Draft or answer body | 128,000 characters |
| Citations | 100 per draft or answer |
| Change summary | 2,000 characters |

Existing OKF content is read permissively: a non-empty unknown concept type and unknown metadata
fields are accepted, and representable metadata extensions survive round-tripping. The only
exceptions are the provenance keys that BundleWalker owns and rewrites, described in the next
section. This allows
compatible external OKF extensions without letting v3 model proposals invent new producer types.
Broken internal links are warnings rather than parser failures. Refresh remains narrower: its
target must have exact type `Synthesis`, and metadata that must be re-produced has to fit the
producer bounds above.

### OKF version, bundle metadata, and page provenance

`wiki/` follows the [Open Knowledge Format (OKF)](https://github.com/open-knowledge-format/open-knowledge-format)
and BundleWalker produces OKF v0.3. Releases through `0.5.0` wrote only the OKF v0.1 fields
described at the end of this section.

**Bundle metadata.** A newly initialized workspace declares its OKF version in a frontmatter block
at the top of `wiki/index.md`:

```markdown
---
okf_version: "0.3"
---

# Knowledge Index
```

You may edit that block by hand to describe the bundle, for example with `title`, a one-sentence
`description` that tells an agent when to use the bundle, a `license`, or your own `x-` keys.
BundleWalker regenerates managed listings and keeps the root block byte for byte. It preserves
custom listings. When a bundle has no root index, the agent receives a temporary listing in
memory and reviewed changes leave that index absent. Category indexes never have frontmatter.
Model-backed operations receive the root index as context, so they read this block too.

Workspaces created by 0.5.0 or earlier usually have no block. BundleWalker leaves them that
way. Add a block yourself when you want the bundle to declare its version.

**Page provenance.** Every page that BundleWalker writes records how it was made:

```yaml
timestamp: 2026-12-14 12:00:00+00:00
generated:
  by: bundlewalker/<version>
  at: '2026-12-14T12:00:00Z'
sources:
- id: bw-29d727e779d2ea4d
  resource: /sources/7fb0df98f02f-source-notes.md
  title: Source notes
  x-bundlewalker-raw-lines:
    start: 1
    end: 2
```

- `generated.by` names the BundleWalker version that rendered the page, and `generated.at` is the
  operation timestamp, the same instant as `timestamp`. The model is not recorded.
- `sources` has one entry per distinct resource and span in native output. `id` matches the footnote label. New IDs start with `bw-`. The `resource` is the cited page as a path from the bundle root, and
  `x-bundlewalker-raw-lines` repeats an evidence line span. A Source page that cites its own
  evidence names the raw bytes instead: `urn:bundlewalker:source:sha256:<digest>`.
- A page without citations has no `sources` key.

On a substantive revision the producer updates generation and source facts. It matches retained
entries by resource and raw line range, preserving extension values and prior verification
events. A removed source can make a shared usage window obsolete. If an edit would discard an
unknown extension or an anchored mapping cannot be patched safely, preparation fails before a
review is published. Resolve the ambiguity in the source file first. Applying a change never
creates a verification event.

**Existing files.** Earlier pages with numbered lists stay readable. The writer keeps numbered
lists in unversioned, 0.1 and 0.2 bundles. In 0.3 bundles it writes native footnotes for newly
cited or materially revised pages. Equivalent refreshes leave the original bytes intact.
The legacy `timestamp` field remains available. A native page keeps footnotes even in an
unversioned bundle. Ambiguous mixed representations require a manual edit.

BundleWalker `0.5.0` and earlier do not know these additions. The
[workspace compatibility policy](workspace-compatibility.md#okf-version-of-the-bundle) describes
what happens when such a release works on a workspace written by a newer one.

### Git and privacy boundary

Git is recommended for reviewing and backing up `bundlewalker.toml`, `conventions.md`, `raw/`,
and `wiki/`, but BundleWalker performs no Git operations. Ignore temporary state:

```gitignore
.bundlewalker/
```

`raw/` intentionally preserves exact source bytes. Before publishing or pushing a workspace,
review it for personal, confidential, licensed, secret, or regulated material. A clean knowledge
diff does not make the underlying source safe to disclose.

## Troubleshooting and safety

### Workspace discovery fails

Change into the workspace root or a descendant and confirm that an ancestor contains a regular
`bundlewalker.toml`. `init` is the only command that skips discovery. See
[Create a workspace](#create-a-workspace).

### A model is required

Pass `--model '<pydantic-ai-model-string>'` or set `BUNDLEWALKER_MODEL`; the explicit option wins.
Check provider credentials without printing them. See
[Model and provider setup](#model-and-provider-setup).

### The model cannot be used

BundleWalker sets the model up before it sends anything. A model that cannot be set up is a
configuration error: the command exits with code `2`, changes nothing, and says what is missing.

| Message | What to do |
| --- | --- |
| `the agent model needs the NAME environment variable` | Export the named provider variable in the shell, MCP host, or terminal that starts BundleWalker. |
| `the agent model name is not known; check --model or BUNDLEWALKER_MODEL` | Use a `provider:model` string that your installed PydanticAI version supports. |
| `the provider package for the agent model is not installed` | Install that provider's Python package into the environment that runs BundleWalker. The `Detail:` line names it; see [Model and provider setup](#model-and-provider-setup). |
| `the agent model cannot be used; check the model name and the provider credentials` | Check both. `bundlewalker doctor` reports the local model configuration. |

### A model call fails

A model-backed operation that fails exits with code `1` and changes nothing. The message names the
kind of failure; it never repeats a provider response, which could quote your sources.

| Message | What to do |
| --- | --- |
| `the model provider rejected the credentials or denied access to the model` | Check the key and that the account may use this model. |
| `the model provider does not know the agent model; check the model name` | Correct the model ID after the provider prefix. |
| `the model provider is limiting requests; try again later` | Wait, then run the command again. |
| `the model provider rejected the request` | The provider refused the request itself, for example because the input is too large for this model. Some OpenAI models refuse BundleWalker's tools under the prefix `openai-chat:`; use `openai:` for them. |
| `the model provider reported a server error; try again later` | Run the command again later. If you set a custom provider address, check it: an answer that is not JSON, for example from a proxy, is reported like this too. |
| `the model provider could not be reached; check the network connection` | Check connectivity, proxy settings, and any custom provider address. |
| `the model did not return a usable result; try again or use another model` | The answer was empty, or it did not pass BundleWalker's validation within its retries. Run the command again or choose a more capable model. |
| `A page changed during the model run. Review it before trying again.` | In the unreleased checkout, check for edits to pages read by the model and run the operation again. |
| `model-backed operation failed` | The failure could not be classified. |

MCP tool errors and the web cockpit report the same messages.

### The web command is unavailable

The web runtime is part of the standard package. Do not add a separate feature suffix to the
package name. From a current source checkout, run `uv sync --locked`; for a published build that
contains the cockpit, run `pip install bundlewalker`, then confirm `bundlewalker-web --help`.
Also confirm that the environment's scripts directory is on `PATH`.

### The browser did not open

Keep `bundlewalker-web` running and copy the complete `Open this URL in your browser: ...` value
from the terminal into a browser on the same machine. Do not share or record the URL. If the
single-use URL has already been consumed or rejected, stop the process with Ctrl-C and start it
again to create a fresh session.

### A web model operation fails

The form preserves its question, instruction, source text, and model choice after a bounded
configuration or provider error. Set `BUNDLEWALKER_MODEL` and the provider credential in the
terminal that starts `bundlewalker-web`, or enter a supported explicit model where offered, then
retry. The browser never stores provider credentials.

### A web review changed or became stale

Another CLI, MCP, browser process, or editor may have changed authoritative state. The cockpit
does not retry a write silently; it reloads the current review or blocks resolution if
reconciliation fails. Inspect the new state. A stale review cannot be applied, so Discard it by
its exact ID and prepare a fresh proposal from current content. A review also becomes stale when
its staged files or stored records were damaged; it is then shown without a diff.

### OpenAI returns 401 or 403

Confirm that `OPENAI_API_KEY` is set in the BundleWalker process and that the account can use the
selected current model. Do not print the key. Recheck the current catalog linked in the
[OpenAI example](#openai-example).

### Initialization refuses the target

Choose a path that does not exist or an existing empty directory. Do not remove an existing
workspace merely to bypass the check. See [Create a workspace](#create-a-workspace).

### A source is rejected

Check that it is one regular UTF-8 `.md` or `.txt` file and fits `max_source_characters`.
The browser can [extract text from PDFs and web pages](#preview-a-pdf-or-web-page).
Image, audio, video, OCR, unattended batch and watched-directory ingestion remain unsupported. See
[Ingest and review a source](#ingest-and-review-a-source).

### A proposal is rejected

No proposal content is persisted after validation failure. Use the concise error to check the
source, conventions, model, paths, citations, links, and producer bounds, then start a fresh
command. See [Ingest and review a source](#ingest-and-review-a-source) and
[Review outcomes](#review-outcomes).

### A wiki file is not a valid OKF document

A Markdown file under `wiki/` without valid front matter, for example one that was edited by hand
or copied in, is not a concept. Run `bundlewalker lint`; finding `OKF001` names the file and the
problem. Fix the front matter, or move the file out of `wiki/`.

Until then, reading still works: resource listings, search, and the web cockpit's Library leave
the file out, and the workspace status counts it. `ask`, `ingest`, saved answers, and refreshes
stop before they call a model with `a wiki file is not a valid OKF document; run lint to find
it`, because they cite or rewrite the wiki as a whole. On the command line the `Detail:` line
names the file.

### Semantic lint displays `ERROR` but exits `0`

Semantic severities are advisory; only deterministic errors control the lint process status. Run
plain `lint` to isolate deterministic health. See
[Maintain and recover the bundle](#maintain-and-recover-the-bundle).

### A Synthesis refresh is rejected

Use a canonical ID such as `syntheses/decision-framework`, without `.md`, and confirm the live
target has exact metadata type `Synthesis`. Do not combine `--refresh` with `--save`. If the page
changed during the operation, start again from current content. See
[Refresh a Synthesis](#refresh-a-synthesis).

### An earlier command was interrupted

Run `ingest`, `ask`, or `lint` again to invoke authenticated recovery. Preserve
`.bundlewalker/` and do not edit transaction manifests or staged trees by hand. See
[Maintain and recover the bundle](#maintain-and-recover-the-bundle).

### An apply failed

Run `bundlewalker review show`. It completes or undoes whatever the apply left unfinished, and then
shows the review if it is still pending. On the command line, the `Detail:` line of the error says
what had happened by then:

| `Detail:` begins with | What it means |
| --- | --- |
| `the change is applied, but a step of the apply failed` | The new wiki is in place. Do not prepare the change again. |
| `the apply failed and was undone; prepare the change again` | The wiki is as it was before, and the review is gone. |
| `the raw source could not be stored, and the review is still pending` | The wiki is as it was before. Apply the same review again. |
| `live wiki changed during swap` | Somebody edited the wiki at that moment. It is as they left it, and the review is gone. Prepare the change again. |

A new review lists symbolic links that Apply will replace with regular files.
The target fingerprints follow in the same order. Older reviews can check
only the link information they recorded. A broken link can make a review
stale. You can still inspect the diff and discard it.

If both copies were edited during a swap, you may see
`the displaced wiki changed during rollback`. Recovery stops and keeps both
copies. Stop other writers and preserve the entire workspace, including
`.bundlewalker/`, before comparing the live wiki with the displaced copy in
the transaction directory. Keep both until you have reconciled the edits.

Where the line names a reason, such as `No space left on device`, remove that cause first. After any
other detail, `review show` tells whether the review is still pending, and `wiki/log.md` has an
entry for every change that was applied.

### The workspace is busy

`workspace is busy; try again` means that another BundleWalker process was still reading or
writing the workspace after 30 seconds: a command in another terminal, an MCP server, or the web
cockpit. No change is left half-done, so run the command again. If it was preparing a review that
had already been stored, the second run names that pending review instead. MCP tool errors and
the web API (HTTP 503) mark this error as retryable.

If it keeps happening, a BundleWalker process is hanging or busy with a very large operation such
as a backup. `bundlewalker doctor PATH` reports `The workspace is busy with another operation.`
for as long as one holds the lock. The lock is released when that process ends; never delete
`.bundlewalker/transaction.lock` to get past it.

### Every command reports a transaction failure

Recovery found transaction state it cannot authenticate and refuses to guess. Run
`bundlewalker doctor PATH` to see the transaction check, then `bundlewalker workspace repair PATH`.
Repair moves the refused state to `.bundlewalker/quarantine/` without deleting anything and prints
where it is kept. See
[Repair transaction state that recovery refuses](#repair-transaction-state-that-recovery-refuses).

### Git or publication may expose private material

BundleWalker never commits or pushes for you. Review durable files—especially exact bytes under
`raw/`—before sharing them, and ignore `.bundlewalker/`. See
[Git and privacy boundary](#git-and-privacy-boundary).

## Related documentation

- The [README](../README.md) is the concise product landing page and shortest useful workflow.
- The [Tutorial](tutorial.md) is the reproducible learning journey through ingestion, a saved and
  refreshed Synthesis, final health checks, backup, and restore.
- The [Hermes MCP Setup Guide](hermes-mcp-setup.md) contains Hermes-specific registration, tool
  filtering, environment forwarding, verification, troubleshooting, and removal.
- The [VS Code/Copilot MCP Setup Guide](vscode-copilot-mcp-setup.md) contains workspace-scoped
  configuration, secret inputs, tool selection, approvals, resources, diagnostics, and removal;
  the [MCP Host Compatibility Record](mcp-compatibility.md) publishes the exact observed evidence.
- The [local web review cockpit](#use-the-local-web-review-cockpit) covers launch, capabilities,
  MCP handoff, browser security, shutdown, and troubleshooting.
- The [Workspace Compatibility Policy](workspace-compatibility.md) defines lifecycle and
  portability behavior.
- [Performance and Capacity](performance-and-capacity.md) publishes reviewed measurements,
  supported boundaries, exclusions, and reproduction steps.
- The [Support Policy](../SUPPORT.md) explains supported platforms, issue evidence, and the
  best-effort maintenance boundary; the [Security Policy](../SECURITY.md) gives the private
  vulnerability route.
- [Contributing](../CONTRIBUTING.md) covers architecture, development, verification, and
  documentation ownership; maintainers should also use the [Release Procedure](maintainers/releases.md).
