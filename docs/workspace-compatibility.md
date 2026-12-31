# Workspace Compatibility and Portable Backups

This document is the authoritative policy for BundleWalker workspace compatibility, portable
backup and restore, explicit upgrade, and rollback. The [user guide](user-guide.md) turns this
policy into task-oriented procedures; command `--help` remains authoritative for CLI spelling.

Use this guide when you need to inspect, move, restore, upgrade, or roll back a workspace without
assuming that BundleWalker will migrate or overwrite it automatically.

| Need | Action |
| --- | --- |
| Inspect without changing anything | Run `bundlewalker workspace status`. |
| Move or archive a workspace | Create and verify a backup; protect it as sensitive data. |
| Recover elsewhere | Restore into a new or empty target. |
| Adopt a newer format | Create a pre-upgrade backup, then request an explicit upgrade. |
| Return to an earlier state | Restore a known backup into a separate target. |

## Supported artifacts

Durable workspace data and temporary transaction data are versioned independently.

| Artifact | Current producer | Supported behavior |
| --- | --- | --- |
| `bundlewalker.toml` | Workspace format `1` | Format `1` is readable, writable, backup-capable, and restorable. It is the only supported workspace format. |
| Transaction manifest | Schema `2` | Authenticated schema-1 transaction states can be recovered where their phase permits, but a schema-1 proposal cannot continue as a durable pending review. |
| Durable review record | Schema `2` in the unreleased checkout | Schema `1` remains readable with its authenticated identity digest. Older records keep their original kind and exact staged bytes. |
| OKF Markdown | OKF v0.3, bounded producer | Reads are permissive but bounded: representable unknown metadata and non-empty unknown concept types are preserved. Pages and bundles written as OKF v0.1 by earlier releases stay valid. |

Every released `v1`, `v2`, and `v3` durable workspace used workspace format `1`. Portable backups
exclude transaction manifests and durable review records because `.bundlewalker/` is temporary,
private coordination state.

### Unreleased review and evidence extensions

Before switching to an older binary, use the preparing version to complete recovery
and apply or discard any pending review. Older binaries cannot interpret the new
review schema and may treat a pending review as damaged. Keep the current binary
available until the workspace has no pending or interrupted operation. The transaction
manifest remains at schema 2. A review record has its own independent version.

The new record authenticates seven distinct operation kinds and stores the concept
IDs that must still satisfy Current at acceptance. Older reviews keep their recorded
classification and have no inferred policy. A new verification event can include
`x-bundlewalker-evidence-v1-sha256` alongside the page digest. Older readers ignore
the new field and can overstate trust after a supporting page changes. Opening a
workspace never backfills verification history. See the [extension design](superpowers/specs/2026-12-30-m2-evidence-and-review-records.md).

### Optional MCP policy in BundleWalker 0.9.0

