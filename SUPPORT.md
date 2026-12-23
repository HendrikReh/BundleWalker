# BundleWalker Support

BundleWalker is a public beta for technical solo users.
Support is community-based and has no guaranteed response time or service-level agreement.

## Supported scope

- macOS and Linux are the only supported operating systems. Windows is not supported:
  BundleWalker does not start there, because its file locking needs a POSIX interface.
- Python 3.13 and 3.14 are supported when their required CI jobs pass.
- The supported product surface is the local CLI, workspace-bound MCP `stdio` server, and
  explicitly launched local web review cockpit.
- For a local agent, [set up the skill](docs/agent-skill.md) and choose a
  [reader mode](docs/user-guide.md#trusted-agent-access). The
  [compatibility record](docs/mcp-compatibility.md) lists tested hosts and versions.
- Each cockpit serves one workspace. The
  [workspace manager](docs/user-guide.md#manage-workspace-bookmarks) opens independent
  cockpits on the same ephemeral `127.0.0.1` port. Library, Ask, Health,
  ingestion from pasted text or local files, synthesis, refresh, exact review, Apply, and Discard
  are in scope.
- Web sessions are local and single-user. Remote binding, accounts, daemon use and
  browser-based backup, restore, repair and upgrade are unsupported. You can also
  [create workspaces](docs/user-guide.md#create-a-workspace-in-the-manager)
  in the local manager.
- Ingestion accepts one regular UTF-8 Markdown or text file at a time. You can
  [queue files in the browser](docs/user-guide.md#import-several-files-in-the-browser)
  for individual review. It can also [preview PDF and web text](docs/user-guide.md#preview-a-pdf-or-web-page)
  before preparing one ingestion.
- The [folder reader](docs/user-guide.md#explore-an-okf-bundle) reads external OKF
  bundles offline and supports separate managed copies. Review applies to edits in a workspace.
- The reviewed local-workspace envelope is 5,000 knowledge documents, approximately 50 MiB of
  wiki content, and a 100,000-character ingestion source on four named macOS/Linux reference
  environments. It excludes remote-model latency and is not a promise for every machine or
  filesystem; see the [reviewed performance and capacity evidence](docs/performance-and-capacity.md).

Hosted operation, remote MCP or web transport, multi-user synchronization, embeddings, vector
databases, OCR and automatic Git operations are outside the current beta.

Use the [User Guide](docs/user-guide.md) for supported CLI/MCP operation and troubleshooting, and
the [Workspace Compatibility Policy](docs/workspace-compatibility.md) for format, backup, restore,
upgrade, rollback, and portability guarantees.

## Ask for help or report a bug

Search [existing issues](https://github.com/HendrikReh/BundleWalker/issues) first. If the problem
is new, open an issue with the BundleWalker version, operating system, Python version, installation
method, command or MCP host, expected behavior, actual behavior, and a minimal reproduction.
In the cockpit, [**About BundleWalker**](docs/user-guide.md#see-version-commit-and-license) copies
the version, the system and the Python version for you.

Remove credentials, private source material, generated knowledge, and unnecessary absolute paths
from logs or diagnostics before posting them.

You may create an opt-in redacted JSON support report with
`bundlewalker doctor PATH --report bundlewalker-support.json`. Review the report before attaching
it to a public issue. The report omits credentials, model values, workspace content, filesystem
paths, host identity, and transaction or review identifiers, but it is still your responsibility
to confirm that the diagnostic context is appropriate to share.

If report creation fails after the target is created, BundleWalker retains the owner-only partial
target because automatic pathname cleanup could delete an unrelated replacement.
Inspect and remove the newly created report target when appropriate before retrying.

Security-sensitive reports do not belong in public issues. Follow the
[Security Policy](SECURITY.md) instead.

## Maintenance policy

Before 1.0, only the latest published version receives fixes. Compatibility commitments are
documented per release, and breaking changes must be called out in the changelog and migration
guidance.
