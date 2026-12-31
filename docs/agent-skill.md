# Give your agent a local wiki

Keep the explicit reader flag when upgrading. The unreleased
[compatibility launch](user-guide.md#explicit-mcp-roles) without a role
can still call providers and decide reviews. The lookup skill needs neither.

Use the [BundleWalker skill](../.agents/skills/bundlewalker/SKILL.md) with
the [trusted MCP reader](user-guide.md#trusted-agent-access).
The skill teaches the agent how to check and cite a claim. The local server
decides which revisions it can read.

## Install BundleWalker 0.11.0

Use macOS or Linux with Python 3.13 or 3.14 and [uv](https://docs.astral.sh/uv/).
Install the server and locate the executable your client will launch.

```bash
uv tool install "bundlewalker==0.11.0"
bundlewalker-mcp --version
command -v bundlewalker-mcp
```

You also need a [workspace](user-guide.md#create-a-workspace-in-the-manager)
with reviewed pages. The [trusted page checklist](user-guide.md#prepare-a-trusted-page)
covers citations, deadlines and verification.

## Install the skill in the project your agent opens

The Python package installs the reader. Install the skill separately in
each project where your agent should use it. A Git checkout of BundleWalker
already has both discovery paths. For another project, review the
[versioned skill](https://github.com/HendrikReh/BundleWalker/blob/v0.11.0/.agents/skills/bundlewalker/SKILL.md)
and run these commands from that project's root.

```bash
mkdir -p .agents/skills &&
  mkdir .agents/skills/bundlewalker &&
  curl -fsSL "https://raw.githubusercontent.com/HendrikReh/BundleWalker/v0.11.0/.agents/skills/bundlewalker/SKILL.md" \
    -o .agents/skills/bundlewalker/SKILL.md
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

Choose **one** example for your client. Replace `/path/to/bundlewalker-mcp`
with the executable path printed above and `/path/to/wiki` with the
absolute path to the workspace root. That directory contains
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
command = "/path/to/bundlewalker-mcp"
args = ["--workspace", "/path/to/wiki", "--trusted"]
```

### Claude Code

[Register a local server](https://code.claude.com/docs/en/mcp) for this project.

```bash
claude mcp add --scope local --transport stdio bundlewalker -- \
  "/path/to/bundlewalker-mcp" --workspace "/path/to/wiki" --trusted
```

### Antigravity

Use the workspace's
[.agents/mcp_config.json](https://antigravity.google/docs/mcp/).

```json
{
  "mcpServers": {
    "bundlewalker": {
      "command": "/path/to/bundlewalker-mcp",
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
  "/path/to/bundlewalker-mcp" --workspace "/path/to/wiki" --trusted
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
        "/path/to/bundlewalker-mcp",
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
successful connection. [Review the affected page](user-guide.md#trusted-agent-access)
before relying on it again.

These are setup examples. The [compatibility record](mcp-compatibility.md)
lists the hosts and versions tested end to end.
