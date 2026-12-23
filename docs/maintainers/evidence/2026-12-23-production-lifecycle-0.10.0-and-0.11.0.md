# Production-installed lifecycle evidence: BundleWalker 0.10.0 and 0.11.0

Status: **Passed and inspected**

BundleWalker `0.10.0` and `0.11.0` were installed from production PyPI on 2026-12-23 and taken
through backup, restore, upgrade and rollback. All four supported environments passed for both
versions.

## Runs

| | 0.10.0 | 0.11.0 |
| --- | --- | --- |
| Workflow run | [51280136419](https://github.com/HendrikReh/BundleWalker/actions/runs/51280136419) | [51423843528](https://github.com/HendrikReh/BundleWalker/actions/runs/51423843528) |
| Started (UTC) | 2026-12-23 07:51 | 2026-12-23 19:52 |
| Workflow source on `master` | `c12d2b52f7c0b42f7cddeb3fd2147cd2c87cd4b3` | `2057a8c0f14d3477f5c532181e1f959ebf4f20af` |
| Release tag and commit | `v0.10.0`, `95134ed653e7a2398419abc058ff794741b41e0b` | `v0.11.0`, `2057a8c0f14d3477f5c532181e1f959ebf4f20af` |

The matrix is macOS 15 and Ubuntu 24.04, each with Python 3.13 and 3.14. Each job installs
`bundlewalker==<version>` with `https://pypi.org/simple` as the package index. The `0.10.0` run
took place the day after that release, once the rehearsal script supported it.

## Inspected artifacts

Each artifact contains exactly `evidence.json`, `original-doctor.json`, `restored-doctor.json` and
`rollback-doctor.json`. The first digest and size belong to the workspace backup made during the
run, the second to the inspected `evidence.json`. GitHub keeps the artifacts until 2027-03-23.

### 0.10.0

| Artifact | Observed environment | Backup archive SHA-256 | Archive bytes | `evidence.json` SHA-256 | Evidence bytes |
| --- | --- | --- | ---: | --- | ---: |
| `production-lifecycle-0.10.0-macos-15-py3.13` | Python 3.13.17; Darwin arm64 | `4162c3ea97b29382422faeef27290bcffda04713061476df12540bc2b15acdd7` | 3396 | `426bd0d1a80081ae7bad6a77110638f28af04ddaf0c1dbed22a29be6a1f2744e` | 14668 |
| `production-lifecycle-0.10.0-macos-15-py3.14` | Python 3.14.11; Darwin arm64 | `aa9883be6dd2a978a745d709a7bec5b0220e861eb95f269b8fa6c645b705a908` | 3397 | `13c9e934cb3cb8c8c8feeed16e3172b1009a5ffd70dbeacd9f5a94b4961333f9` | 14668 |
| `production-lifecycle-0.10.0-ubuntu-24.04-py3.13` | Python 3.13.14; Linux x86_64 | `c178cd0f5de50ea9f5078c08a4e19606a23480b87dd7703532ac65318ba8e0b1` | 3397 | `30fac957d4d65675565bd6036bb20b53e3f2bc71cc88746bdfcc57c15f9bdc20` | 14669 |
| `production-lifecycle-0.10.0-ubuntu-24.04-py3.14` | Python 3.14.6; Linux x86_64 | `70e9f2dbd5ddd69e74a2c05bc86f493ef1a84188998aa14f5e5484f6529346c4` | 3397 | `20264b5db41d34f34d214e54fe32c968c5c89f39e3d76e73ab7d0356729bad56` | 14663 |

### 0.11.0

| Artifact | Observed environment | Backup archive SHA-256 | Archive bytes | `evidence.json` SHA-256 | Evidence bytes |
| --- | --- | --- | ---: | --- | ---: |
| `production-lifecycle-0.11.0-macos-15-py3.13` | Python 3.13.17; Darwin arm64 | `d6333bb24368efb99a71f0c48846b430d1ad2052fd9443783b12fb23beebbfdd` | 3397 | `9f650aff6bd65503df8b549a5f8b0699156811573f1a9df23e3a4a183aafb156` | 14669 |
| `production-lifecycle-0.11.0-macos-15-py3.14` | Python 3.14.11; Darwin arm64 | `502c27e6e557c85a74e81f10a017f4fb895f3462eaa01af09624ee3131700535` | 3397 | `789d4e49fc7bf3398f8c0cb7a84f02a4767f1117c24610a253dc9f2a51b3992f` | 14670 |
| `production-lifecycle-0.11.0-ubuntu-24.04-py3.13` | Python 3.13.14; Linux x86_64 | `dc40b05012585f856c37377090b2d5709f8350ce31dc82aa50bec2d5905bfdc8` | 3397 | `68e2b902877c6d649f7c2110b5c99b3e9a57bbfcee1aed4ddbc553ca9d8e628c` | 14669 |
| `production-lifecycle-0.11.0-ubuntu-24.04-py3.14` | Python 3.14.6; Linux x86_64 | `1116d0897de1eed179e0eca84e1118c57547107087d515e60b0d7fcae910c160` | 3398 | `d17bccfe034c105c212026b905ea298a3363045d69f0ea4418f13d465e5ddfbc` | 14663 |

The original, restored and rollback workspaces have the same portable digest in all eight jobs:

```text
66df24a3f788934d21d0ab14ba9f6f3282db29784f0a167885aa472859139379
```

Backup archives differ between jobs. The portable digest covers the workspace content and is the
value to compare across platforms.

## What the inspection confirmed

For each of the eight artifacts:

- The evidence uses schema `1`, names the same requested and installed version, and reports
  `passed` without a failure category.
- All nine phases passed in order: `installed_identity`, `initialize`, `inspect_original`,
  `backup`, `restore`, `upgrade_noop`, `rollback`, `mcp` and `final_invariants`. Every recorded
  command exited with zero.
- The upgrade changed nothing and created no backup, because the workspace already had the current
  format.
- All seven final invariants are true.
- Each of the three doctor reports has 12 passes, two warnings and no failure. The warnings are
  `configuration.model` and `configuration.credential`: the test workspace has no model.
- Paths start at `$RUN_ROOT`. A pattern search found no home or temporary directory and no
  common access-key format.

## Installed MCP surface

The installed `bundlewalker-mcp` started over local `stdio` and listed exactly these 11 tools in
all eight jobs:

- `apply_review`
- `ask`
- `concept_evidence`
- `discard_review`
- `get_pending_review`
- `lint`
- `prepare_ingestion`
- `prepare_refresh`
- `prepare_synthesis`
- `search_concepts`
- `workspace_status`

## Limits

- Each job starts from a new, empty workspace. Workspaces from earlier releases are covered by the
  [local rehearsal](../releases.md#workspace-lifecycle-evidence), not by these runs.
- The runs list the MCP tools but do not call them. They do not certify an MCP host.
- No model provider was called. Windows is not supported and was not tested.