Format 1 remains current. No files are rewritten on upgrade. New verification
events carry a content digest in an OKF extension. Older readers ignore the
digest and can still display an outdated timestamp-only check. Servers through
0.8.0 reject the optional `[agent_policy]` table as an unknown key. Use
[reader launch flags](user-guide.md#trusted-agent-access) to avoid
changing a shared workspace configuration. Backups preserve the configuration.

## Compatibility status

`bundlewalker workspace status [PATH]` is a read-only inspection. It reports one of:

| Status | Meaning |
| --- | --- |
| `current` | The declared workspace format equals the current format. The complete current configuration is valid, and the workspace is readable and writable. |
| `upgradeable` | The format is older and a complete registered forward migration path reaches the current format. Production currently registers no migrations. |
| `too_new` | The declared format is newer than this BundleWalker version. Status can inspect it, but normal reads, writes, backups, and upgrades refuse it. |
| `unsupported` | The format is below the supported minimum or has no complete registered migration path. |

Malformed TOML, a missing or non-integer version, and unsafe current-format configuration are
configuration errors, not compatibility statuses. Inspection does not create `.bundlewalker/`,
run recovery, or mutate the workspace.

## No implicit migration

Discovery, status, backup, restore, lint, query, and mutation commands never migrate a workspace.
Only an explicit `bundlewalker workspace upgrade` invocation may run a registered migration.
Production currently registers none, so workspace format `1` is current and upgrade is an exact
no-op that creates no backup. A future format and its recoverable migration require a separate
reviewed design.

## OKF version of the bundle

The OKF version that BundleWalker produces is independent of the workspace format. Moving from
OKF v0.1 to OKF v0.3 kept workspace format `1`, registered no migration, and rewrites no existing
file:

- A workspace created by `0.5.0` or earlier stays valid as it is. Its pages gain the `generated`
  and `sources` frontmatter one at a time, each at its next accepted write.
- Only a newly initialized workspace declares `okf_version` in `wiki/index.md`. BundleWalker never
  adds that block to an existing workspace; add it by hand if you want it.
- The legacy `timestamp` field remains available. Unversioned and 0.1 or 0.2 bundles keep
  numbered citations by default. In a declared 0.3 bundle an accepted change can introduce
  native footnotes. Existing numbered pages, review manifests and stored proposals are read
  without an automatic conversion. Applying a pending proposal installs its exact staged bytes.
- The YAML reader uses 1.2 core scalar rules. Quote ambiguous producer strings for older tools.
  Duplicate keys, cycles and dangerous tags are rejected. Anchors may prevent safe editing.
  A case-insensitive filesystem cannot represent two paths that differ only by case. Managed
  writes reject colliding paths on every platform. Keep a separate copy on suitable storage
  when exchanging such a bundle.

### Rehearse a downgrade before the first write

Resolve the pending review with its current binary. Stop writers and use `bundlewalker workspace backup`
to create a verified pre-change archive. Keep the older executable and this archive together.
Restore into a separate empty location with `bundlewalker workspace restore`. Compare the portable tree,
including raw file hashes and empty directories, then run the old reader there. Never transfer
a pending review to an older executable. Earlier releases can misinterpret native footnotes,
YAML scalars and optional navigation. Return to the verified pre-change copy for rollback.

Going back to `0.5.0` or earlier with a workspace that a newer release has written is possible
but has these effects:

- Apply or discard a pending review before you go back. While `wiki/index.md` has a frontmatter
  block, release `0.5.0` fails to apply a review that the newer release prepared, and then refuses
  every other command on that workspace. Nothing is lost: the next command of the newer release
  finishes the change.
- Deterministic lint in the older release reports `INDEX001` while `wiki/index.md` has a
  frontmatter block, and the next accepted write of that release removes the block.
- The older release treats `generated` and `sources` as unknown metadata and carries them forward
  unchanged when it replaces a page, so they can describe content the page no longer has.

Avoid using one workspace from both sides of this change; restore a backup taken before the newer
release wrote to it if you need the earlier state.

The [user guide](user-guide.md#okf-version-bundle-metadata-and-page-provenance) describes the
fields.

## Production-installed rehearsal boundary

The production-installed lifecycle rehearsal is manually dispatched for an exact published release,
`X.Y.Z`, or release candidate, `X.Y.ZrcN`, on Ubuntu 24.04 and macOS 15 with Python 3.13 and
Python 3.14. Windows is not supported and is not part of this certification matrix. For current
format `1`, the rehearsal proves that upgrade is a byte-preserving no-op: it leaves the portable
workspace tree unchanged and creates no upgrade backup. It is not a real migration rehearsal. The
first production format transition must separately prove backup-before-mutation, migration, failure
recovery, and rollback from an installed artifact.

## Backup scope and privacy

A portable backup contains exactly:

- `bundlewalker.toml`;
- the configured conventions file;
- the configured raw directory and every descendant; and
- the configured wiki directory and every descendant.

Empty configured directories are preserved. `.bundlewalker/`, `.git/`, unrelated workspace-root
files, editor files, and existing or prior backup archives are excluded. Backup never follows
links, first performs authenticated recovery, and refuses to proceed while a pending review or
stale review remains. The archive therefore captures accepted, quiescent durable state, not a
private proposal.

The ZIP archive is **unencrypted** and may contain exact raw source bytes, including private,
licensed, regulated, or secret material. Keep it at an encrypted destination or protect it with
an external encryption tool. BundleWalker keeps backups local and does not upload them
automatically; provider credentials are process environment values and are not workspace files.

Each file record in the archive manifest includes its uncompressed byte size and SHA-256. The CLI
also prints the SHA-256 of the completed ZIP. ZIP CRC and compressed size are not treated as file
identity.

## Back up a workspace

Before taking a backup:

1. Inspect any pending review with `bundlewalker review show`, then apply or discard it explicitly.
2. Stop editors, synchronizers, and other external writers. BundleWalker coordinates its own
   processes; observable changes by other writers make the backup fail closed.
3. Choose an absent output path outside the workspace. Existing output is never overwritten.
4. Run the backup and record the printed archive SHA-256 with the artifact.

From the BundleWalker checkout:

```bash
mkdir -p ./backups
uv run bundlewalker workspace status ./knowledge
uv run bundlewalker workspace backup ./backups/knowledge.zip --workspace ./knowledge
```

Backup requires current workspace format `1`. It holds the workspace lock for the snapshot,
streams the managed files, verifies the completed archive through the production verifier, and
only then publishes the requested output.

## Restore and verify a backup

Restore does not require a current workspace. It verifies the complete archive before publishing
data and accepts only a new or empty target directory. It never replaces a file, symlink,
non-empty directory, or existing workspace.

```bash
uv run bundlewalker workspace restore ./backups/knowledge.zip ./knowledge-restored
uv run bundlewalker workspace status ./knowledge-restored
(
  cd ./knowledge-restored
  uv run --project .. bundlewalker lint
)
```

Use the BundleWalker checkout path in place of `..` when the restored target is elsewhere. Compare
the restore command's printed SHA-256 with the digest recorded at backup time. Deterministic lint
is a separate health signal: archive verification preserves exact managed bytes even if manually
edited OKF content has lint findings.

## What backup and restore protect against

Backup and restore are made for an archive that nobody vouches for, for other programs that work
on the same files, and for an end at any moment:

| What can happen | What BundleWalker does |
| --- | --- |
| The archive is damaged, or somebody made it to do harm. | Restore trusts nothing in it. Before it writes anything, it checks the structure of the ZIP, the name, type, and size of every member, and the SHA-256 of every file against the manifest. It then writes regular files and directories only, into a new private directory beside the target. Each file is checked again while it is written, and the whole tree is read back before it becomes the target. |
| Another program changes the workspace during a backup. | A file has to be the same before and after it is read, and every entry the same at the end as at the start. Otherwise the backup fails, and there is no archive. |
| Another program creates the output or fills the target in the meantime. | What it wrote stays, and the command fails. Nothing but an empty directory is ever replaced. |
| The archive is replaced or changed during a restore. | Restore keeps to the file that it opened. It restores exactly the content that it verified and prints the SHA-256 of that, or it fails. |
| The process ends, the disk is full, or the power fails. | The requested path holds the complete, verified result or what it held before, never a part of the result. |

Both commands build their result beside the requested path, in a file named
`.bundlewalker-backup-*` or a directory named `.bundlewalker-restore-*`. They remove it when they
fail. It can only stay when the process is killed or the power fails. Nothing uses it again, so
you can delete it. On a volume without hard links, such as exFAT, a backup that is killed in its
last moment can also leave an empty file at the requested path.

Not covered is a program that runs under your own account and works against BundleWalker on
purpose. It can read and change the workspace, the archive, and the restored files before and after
the command, so no check during the command would keep it out. The same holds for other users who
may write to the directory of the output or of the target. Choose directories that only you can
write to.

## Upgrade and rollback

Check the workspace before requesting an upgrade:

```bash
uv run bundlewalker workspace status ./knowledge
uv run bundlewalker workspace upgrade ./knowledge --backup-dir ./backups
```

For current format `1`, upgrade reports that the format is already current and performs no I/O in
the backup directory. A future registered migration must create and re-verify a pre-upgrade backup
outside the workspace before its first mutation, retain the workspace lock through every step,
and report the backup path and SHA-256 if later migration execution fails.

Rollback is explicit and non-destructive. Never restore over the upgraded or failed workspace:

```bash
uv run bundlewalker workspace restore ./backups/knowledge.zip ./knowledge-restored
uv run bundlewalker workspace status ./knowledge-restored
(
  cd ./knowledge-restored
  uv run --project .. bundlewalker lint
)
```

Inspect the restored compatibility status and deterministic lint result, then switch consumers to
`./knowledge-restored` only after accepting it. Retain the original workspace until the rollback
is accepted. BundleWalker never renames, deletes, or overwrites that original workspace and never
performs Git operations.

## Complete lifecycle CLI contract

```text
bundlewalker workspace status [PATH]
bundlewalker workspace backup OUTPUT [--workspace PATH]
bundlewalker workspace restore ARCHIVE TARGET
bundlewalker workspace upgrade [PATH] [--backup-dir DIRECTORY]
bundlewalker workspace repair [PATH]
```

`status`, `upgrade`, and `repair` default to normal workspace discovery. `backup` also defaults to
discovery when `--workspace` is omitted. `restore` always requires both paths and works when no
current workspace exists.

`bundlewalker workspace repair` is the explicit way out when recovery refuses transaction state
it cannot authenticate. It requires a current-format workspace, lets normal recovery finish what
it can, and moves every entry that recovery still refuses, unchanged, to
`.bundlewalker/quarantine/`. It deletes nothing, leaves a valid pending review alone, and changes
nothing in a healthy workspace. If an interrupted commit left the wiki directory inside a
transaction entry, repair moves that directory back; it refuses when the wiki is missing and no
single directory can be identified. `.bundlewalker/`, including `quarantine/`, is never part of a
portable backup: recover anything you need from quarantine before relying on a backup alone.

## Exit codes

| Code | Lifecycle meaning |
| --- | --- |
| `0` | The lifecycle operation completed successfully, including a current-format upgrade no-op and a repair that found nothing to do. |
| `2` | Input, incompatible-target, incompatible-configuration, or unavailable-migration-path error. This includes an invalid restore target. |
| `1` | Archive verification, backup I/O, restore I/O, migration execution, transaction, post-upgrade verification, or refused-repair failure. |

A pending review that blocks backup is a transaction failure and exits `1`; resolve it with the
printed review commands before retrying.

## Portability boundary

Portable restore preserves the exact canonical relative paths, explicit empty managed
directories, and exact file bytes recorded by the manifest. It does not preserve or promise
original permission modes, ownership, access-control lists (ACLs), extended attributes (xattrs),
or timestamps. Destination-platform filesystem rules and the restoring process's umask apply
after publication.
