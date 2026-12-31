# BundleWalker Release Procedure

TestPyPI and production builds are separate.
Production builds fresh artifacts from its reviewed tag: one wheel and one source distribution.
The publish, verification, and GitHub release jobs then reuse those exact production bytes without
rebuilding them.

## Release prerequisites

- [ ] Work from a clean, synchronized `master` checkout and a reviewed pull-request head whose
  required CI checks are green.
- [ ] Confirm `pyproject.toml`, installed metadata, `uv.lock`, README, changelog, and the intended
  tag all identify the same immutable version.
- [ ] Confirm required macOS/Linux CI passes on Python 3.13 and 3.14.
- [ ] Capture fresh local verification, artifact, dependency-audit, and workspace-lifecycle
  evidence before creating or pushing any production tag.
- [ ] Verify the target GitHub environment and matching OIDC trusted publisher: `testpypi` for
  TestPyPI rehearsal or human-approved, tag-only `pypi` for production.
- [ ] Use authenticated `git` and GitHub CLI sessions with the repository permissions required by
  the selected workflow; never create an API-token publishing secret.

For modernization sign-off or an expanded capacity claim, require the
[qualification gate](qualification.md) on the candidate and review its
[acceptance record](evidence/2026-12-30-0.12.0-readiness.md). Keep the current capacity
claim during the [MCP transition](#mcp-compatibility-release).

## Release overview

1. Prepare the version and release documentation on a focused branch, run the complete local gate,
   and merge only the reviewed pull-request head into protected `master`.
2. Attach fresh workspace compatibility, backup/restore, rollback, and abrupt-recovery evidence.
3. For an alpha rehearsal, dispatch `publish-testpypi.yml` from `master` with the exact declared
   version and require build, OIDC publish, and TestPyPI verification to pass.
4. For a production release candidate or final release, revalidate the `pypi` environment and
   trusted-publisher tuple before creating one annotated version tag at the reviewed merge commit.
5. Push the tag once so `publish-pypi.yml` builds fresh artifacts, pauses for human environment
   approval, publishes with OIDC, verifies production PyPI, and creates the GitHub release from the
   same bytes.
6. Apply the recovery matrix below to the original run. Never rebuild, republish, move, delete, or
   reuse an immutable tag or package version.

## Version policy

- `pyproject.toml` is the only authoritative build/runtime package-version source.
- `bundlewalker.__version__` reads installed distribution metadata.
- Historical `v1`, `v2`, and `v3` tags remain unchanged.
- New tags match package versions, for example `v0.12.0` and `v0.12.1`.
- Alpha versions are rehearsed on TestPyPI; release candidates are published to production PyPI
  only through the protected production workflow.
- A production tag is forbidden until its release-preparation pull request and complete local and
  required remote gates pass.

## Local release verification

Run from a clean checkout:

```bash
uv sync --locked
uv lock --check
uv run pytest -m 'not eval' -q
uv run ruff format --check .
uv run ruff check .
uv run pyright
AUDIT_REQ="$(mktemp)"
uv export --frozen --no-emit-project --output-file "$AUDIT_REQ" >/dev/null
uv run pip-audit --strict --requirement "$AUDIT_REQ" --require-hashes --disable-pip
uv build --clear --no-sources
uv run twine check dist/*
git diff --check
```

The commands must all exit zero. The `dist/` directory must contain exactly one
`bundlewalker-*.whl` and one `bundlewalker-*.tar.gz` for the declared version.

Both packages carry the commit they were built from in `bundlewalker/_commit.txt`, which the
**About** dialog of the cockpit shows. `-dirty` after it means that tracked files differed from the
commit. The workflows refuse packages that name another commit than that of their run.

## Workspace lifecycle evidence

Before publishing any prerelease or release that can read BundleWalker workspaces, attach or link
fresh evidence for the authoritative [workspace compatibility policy](../workspace-compatibility.md):

- [ ] Static historical `v1`, `v2`, and `v3` workspace fixtures pass their documented
  compatibility, backup, restore, and supported-read behavior without regeneration by current
  initialization code.
- [ ] A current verified backup and its separate-target restore both print `SHA-256`; the recorded
  archive digests match.
- [ ] A rollback rehearsal restores a verified pre-upgrade backup to a separate new or empty
  target. It does not overwrite, rename, or remove the original workspace.
- [ ] The restored rollback target reports `current` through `bundlewalker workspace status`, and
  offline deterministic `bundlewalker lint` completes without errors from inside that target.
- [ ] Abrupt-termination recovery evidence passes for prepared, accepted, raw-persisted, swapping,
  and new-live transaction phases, including idempotent second recovery.
- [ ] Required CI is green on Ubuntu 24.04 and macOS 15 with both Python 3.13 and 3.14.

Production currently registers no migration and format `1` upgrade is a no-op. Synthetic migration
tests prove backup-before-mutation and rollback orchestration without claiming a real format
migration.

## TestPyPI

TestPyPI publishing uses the GitHub workflow `publish-testpypi.yml`, GitHub environment
`testpypi`, and a matching TestPyPI trusted publisher. It does not use an API-token secret.
The workflow's build and publish jobs run only from `master`.

Dispatch it with the exact version already present on `master`:

```bash
gh workflow run publish-testpypi.yml --ref master -f version=0.12.0a1
```

The build, publish, and TestPyPI installation jobs must all pass. TestPyPI versions are immutable;
increment the prerelease version instead of attempting to overwrite a failed publication.

The verification job retries only the exact TestPyPI installation up to six times, waiting 5,
10, 20, 40, and 80 seconds after successive propagation failures. Build, upload, artifact,
metadata, and CLI failures remain immediate. If upload succeeded but post-upload verification
exhausted the propagation window, confirm the immutable version is present on TestPyPI and rerun
only the failed verification job; do not dispatch a new build or publication for that version.

## Production PyPI and GitHub releases

Production publishing uses `publish-pypi.yml`, GitHub environment `pypi`, and a matching PyPI
trusted publisher. The workflow starts only from a pushed `v*` tag, validates that the tag is
exactly `v${project.version}`, and accepts only `0.12.0rcN` or final `0.12.0`. It builds one wheel and
one source archive, publishes those exact files, verifies production filenames and SHA-256
digests, and attaches the same files to the GitHub release.

Before the first production upload, configure GitHub environment `pypi` with exactly one
required-reviewers rule naming only GitHub user `HendrikReh`, self-review permitted, no wait timer
or custom protection rule, custom deployment policies enabled, and protected-branch policy
disabled. The only other protection-rule type must be the branch-policy rule, and the separate
policy endpoint must contain exactly one tag rule `v0.12.0*` and no branch rule. Register the PyPI
pending trusted publisher while signed in as `hereh`:

| Field | Value |
| --- | --- |
| PyPI project | `bundlewalker` |
| GitHub owner | `HendrikReh` |
| GitHub repository | `BundleWalker` |
| Workflow | `publish-pypi.yml` |
| Environment | `pypi` |

### Production propagation and recovery

The version JSON endpoint and the package index can expose a new release at different times.
The read-only verification job gives each check up to six attempts. After a retryable failure,
it waits 5, 10, 20, 40 and 80 seconds in turn, for at most 155 seconds of sleep per check.

1. Fetch the exact version's JSON from PyPI. Each request has a 30-second timeout. Only
   HTTP 404 triggers another attempt. Other HTTP errors and transport failures stop the job.
2. Check the first HTTP 200 response against the retained build. Invalid JSON, the wrong
   version, missing or unexpected files, and SHA-256 mismatches fail immediately. Inspect a
   partial or mismatched publication before taking any recovery action.
3. After the local wheel checks, install the exact version from the production index.
   This installation has its own retry budget. Installed metadata, CLI and browser asset
   checks run once and fail immediately on error.

If either propagation window expires, download the original run's
`python-package-distributions` artifact. Confirm the production version JSON now lists
exactly the same two filenames and SHA-256 digests. Only then rerun the original verification
job with `gh run rerun "$RUN_ID" --job "$VERIFY_JOB_ID"`. Its dependent GitHub release job
uses the retained files. Never restart the build, repeat the upload or move the tag.

### Prepared 0.12.0 release

BundleWalker `0.12.0` is the proposed MCP compatibility release. It adds
[explicit roles and independent owner decisions](../user-guide.md#explicit-mcp-roles).
An unconfigured launch still offers the legacy eleven tools. Keep existing
public installation examples pinned to the published package until the
release is available. Workspace format `1` is unchanged.

Verify the environment's tag rule and reviewer settings separately. The
qualification workflow cannot authorize a production deployment.

Create annotated tag `v0.12.0` only at the exact reviewed release merge commit after:

1. the release pull request's required CI and CodeQL checks pass on its exact head;
2. the pull request is merged and local `master` equals fresh `origin/master`;
3. `pyproject.toml`, installed metadata, `uv.lock`, changelog, and active user documentation all
   identify exact `0.12.0`;
4. production PyPI and GitHub do not already contain `0.12.0` or `v0.12.0`;
5. the `pypi` environment permits only the `v0.12.0*` tag family and the trusted-publisher tuple
   remains `bundlewalker/HendrikReh/BundleWalker/publish-pypi.yml/pypi`; and
6. the merged tree passes the complete local release gate, including the production browser
   journeys and exact `bundlewalker-0.12.0` wheel/source-archive validation.

Push the annotated tag once. Inspect the retained build evidence, then approve only the exact
protected `pypi` deployment for that tag and commit. Completion requires successful build,
authoritative production-PyPI checksum/install verification, and a non-prerelease GitHub release
using the same two artifacts. The installed smoke must cover `bundlewalker`, `bundlewalker-mcp`,
`bundlewalker-web`, and the packaged browser assets.

Never move, delete, reuse, or rebuild from a pushed `v0.12.0` tag. Apply the exact-set recovery
matrix below to the original workflow run. If a package defect is discovered after the tag is
consumed, yank an unsafe publication when necessary and prepare a reviewed `0.12.1` patch release.

### Verify the project website

After **Publish to PyPI** finishes, [Deploy GitHub Pages](../../.github/workflows/pages.yml)
builds the site from `master`. It deploys when the triggering tag matches GitHub's latest
published full release and both the wheel and source archive are uploaded. This also covers
a recovered PyPI upload. Release candidates and reruns for older tags cannot replace the
current release.

Check that the [public quickstart](https://hendrikreh.github.io/BundleWalker/#quickstart)
shows the new version in the release badge, uv and pip commands, and tagged links. These
update automatically.

Merge changes to feature descriptions and pictures under `pages/` only after the release is
published. Each push to `master` that touches them publishes the site at once.

If only the site failed, fix the [website build](../../CONTRIBUTING.md#project-website) or rerun
**Deploy GitHub Pages** on `master`. Leave the package publication and tag untouched.

### Historical 0.11.0 release

The [0.11.0 release](https://github.com/HendrikReh/BundleWalker/releases/tag/v0.11.0)
added the About dialog and packaged build commit. See the
[release notes](../../CHANGELOG.md#v0110---2026-12-23).

### Historical 0.10.0 release

The [0.10.0 release](https://github.com/HendrikReh/BundleWalker/releases/tag/v0.10.0)
reworked the web cockpit around one Library and one Health page and made lint and prepared
reviews faster.
[Run 51068688508](https://github.com/HendrikReh/BundleWalker/actions/runs/51068688508)
published the release from `95134ed653e7a2398419abc058ff794741b41e0b`.

### Historical 0.9.0 release

The [0.9.0 release](https://github.com/HendrikReh/BundleWalker/releases/tag/v0.9.0)
introduced Trusted Agent Access, the offline MCP reader and content-bound verification.
[Run 50274043583](https://github.com/HendrikReh/BundleWalker/actions/runs/50274043583)
published the release from `f7b14fee539b0b4e41dc36b38d960b45ef9ab190`.

### Historical 0.8.0 release

The [0.8.0 release](https://github.com/HendrikReh/BundleWalker/releases/tag/v0.8.0)
introduced workspace creation, queued ingestion and the OKF Explorer.
[Run 50244701237](https://github.com/HendrikReh/BundleWalker/actions/runs/50244701237)
published the release from `ace2b1606b93a2ee7d84e9af3166798516a5a699`.

### Historical 0.7.0 release

The [0.7.0 release](https://github.com/HendrikReh/BundleWalker/releases/tag/v0.7.0)
introduced workspace bookmarks and the native folder picker under the `v0.7.0*`
policy. See the [changelog](../../CHANGELOG.md#v070---2026-12-17) for the license change.
Keep the existing tag and distribution files immutable.

### Historical 0.6.0 release

[Production run 49888837146](https://github.com/HendrikReh/BundleWalker/actions/runs/49888837146)
published `v0.6.0` from `0ae1874e623fb85a749082f585f31af1f78c7628` on 2026-12-16.
This release introduced OKF v0.3 and `bundlewalker workspace repair`. Its tag and
distributions remain immutable.

### Historical 0.5.0 GUI release

Production `0.5.0` brought the loopback-only `bundlewalker-web` cockpit into the standard
installation. Its annotated tag `v0.5.0` is consumed and immutable at commit
`f2cb3485315bbecfa4bb479cb24ef36cb705189b`.
[Workflow run 30747815906](https://github.com/HendrikReh/BundleWalker/actions/runs/30747815906)
built, published, and verified it on 2026-08-02. Never move, delete, or reuse its tag or its package
version.

### Historical 0.4.0 release records

`v0.4.0rc1` is consumed and immutable at commit
`d3a18370e2fdc7cfe2f79728731c82ba63aa0cf1`. Production workflow run `29847165596` failed once in
the reversible build stage because `uv build --clear` created `dist/.gitignore` and the validation
step counted every regular file. It produced no retained workflow artifact, deployment approval,
OIDC upload, PyPI version, or GitHub release. Never rerun that workflow or move, delete, or reuse
the rc1 tag.

### Historical rc2 recovery record

For `0.4.0rc2`, merge the protected recovery pull request first, binding the merge to its recorded
head commit. Immediately before tagging, fetch fresh `origin/master` and tags; require local
`master`, fresh `origin/master`, and the pull request's actual merge OID to agree. Re-read the
`pypi` environment reviewer and tag-only rule, and verify the still-pending trusted-publisher tuple
`bundlewalker/HendrikReh/BundleWalker/publish-pypi.yml/pypi`; this tuple is keyed by workflow and
environment, not package version. Confirm production `0.4.0rc2` is unavailable. Only then create
annotated tag `v0.4.0rc2` at that exact merge commit, verify it, and push it once. Inspect the
build evidence before approving only the exact `pypi` deployment for that tag and commit.

Never move, delete, or reuse a pushed tag or package version. If build or pre-upload validation
fails after tag push, fix through review and advance to `0.4.0rc3`. The read-only verification job
runs after either ordinary success or ordinary failure of the upload action and treats production
PyPI as authoritative:

- If PyPI exposes neither file, verification fails; advance through review to `0.4.0rc3`.
- If PyPI exposes one file or any filename or digest differs, treat the release as unsafe, yank
  the partial version through PyPI, and advance through review to `0.4.0rc3`.
- If PyPI exposes both exact filenames and digests, verification continues even when the upload
  action reported failure. A successful exact-version install then permits the downstream GitHub
  release job to attach the retained workflow artifacts without rebuilding or republishing.

Only the exact production-index installation receives the bounded 5/10/20/40/80-second
propagation retry. Metadata, checksum, artifact, and CLI failures remain immediate. If that
installation alone exhausts its retry, download the original run artifact and prove production
JSON has the complete exact filename/digest set. Obtain the original verification job database ID,
then run `gh run rerun "$RUN_ID" --job "$VERIFY_JOB_ID"`; this reruns verification and its
dependent release job without rerunning upload. Never rerun a failed publish job. If only GitHub
release creation fails, target only that original job; it reuses the retained workflow artifact and
verifies any existing same-named asset byte-for-byte. A fully cancelled workflow may not reach
verification; inspect production PyPI manually before any further action and never restart build
or publish for a version whose files may have been accepted.

Completion requires successful build, authoritative verification, and GitHub release jobs.
Publish normally succeeds; a failed publish is safe only when the same run's exact-set verification
and GitHub release both succeed. Keep that failed job visible and record a recovered publication
warning in the completion report.

Production `0.4.0` is forbidden until every public-beta exit gate passes. `0.4.0rc2` certifies the
production clean-install candidate, not final beta readiness. Its production-installed workspace
lifecycle gate has now passed as recorded below; that result does not by itself declare final beta
readiness.

### Prepared 0.4.0 public-beta promotion

Production `0.4.0` is the prepared public-beta identity. It becomes the current public beta only
after the complete final gate passes and the reviewed commit is merged, tagged, published to PyPI,
verified, and released on GitHub. This is a first-party identity and documentation promotion of the
verified `0.4.0rc3` state: product code, third-party dependencies, publishing workflows, platform
support, and workspace formats remain unchanged.

Create annotated tag `v0.4.0` only at the exact reviewed and merged promotion commit after the
complete final gate passes, local `master` equals fresh `origin/master`, Git and production PyPI
both lack `0.4.0`, and the maintainer explicitly approves the irreversible tag boundary. Push the
tag once for `publish-pypi.yml`, inspect the retained build evidence, and approve only the exact
protected `pypi` deployment for that tag and commit. The workflow must publish the verified wheel
and source archive and create a non-prerelease GitHub release from those same bytes.

The workflow `rehearse-production-lifecycle.yml` was not dispatched with `0.4.0`: at that time it
was an `0.4.0rcN` candidate gate, and the final promotion inherits the completed `0.4.0rc3`
lifecycle evidence. If the final package requires any product-code, dependency, or workflow change
before tagging, stop this promotion and prepare a later release candidate instead.

### Historical rc3 publication

For `0.4.0rc3`, this was the operative production release-candidate procedure: confirm production
`0.4.0rc3` is unavailable, create and verify annotated tag `v0.4.0rc3` at the reviewed `master`
commit, and push it once for `publish-pypi.yml`. The build evidence had to be inspected before
approving only the exact `pypi` deployment for that tag and commit.

Never move, delete, or reuse a pushed tag or package version. If a package-affecting
`0.4.0rc3` build, upload, verification, or published-package failure occurs, fix it through
review and advance through review to `0.4.0rc4`; do not reuse the failed candidate's tag or
package version.

The exact-set production recovery matrix above also governs `0.4.0rc3`:

- If PyPI exposes neither exact artifact after a tag or upload failure, do not reuse `0.4.0rc3`;
  fix the failure through review and advance through review to `0.4.0rc4`.
- If PyPI exposes one artifact or any filename or digest differs, treat `0.4.0rc3` as unsafe,
  yank `0.4.0rc3` through PyPI, and advance through review to `0.4.0rc4`.
- If PyPI exposes both exact filenames and digests despite an upload-action failure, the same
  run's verification may continue. After a successful exact-version install, the GitHub release
  may reuse the retained bytes without rebuilding or republishing.

Only exhaustion of the production-install propagation window may rerun the original verification
job. First prove that production JSON contains the complete exact filename/digest set from the
original run, obtain that verification job's database ID, then run
`gh run rerun "$RUN_ID" --job "$VERIFY_JOB_ID"`. Never rerun a failed publish job. If only GitHub
release creation fails, rerun only that original release job; it reuses the retained verified
artifacts and verifies any existing same-named asset byte-for-byte.

Production `0.4.0` remains forbidden until every public-beta exit gate passes. `0.4.0rc3` is an
Alpha production candidate and proof of concept approaching public beta, not final beta readiness.

The production package and GitHub prerelease for `0.4.0rc3` use the immutable artifacts from the
tag-bound production workflow. The production-installed lifecycle gate for `0.4.0rc3` passed on
the complete supported matrix in
[workflow run 30098254437](https://github.com/HendrikReh/BundleWalker/actions/runs/30098254437).
The inspected environment results, artifact names, archive and evidence-file hashes, portable
workspace digest, doctor summaries, and installed MCP surface are preserved in the
[0.4.0rc3 production lifecycle evidence](evidence/2026-07-24-production-lifecycle-0.4.0rc3.md).
This passing gate does not by itself declare the final public beta ready.

## Lifecycle rehearsal before the tag

`scripts/rehearse_production_lifecycle.py` runs the backup, restore, no-op upgrade, rollback and
MCP checks with an installed BundleWalker. It accepts every release and release candidate from
`0.4.0` on. With `--workspace` it rehearses with a copy of an existing workspace and leaves the
workspace itself unchanged. Without it, the script initializes a new one.

Install the wheel from `dist/` in a separate environment, then rehearse with each historical
workspace. Git does not store the empty `raw/` directory of these fixtures, so create it:

```bash
VERSION="0.12.0"
REHEARSAL_ROOT="$(mktemp -d)"
export XDG_CONFIG_HOME="$REHEARSAL_ROOT/config"
uv venv --no-config --python 3.13 "$REHEARSAL_ROOT/venv"
uv pip install --no-config --python "$REHEARSAL_ROOT/venv/bin/python" \
  "dist/bundlewalker-$VERSION-py3-none-any.whl"
for release in v1 v2 v3; do
  cp -R "tests/fixtures/historical/$release-clean" "$REHEARSAL_ROOT/$release"
  mkdir -p "$REHEARSAL_ROOT/$release/raw"
  "$REHEARSAL_ROOT/venv/bin/python" scripts/rehearse_production_lifecycle.py \
    --version "$VERSION" \
    --run-root "$REHEARSAL_ROOT/run-$release" \
    --evidence-dir "$REHEARSAL_ROOT/run-$release/evidence" \
    --bundlewalker "$REHEARSAL_ROOT/venv/bin/bundlewalker" \
    --bundlewalker-mcp "$REHEARSAL_ROOT/venv/bin/bundlewalker-mcp" \
    --workspace "$REHEARSAL_ROOT/$release" || break
done
```

Each run must exit zero and write `"result": "passed"` to its `evidence.json`. A release that adds
or removes an MCP tool needs a new row in `TOOLS_SINCE` in the script. The test suite fails until
the newest row matches the tools of the checkout.

This local run does not replace the rehearsal of the published package below.

### MCP compatibility release

For the unreleased transition wheel, repeat the lifecycle command with
`--check-mcp-transition` and a fresh run root. The optional probe initializes
a separate synthetic workspace and records `mcp_modes` for explicit roles and
a restricted workspace. Confirm the standard discovery result still contains
eleven names. Check `mcp_handoff` for an Apply request that survives restart
and a separate owner Discard decision on the same review. See the
[local rehearsal](evidence/2026-12-30-m3-transition.md) for reproduction steps.
The production-installed workflow enables this probe for `0.12.0` and its
release candidates. Run it against the published distribution after release.
Record its version, date, migration instructions, tested launch configurations
and host coverage. Keep the legacy default until a maintainer verifies the
published release record. A checkout or local wheel cannot satisfy this gate.

## Production-installed lifecycle rehearsal

After a release or release candidate is available on PyPI, dispatch the manual rehearsal from
`master` with its exact version, `X.Y.Z` or `X.Y.ZrcN` (where `N` is a positive integer):

```bash
gh workflow run rehearse-production-lifecycle.yml --ref master -f version=0.12.0
```

The rehearsal passes only in all four supported environments: Ubuntu 24.04 and macOS 15, each with
Python 3.13 and Python 3.14. Windows is not supported and is not part of this certification
matrix. The workflow artifact for each matrix job is named:

```text
production-lifecycle-0.12.0-<os>-py<python-version>
```

Download every artifact and inspect its `evidence.json` and bounded sanitized doctor-report copies
before recording a result. Raw doctor reports remain only beneath disposable runner storage and are
never uploaded; only their bounded sanitized copies in `evidence_dir` are workflow artifacts. The
harness does not import BundleWalker from the checkout: it invokes only the entry points installed
from production PyPI. The workflow implementation is not live rehearsal evidence. A live result is
recorded only after all four production-PyPI jobs pass and their artifacts have been independently
inspected in a separate reviewed commit.

Do not substitute a local wheel, a checkout installation, TestPyPI, or another package index when
the production installation or rehearsal fails. Classify the failure before acting:

- For a harness or workflow defect, rerun the same immutable version after fixing the
  reviewed automation, because its published package bytes did not change.
- For a published-package defect, advance to the next version. Fix the package through
  review, then publish and rehearse that new immutable version; do not reuse the failed version's
  tag or package version.

The production-installed lifecycle gate for `0.4.0rc2` passed on the complete supported matrix in
[workflow run 30024736071](https://github.com/HendrikReh/BundleWalker/actions/runs/30024736071).
The independently inspected environment results, artifact names, archive hashes, portable
workspace digest, doctor summaries, and installed MCP surface are preserved in the
[0.4.0rc2 production lifecycle evidence](evidence/2026-07-22-production-lifecycle-0.4.0rc2.md).

The published packages of `0.10.0` and `0.11.0` passed on the same matrix on 2026-12-23. See the
[0.10.0 and 0.11.0 production lifecycle evidence](evidence/2026-12-23-production-lifecycle-0.10.0-and-0.11.0.md).

## Failure and rollback

For production publishing failures, do not retry by rebuilding the same version. Diagnose the
failed job, fix the repository, increment the prerelease or patch version, and run the complete
verification again. The production-installed lifecycle rehearsal's harness/workflow exception is
documented above. If a production release is later found unsafe, stop new installations through the
package index's supported yank mechanism, publish an advisory, and issue a fixed version; never
move, delete, or reuse its Git tag.
