# Give your agent a local wiki

Use the [BundleWalker skill](../.agents/skills/bundlewalker/SKILL.md) with
the [trusted MCP reader](user-guide.md#trusted-agent-access-unreleased).
The skill teaches the agent how to check and cite a claim. The local server
decides which revisions it can read.

**Development checkout required.** The published 0.8.0 server lacks
`--trusted` and `read_concept`. Use a checkout of `master` on macOS or Linux
with [uv](https://docs.astral.sh/uv/) and an existing BundleWalker workspace.
The skill lives in the repository and can be copied into other projects.

## Install the skill in the project your agent opens

In a Git checkout of BundleWalker, both discovery paths are already in place.
For another project, set `BW` to the absolute path of your BundleWalker
checkout and run these commands from the **other project's root**.

```bash
BW="/path/to/BundleWalker"
mkdir -p .agents/skills &&
  mkdir .agents/skills/bundlewalker &&
  cp "$BW/.agents/skills/bundlewalker/SKILL.md" .agents/skills/bundlewalker/
```

[Codex](https://developers.openai.com/codex/skills/),
[Antigravity](https://antigravity.google/docs/skills/?tab=ide) and
[OpenCode](https://opencode.ai/docs/skills/) discover this directory.
For [Claude Code](https://code.claude.com/docs/en/skills), link it from
the same project root.

```bash
mkdir -p .claude/skills &&
  test ! -e .claude/skills/bundlewalker &&
  ln -s ../../.agents/skills/bundlewalker .claude/skills/bundlewalker
```

If either skill directory already exists, inspect it before installing.
To update a copied skill later, compare it with the original and update
the one file under `.agents`.

## Connect the reader

Run `uv sync --locked` from the BundleWalker checkout. From your project,
choose **one** example below for your client. Replace `/path/to/BundleWalker`
and `/path/to/wiki` with absolute paths. The workspace root contains
`bundlewalker.toml`. Merge the settings into existing configuration and
keep machine-specific paths out of shared commits.

The client starts the server over local stdio. The reader makes no model
calls. Your client can send results to its model and may have separate
filesystem access. Keep the wiki outside its file access when you need
the reader to enforce the boundary.

### Codex

Add this server to the trusted project's
[.codex/config.toml](https://developers.openai.com/codex/mcp/).

```toml
[mcp_servers.bundlewalker]
command = "/path/to/BundleWalker/.venv/bin/bundlewalker-mcp"
args = ["--workspace", "/path/to/wiki", "--trusted"]
```

### Claude Code

[Register a local server](https://code.claude.com/docs/en/mcp) for this project.

```bash
claude mcp add --scope local --transport stdio bundlewalker -- \
  "/path/to/BundleWalker/.venv/bin/bundlewalker-mcp" --workspace "/path/to/wiki" --trusted
```

### Antigravity

Use the workspace's
[.agents/mcp_config.json](https://antigravity.google/docs/mcp/).

```json
{
  "mcpServers": {
    "bundlewalker": {
      "command": "/path/to/BundleWalker/.venv/bin/bundlewalker-mcp",
      "args": ["--workspace", "/path/to/wiki", "--trusted"]
    }
  }
}
```

Check the tools in a new workspace session. In Antigravity CLI 1.5.32,
`agy mcp list` did not show the workspace entry during a setup check.
If you want this server available to **all projects** instead, register
it globally with the CLI.

```bash
agy mcp add bundlewalker -- \
  "/path/to/BundleWalker/.venv/bin/bundlewalker-mcp" --workspace "/path/to/wiki" --trusted
```

### OpenCode

Use the project's [opencode.json](https://opencode.ai/docs/mcp-servers/).
An explicit project file keeps the workspace path out of global settings.

```json
{
  "mcp": {
    "bundlewalker": {
      "type": "local",
      "command": [
        "/path/to/BundleWalker/.venv/bin/bundlewalker-mcp",
        "--workspace",
        "/path/to/wiki",
        "--trusted"
      ]
    }
  }
}
```

## Check the connection

Start a new session and check that the client discovers the `bundlewalker`
skill. The server should offer only `search_concepts`, `read_concept` and
`concept_evidence`. If it offers review or write tools, check the executable
and launch flags before continuing.

Try a question about a page you verified. For the photo archive example,
ask the agent to check the backup rule.

> Use BundleWalker to check how many backups I need before formatting a
> memory card. Cite the page and original source. Tell me if the wiki
> cannot establish the answer.

Expect a supported answer with concept and source IDs, or a clear explanation
of missing evidence. If someone edits the verified rule, the previous check
no longer covers the edited text. An `insufficient_evidence` result is a
successful connection. [Review the affected page](user-guide.md#trusted-agent-access-unreleased)
before relying on it again.

These are setup examples. The [compatibility record](mcp-compatibility.md)
lists the hosts and versions tested end to end.
