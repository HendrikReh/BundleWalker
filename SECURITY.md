# Security Policy

## Supported versions

Before BundleWalker 1.0, security fixes are provided for the latest published version only.
Older releases remain available as historical artifacts but do not receive security updates.

| Version | Security support |
| --- | --- |
| Latest published version | Supported |
| Older versions | Not supported |

## Report a vulnerability

Do not report vulnerabilities in a public issue.

Use [GitHub private vulnerability reporting](https://github.com/HendrikReh/BundleWalker/security/advisories/new)
to report suspected credential exposure, path traversal, review bypass, unsafe transaction or
recovery behavior, MCP workspace-boundary violations, dependency vulnerabilities, or another
security-sensitive defect.

Include the affected BundleWalker version, operating system, impact, reproduction steps, and the
smallest safe diagnostic evidence. Do not include real credentials, private source material, or a
user knowledge base. If private reporting is temporarily unavailable, open a public issue asking
the maintainer to establish private contact without disclosing vulnerability details.

Reports are handled on a best-effort basis. The maintainer will validate impact, coordinate a fix
and disclosure when possible, and credit reporters who request attribution.

Use the [Support Policy](SUPPORT.md) for public, non-security bug reports and support expectations.
See [License Scope](LICENSE-SCOPE.md) for the software, preset and font licenses and treatment of user content.

Do not attach a doctor support report to a public issue when the report concerns a suspected
security vulnerability. Use private vulnerability reporting and review every diagnostic artifact
before sharing it.

BundleWalker retains an owner-only partial support-report target after a post-creation failure.
Portable pathname APIs cannot atomically prove that cleanup still addresses the created inode, so
automatic cleanup could delete an unrelated replacement. Inspect and remove the newly created
report target when appropriate before retrying.

## Security boundaries

BundleWalker is a local application, but configured model-provider calls may send documented
workflow context to the selected provider. The local MCP server is a foreground `stdio` process
bound to one workspace at startup. BundleWalker does not provide a hosted service, remote MCP
transport, automatic telemetry, or remote crash reporting.

The [MCP reader modes](docs/user-guide.md#trusted-agent-access) expose only
search, read and evidence tools. Trusted reads check the current page and
its source chain. Reviewer IDs are self-declared and anyone with write
access can change the files. A matching digest cannot establish authorship
or factual accuracy. Restrict the host's other tools and file access separately.

In the unreleased MCP transition, an unconfigured process retains direct
review decisions and model access. Use [explicit roles](docs/user-guide.md#explicit-mcp-roles)
for a separate owner decision. Keep the owner CLI, browser session, provider
settings and launch command outside the agent's control. Optional operational
history is local to the account and cannot prove who acted.

The [workspace manager](docs/user-guide.md#manage-workspace-bookmarks) gives the authenticated
local browser access to saved paths and the ability to add and open existing workspace folders.
The manager can also initialize a workspace on disk. A user
can type a parent path or select one in a desktop folder picker. The picker returns
only the selected directory path.
The picker does not upload files or expose a directory listing.
The folder reader can read visible Markdown from a selected local directory.
Workspace copies and portable ZIP exports include visible assets. Treat them as sensitive.
Inspect the manifest before copying untrusted bundles. Code and HTML remain inert in the reader.
Web preview is a separate, explicit outbound action. It checks resolved addresses, connects
to a checked public address with HTTPS host verification, and rejects redirects. Saved HTML
and PDF extraction run locally in a separate process with a timeout. Review extracted text
before sending it to a model. Never enter private links or credentials.
Treat a launch link as access to this local account's workspaces. Keep it private and stop the
foreground process to end all its sessions. Omit the bookmark file from support reports.

Source files, model output, the files of a wiki, requests from a browser or an MCP host, and backup
archives are untrusted input. A program that runs under the same user account and works against
BundleWalker on purpose is outside of these boundaries: it can already read and change every file
that BundleWalker can. What this means for archives is written down in
[What backup and restore protect against](docs/workspace-compatibility.md#what-backup-and-restore-protect-against).

Security reports and support bundles must not contain credentials, raw source content, generated
knowledge content, or unnecessary absolute paths by default.
