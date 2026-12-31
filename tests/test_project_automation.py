# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from bundlewalker.interfaces.mcp_schemas import READER_TOOL_SPECS, TOOL_SPECS

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FULL_SHA = re.compile(r"^[^@]+@[0-9a-f]{40}$")
NODE_VERSION = "22.22.3"
COMMIT_STEP = "Require the commit of this run in both packages"
WEB_RESOURCE_SMOKE = (
    "from importlib.resources import files; "
    "assert files('bundlewalker.interfaces.web').joinpath('static/index.html').is_file()"
)


def _yaml(relative: str) -> dict[str, Any]:
    content = (PROJECT_ROOT / relative).read_text(encoding="utf-8")
    loaded = yaml.load(content, Loader=yaml.BaseLoader)
    assert isinstance(loaded, dict)
    return cast(dict[str, Any], loaded)


def _steps(workflow: dict[str, Any], job: str) -> list[dict[str, Any]]:
    return cast(list[dict[str, Any]], workflow["jobs"][job]["steps"])


def _run_commands(workflow: dict[str, Any], job: str) -> str:
    return "\n".join(step.get("run", "") for step in _steps(workflow, job))


def _step(workflow: dict[str, Any], job: str, name: str) -> dict[str, Any]:
    return next(step for step in _steps(workflow, job) if step["name"] == name)


def _assert_actions_are_sha_pinned(workflow: dict[str, Any]) -> None:
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            if uses := step.get("uses"):
                assert FULL_SHA.fullmatch(uses), uses


def _assert_exact_node_setup(workflow: dict[str, Any], job: str) -> None:
    setup = next(
        step
        for step in _steps(workflow, job)
        if step.get("uses", "").startswith("actions/setup-node@")
    )
    assert FULL_SHA.fullmatch(setup["uses"])
    assert setup["with"] == {
        "node-version": NODE_VERSION,
        "cache": "npm",
        "cache-dependency-path": "frontend/package-lock.json",
    }


CONTRACTS_DIFF = (
    "git diff --exit-code -- "
    "frontend/src/api/contracts.ts frontend/src/test/fixtures/contracts.json"
)


def _assert_frontend_build_gate(workflow: dict[str, Any], job: str) -> None:
    commands = _run_commands(workflow, job)
    for required in (
        "npm ci",
        "npm run build",
        "npm audit --audit-level=high",
        "uv run python scripts/generate_web_contracts.py",
        CONTRACTS_DIFF,
        "git diff --exit-code -- src/bundlewalker/interfaces/web/static",
    ):
        assert required in commands
    _assert_exact_node_setup(workflow, job)


def _assert_archives_require_hashed_assets(workflow: dict[str, Any], job: str) -> None:
    commands = _run_commands(workflow, job)
    assert "re.fullmatch" in commands
    assert "[A-Za-z0-9_-]{8,}" in commands


def _assert_frontend_publish_gate(workflow: dict[str, Any]) -> None:
    commands = _run_commands(workflow, "build")
    ordered_commands = (
        "npm ci",
        "npm run format:check",
        "npm run lint",
        "npm run test",
        "uv run python scripts/generate_web_contracts.py",
        "npm run build",
        CONTRACTS_DIFF,
        "git diff --exit-code -- src/bundlewalker/interfaces/web/static",
        "npm audit --audit-level=high",
        "npx playwright install --with-deps chromium",
        "uv run python scripts/run_web_smoke.py -- npm --prefix frontend run test:e2e",
    )
    for command in ordered_commands:
        assert command in commands
    positions = [commands.index(command) for command in ordered_commands]
    assert positions == sorted(positions)


def test_ci_has_the_required_matrix_of_the_supported_systems() -> None:
    workflow = _yaml(".github/workflows/ci.yml")

    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["env"]["UV_VERSION"] == "0.11.28"
    assert workflow["on"]["push"]["branches"] == ["master"]
    assert "pull_request" in workflow["on"]

    supported = workflow["jobs"]["supported"]
    assert supported["strategy"]["fail-fast"] == "false"
    assert supported["strategy"]["matrix"] == {
        "os": ["ubuntu-24.04", "macos-15"],
        "python-version": ["3.13", "3.14"],
    }
    supported_commands = _run_commands(workflow, "supported")
    for command in (
        "uv sync --locked",
        "uv lock --check",
        "uv run pytest -m 'not eval' -q",
        "uv run ruff format --check .",
        "uv run ruff check .",
        "uv run pyright",
    ):
        assert command in supported_commands

    _step(workflow, "supported", "Run benchmark correctness smoke")

    # A job that may fail tells nobody anything, so each one counts for the required check.
    assert not any("continue-on-error" in job for job in workflow["jobs"].values())
    assert "windows" not in str(workflow).casefold()

    required = workflow["jobs"]["required"]
    assert required["if"] == "always()"
    assert {*required["needs"], "required"} == set(workflow["jobs"])
    required_commands = _run_commands(workflow, "required")
    for job in required["needs"]:
        assert f'test "${{{{ needs.{job}.result }}}}" = "success"' in required_commands
    _assert_actions_are_sha_pinned(workflow)


def test_ci_measures_what_the_tests_reach() -> None:
    workflow = _yaml(".github/workflows/ci.yml")
    commands = _run_commands(workflow, "coverage")
    for command in (
        "uv sync --locked",
        "uv run coverage run -m pytest -m 'not eval' -q",
        "uv run coverage combine",
        'uv run coverage report --format=markdown >> "$GITHUB_STEP_SUMMARY"',
    ):
        assert command in commands

    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    coverage = project["tool"]["coverage"]
    assert coverage["run"]["source_pkgs"] == ["bundlewalker"]
    assert coverage["run"]["branch"] is True
    # Most of what starts and what is interrupted runs in processes that the tests start.
    assert coverage["run"]["patch"] == ["subprocess"]
    assert coverage["report"]["fail_under"] == 90


def test_frontend_publish_policy_rejects_missing_contract_diff() -> None:
    workflow = _yaml(".github/workflows/publish-testpypi.yml")
    reproducibility = _step(workflow, "build", "Require reproducible contracts and assets")
    run = str(reproducibility["run"])
    assert CONTRACTS_DIFF in run
    reproducibility["run"] = run.replace(CONTRACTS_DIFF, "")

    with pytest.raises(AssertionError):
        _assert_frontend_publish_gate(workflow)


def test_pages_publishes_only_the_site_from_master() -> None:
    workflow = _yaml(".github/workflows/pages.yml")
    publish = _yaml(".github/workflows/publish-pypi.yml")
    assert set(workflow["on"]) == {"push", "workflow_dispatch", "workflow_run"}
    assert workflow["on"]["workflow_run"] == {
        "workflows": [publish["name"]],
        "types": ["completed"],
    }
    assert workflow["on"]["push"] == {
        "branches": ["master"],
        "paths": ["pages/**", "scripts/build_pages.py", ".github/workflows/pages.yml"],
    }
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"]["cancel-in-progress"] == "false"
    _assert_actions_are_sha_pinned(workflow)

    build = workflow["jobs"]["build"]
    assert build["if"] == "github.ref == 'refs/heads/master'"
    checkout = _step(workflow, "build", "Check out repository")
    assert checkout["with"] == {"persist-credentials": "false"}
    site = _step(workflow, "build", "Build site for the latest release")
    assert build["outputs"]["tag"] == "${{ steps." + site["id"] + ".outputs.tag }}"
    upload = _step(workflow, "build", "Upload site")
    assert upload["uses"].startswith("actions/upload-pages-artifact@")
    assert upload["with"] == {"path": "_site"}

    deploy = workflow["jobs"]["deploy"]
    assert deploy["needs"] == ["build"]
    assert deploy["if"] == (
        "github.event_name != 'workflow_run' || "
        "github.event.workflow_run.head_branch == needs.build.outputs.tag"
    )
    assert deploy["permissions"] == {"pages": "write", "id-token": "write"}
    assert deploy["environment"]["name"] == "github-pages"
    assert _step(workflow, "deploy", "Deploy site")["uses"].startswith("actions/deploy-pages@")


def _build_pages(
    tmp_path: Path, tag: str, *, defect: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the actual Pages build with an offline response from GitHub."""
    workflow = _yaml(".github/workflows/pages.yml")
    shutil.copytree(PROJECT_ROOT / "pages", tmp_path / "pages")
    (tmp_path / "scripts").symlink_to(PROJECT_ROOT / "scripts", target_is_directory=True)
    version = tag.removeprefix("v")
    assets = [{"name": f"bundlewalker-{version}.tar.gz", "state": "uploaded"}]
    if defect != "partial":
        state = "starter" if defect == "unfinished" else "uploaded"
        assets.append({"name": f"bundlewalker-{version}-py3-none-any.whl", "state": state})
    release = {
        "tag_name": tag,
        "prerelease": defect == "prerelease",
        "draft": defect == "draft",
        "assets": assets,
    }
    stub = """
    gh() {
        test "$*" = "api repos/example/BundleWalker/releases/latest" || exit 1
        cat
    }
    """
    return subprocess.run(
        ["bash", "-eo", "pipefail", "-c", stub + _run_commands(workflow, "build")],
        cwd=tmp_path,
        env={
            "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
            "GITHUB_REPOSITORY": "example/BundleWalker",
            "GITHUB_OUTPUT": str(tmp_path / "output"),
        },
        input=json.dumps(release),
        capture_output=True,
        text=True,
    )


def test_shared_skill_discovery_and_reader_examples() -> None:
    skill = PROJECT_ROOT / ".agents/skills/bundlewalker/SKILL.md"
    claude = PROJECT_ROOT / ".claude/skills/bundlewalker/SKILL.md"
    assert skill.is_file() and claude.samefile(skill)

    _, header, instructions = skill.read_text(encoding="utf-8").split("---", 2)
    metadata = yaml.safe_load(header)
    assert metadata["name"] == skill.parent.name
    assert metadata["description"].strip()

    examples = json.loads(instructions.split("```json\n", 1)[1].split("```", 1)[0])
    assert examples.keys() == {spec.name for spec in READER_TOOL_SPECS}
    for spec in READER_TOOL_SPECS:
        spec.input_model.model_validate(examples[spec.name])


def test_pages_uses_the_latest_release_for_every_pin_and_tagged_link(tmp_path: Path) -> None:
    result = _build_pages(tmp_path, "v2.10.3")
    assert result.returncode == 0, result.stderr
    upload = _step(_yaml(".github/workflows/pages.yml"), "build", "Upload site")
    site = tmp_path / upload["with"]["path"]
    html = (site / "index.html").read_text(encoding="utf-8")
    assert "{{VERSION}}" not in html
    tagline = "A local wiki for your agents"
    assert f"<title>BundleWalker · {tagline}</title>" in html
    assert f'property="og:title" content="BundleWalker · {tagline}"' in html
    preview = "https://hendrikreh.github.io/BundleWalker/assets/agent-preview.png"
    assert f'property="og:image" content="{preview}"' in html
    assert (site / "assets/agent-preview.png").is_file()
    steps = html.partition('id="how-it-works"')[2].partition("</section>")[0]
    assert "/blob/v2.10.3/docs/user-guide.md#use-bundlewalker-through-a-local-mcp-host" in steps
    assert "/blob/v2.10.3/docs/agent-skill.md" in steps
    assert "/blob/master/docs/agent-skill.md" not in html
    assert "/releases/tag/v2.10.3" in html
    assert "v2.10.3 <span>Public beta</span>" in html
    assert html.count('uv tool install "bundlewalker==2.10.3"') == 2
    assert "pip install bundlewalker==2.10.3" in html
    assert set(re.findall(r"/blob/(v[^/]+)/", html)) == {"v2.10.3"}
    for section in (
        "manage-workspace-bookmarks",
        "explore-an-okf-bundle",
        "trusted-agent-access",
        "preview-a-pdf-or-web-page",
        "import-several-files-in-the-browser",
    ):
        assert f"/blob/v2.10.3/docs/user-guide.md#{section}" in html
    assert "Read a folder" in html
    assert "Open OKF bundle" not in html
    assert "OKF Explorer" not in html
    assert "New workspace" in html
    assert (site / "assets/okf-graph.png").is_file()
    assert "/blob/v2.10.3/LICENSE-SCOPE.md" in html
    assert (site / "assets/card-catalog.webp").is_file()
    assert (tmp_path / "output").read_text().strip() == "tag=v2.10.3"


def test_pages_ships_every_file_and_section_it_refers_to() -> None:
    pages = PROJECT_ROOT / "pages"
    html = (pages / "index.html").read_text(encoding="utf-8")
    css = (pages / "style.css").read_text(encoding="utf-8")
    targets = set(re.findall(r'\b(?:src|srcset|href)="([^"]+)"', html))
    files = {target for target in targets if not target.startswith(("https://", "#"))}
    files |= set(re.findall(r'url\("([^"]+)"\)', css))
    assert {name for name in files if not (pages / name).is_file()} == set()
    shown = files | {"assets/agent-preview.png"}
    pictures = {f"assets/cockpit/{path.name}" for path in (pages / "assets/cockpit").iterdir()}
    assert pictures <= shown
    sections = {target[1:] for target in targets if target.startswith("#")}
    assert sections <= set(re.findall(r'\bid="([^"]+)"', html))


@pytest.mark.parametrize("tag", ["v1", "v2.0.0rc1", "2.0.0", "v2.0.0\nother=value"])
def test_pages_refuses_invalid_or_nonfinal_tags(tmp_path: Path, tag: str) -> None:
    assert _build_pages(tmp_path, tag).returncode != 0


@pytest.mark.parametrize("defect", ["draft", "prerelease", "partial", "unfinished"])
def test_pages_refuses_unpublished_or_incomplete_releases(tmp_path: Path, defect: str) -> None:
    assert _build_pages(tmp_path, "v2.10.3", defect=defect).returncode != 0


def test_benchmark_workflow_is_scheduled_manual_and_nonblocking() -> None:
    workflow = _yaml(".github/workflows/benchmarks.yml")
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["on"]["schedule"] == [{"cron": "17 3 * * 2"}]
    assert "workflow_dispatch" in workflow["on"]
    assert "pull_request" not in workflow["on"]
    measure = workflow["jobs"]["measure"]
    assert measure["strategy"]["fail-fast"] == "false"
    assert measure["strategy"]["matrix"] == {
        "os": ["ubuntu-24.04", "macos-15"],
        "python-version": ["3.13", "3.14"],
    }
    commands = _run_commands(workflow, "measure")
    assert "uv sync --locked" in commands
    assert "uv run python -m benchmarks run" in commands
    assert "smoke,small,medium,large,probe" in commands
    assert "suite-1-${{ github.sha }}" in commands
    assert "${{ github.run_id }}.json" in commands
    assert workflow["jobs"]["summarize"]["needs"] == ["measure"]
    _assert_actions_are_sha_pinned(workflow)


def test_normal_ci_runs_benchmark_correctness_without_timing_assertions() -> None:
    workflow = _yaml(".github/workflows/ci.yml")
    commands = _run_commands(workflow, "supported")
    assert (
        "uv run python -m benchmarks run --profiles smoke --correctness-only "
        '--output "$RUNNER_TEMP/benchmark-smoke.json"' in commands
    )
    assert "benchmark baseline" not in commands.casefold()


def test_ci_builds_once_and_smoke_tests_both_distribution_formats() -> None:
    workflow = _yaml(".github/workflows/ci.yml")

    assert workflow["jobs"]["build"]["needs"] == ["supported", "frontend"]
    build_commands = _run_commands(workflow, "build")
    assert "uv build --clear --no-sources" in build_commands
    assert "uv run twine check dist/*" in build_commands
    assert "static/index.html" in build_commands
    assert "static/.vite/manifest.json" in build_commands
    assert "static/assets/" in build_commands
    _assert_frontend_build_gate(workflow, "build")
    _assert_archives_require_hashed_assets(workflow, "build")

    artifact_smoke = workflow["jobs"]["artifact-smoke"]
    assert artifact_smoke["needs"] == ["build"]
    assert artifact_smoke["strategy"]["matrix"] == {
        "os": ["ubuntu-24.04", "macos-15"],
        "python-version": ["3.13", "3.14"],
    }
    artifact_commands = _run_commands(workflow, "artifact-smoke")
    assert "dist/*.whl" in artifact_commands
    assert "bundlewalker-web --help" in artifact_commands
    assert WEB_RESOURCE_SMOKE in artifact_commands
    assert "bundlewalker[web]" not in artifact_commands

    sdist_smoke = workflow["jobs"]["sdist-smoke"]
    assert sdist_smoke["needs"] == ["build"]
    assert sdist_smoke["strategy"]["matrix"] == {
        "os": ["ubuntu-24.04", "macos-15"],
        "python-version": ["3.13", "3.14"],
    }
    sdist_commands = _run_commands(workflow, "sdist-smoke")
    assert "dist/*.tar.gz" in sdist_commands
    assert "${{ matrix.python-version }}" in sdist_commands
    assert "bundlewalker-web --help" in sdist_commands
    assert WEB_RESOURCE_SMOKE in sdist_commands
    assert "bundlewalker[web]" not in sdist_commands

    required_needs = workflow["jobs"]["required"]["needs"]
    for dependency in ("supported", "build", "artifact-smoke", "sdist-smoke"):
        assert dependency in required_needs
    _assert_actions_are_sha_pinned(workflow)


@pytest.mark.parametrize("job", ("artifact-smoke", "sdist-smoke"))
def test_ci_smoke_jobs_install_without_a_checkout_or_shared_uv_cache(job: str) -> None:
    workflow = _yaml(".github/workflows/ci.yml")

    assert not any(
        step.get("uses", "").startswith("actions/checkout@") for step in _steps(workflow, job)
    )
    setup = _step(workflow, job, "Install uv and Python")
    assert setup["with"].get("enable-cache") == "false"


def test_ci_requires_reproducible_frontend_and_real_browser_smoke() -> None:
    workflow = _yaml(".github/workflows/ci.yml")

    frontend = workflow["jobs"]["frontend"]
    assert frontend["runs-on"] == "ubuntu-24.04"
    _assert_frontend_build_gate(workflow, "frontend")
    commands = _run_commands(workflow, "frontend")
    for required in ("npm run format:check", "npm run lint", "npm run test"):
        assert required in commands
    assert "npx playwright install --with-deps chromium" in commands
    assert (
        "uv run python scripts/run_web_smoke.py -- npm --prefix frontend run test:e2e" in commands
    )

    required = workflow["jobs"]["required"]
    assert "frontend" in required["needs"]
    assert 'test "${{ needs.frontend.result }}" = "success"' in _run_commands(workflow, "required")
    _assert_actions_are_sha_pinned(workflow)


def test_sdist_force_includes_ignored_historical_fixture_representation() -> None:
    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    tracked = subprocess.run(
        ["git", "ls-files", "--", "tests/fixtures/historical"],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    hidden_fixture_files = {
        path for path in tracked.stdout.splitlines() if ".bundlewalker" in Path(path).parts
    }
    assert len(hidden_fixture_files) == 28

    force_include = project["tool"]["hatch"]["build"]["targets"]["sdist"]["force-include"]
    web_static = "src/bundlewalker/interfaces/web/static"
    assert {source: target for source, target in force_include.items() if source == web_static} == {
        web_static: web_static
    }
    historical_force_include = {
        source: target for source, target in force_include.items() if source != web_static
    }
    assert historical_force_include == {
        "tests/fixtures/historical/empty-directories.json": (
            "tests/fixtures/historical/empty-directories.json"
        ),
        **{path: path for path in hidden_fixture_files},
    }


def test_ci_requires_dependency_audit() -> None:
    workflow = _yaml(".github/workflows/ci.yml")

    audit_commands = _run_commands(workflow, "dependency-audit")
    assert (
        "uv export --frozen --no-emit-project --output-file "
        '"$RUNNER_TEMP/bundlewalker-audit-requirements.txt" >/dev/null' in audit_commands
    )
    assert (
        "uv run pip-audit --strict --requirement "
        '"$RUNNER_TEMP/bundlewalker-audit-requirements.txt" --require-hashes --disable-pip'
        in audit_commands
    )


def test_dependabot_updates_python_actions_and_the_frontend_weekly() -> None:
    config = _yaml(".github/dependabot.yml")

    assert config["version"] == "2"
    assert config["updates"] == [
        {
            "package-ecosystem": "uv",
            "directory": "/",
            "schedule": {
                "interval": "weekly",
                "day": "monday",
                "time": "05:00",
                "timezone": "Europe/Berlin",
            },
            "open-pull-requests-limit": "5",
        },
        {
            "package-ecosystem": "github-actions",
            "directory": "/",
            "schedule": {
                "interval": "weekly",
                "day": "monday",
                "time": "05:30",
                "timezone": "Europe/Berlin",
            },
            "open-pull-requests-limit": "5",
        },
        {
            "package-ecosystem": "npm",
            "directory": "/frontend",
            "schedule": {
                "interval": "weekly",
                "day": "monday",
                "time": "06:00",
                "timezone": "Europe/Berlin",
            },
            "open-pull-requests-limit": "5",
            "groups": {
                "frontend-runtime": {"dependency-type": "production"},
                "frontend-tools": {"dependency-type": "development"},
            },
        },
    ]


def test_codeql_scans_python_on_changes_and_schedule() -> None:
    workflow = _yaml(".github/workflows/codeql.yml")

    assert workflow["permissions"] == {
        "contents": "read",
        "security-events": "write",
    }
    assert workflow["on"]["push"]["branches"] == ["master"]
    assert "pull_request" in workflow["on"]
    assert workflow["on"]["schedule"] == [{"cron": "23 4 * * 1"}]
    assert workflow["jobs"]["analyze"]["strategy"]["matrix"] == {"language": ["python"]}
    _assert_actions_are_sha_pinned(workflow)


@pytest.mark.parametrize("name", ["ci", "publish-testpypi", "publish-pypi"])
def test_packages_without_the_commit_of_the_run_are_refused(name: str, tmp_path: Path) -> None:
    steps = _steps(_yaml(f".github/workflows/{name}.yml"), "build")
    names = [step["name"] for step in steps]
    script = next(step for step in steps if step["name"] == COMMIT_STEP)["run"]
    build = next(i for i, step in enumerate(steps) if "uv build " in step.get("run", ""))
    assert build < names.index(COMMIT_STEP)
    upload = next(i for i, step in enumerate(steps) if "upload-artifact" in step.get("uses", ""))
    assert names.index(COMMIT_STEP) < upload

    # The step as it stands in the workflow, with the Python of this test.
    script = script.replace("uv run python", shlex.quote(sys.executable))
    commit = "a" * 40
    for wheel, sdist, accepted in (
        (commit, commit, True),
        (f"{commit}-dirty", commit, False),
        (commit, "b" * 40, False),
        (None, commit, False),
        (commit, None, False),
    ):
        _write_packages(tmp_path / "dist", wheel, sdist)
        result = subprocess.run(
            ["bash", "-eo", "pipefail", "-c", script],
            cwd=tmp_path,
            env={**os.environ, "GITHUB_SHA": commit},
            capture_output=True,
            check=False,
        )
        assert (result.returncode == 0) is accepted, (wheel, sdist, result.stderr)


def _write_packages(dist: Path, wheel: str | None, sdist: str | None) -> None:
    dist.mkdir(exist_ok=True)
    with zipfile.ZipFile(dist / "bundlewalker-1.0-py3-none-any.whl", "w") as archive:
        archive.writestr("bundlewalker/__init__.py", "")
        if wheel is not None:
            archive.writestr("bundlewalker/_commit.txt", f"{wheel}\n")
    with tarfile.open(dist / "bundlewalker-1.0.tar.gz", "w:gz") as archive:
        content = b"" if sdist is None else f"{sdist}\n".encode()
        name = "PKG-INFO" if sdist is None else "src/bundlewalker/_commit.txt"
        member = tarfile.TarInfo(f"bundlewalker-1.0/{name}")
        member.size = len(content)
        archive.addfile(member, io.BytesIO(content))


def test_testpypi_workflow_is_manual_oidc_only_and_verifies_publication() -> None:
    workflow = _yaml(".github/workflows/publish-testpypi.yml")

    workflow_dispatch = workflow["on"]["workflow_dispatch"]
    assert workflow_dispatch["inputs"]["version"]["required"] == "true"
    assert workflow_dispatch["inputs"]["version"]["type"] == "string"
    assert workflow["permissions"] == {"contents": "read"}
    build = workflow["jobs"]["build"]
    assert build["if"] == "github.ref == 'refs/heads/master'"
    build_commands = _run_commands(workflow, "build")
    assert "0.12.0a*|0.12.0rc*" in build_commands
    assert "0.6.0a*|0.6.0rc*" not in build_commands
    assert "uv build --clear --no-sources" in build_commands
    assert "uv run twine check dist/*" in build_commands
    build_run_steps = [step["run"] for step in _steps(workflow, "build") if "run" in step]
    assert (
        "uv export --frozen --no-emit-project --output-file "
        '"$RUNNER_TEMP/bundlewalker-audit-requirements.txt" >/dev/null' in build_run_steps
    )
    assert (
        "uv run pip-audit --strict --requirement "
        '"$RUNNER_TEMP/bundlewalker-audit-requirements.txt" --require-hashes --disable-pip'
        in build_run_steps
    )

    publish = workflow["jobs"]["publish"]
    assert publish["if"] == "github.ref == 'refs/heads/master'"
    assert publish["needs"] == ["build"]
    assert publish["environment"]["name"] == "testpypi"
    assert publish["permissions"] == {"id-token": "write"}
    publish_steps = _steps(workflow, "publish")
    assert publish_steps[-1]["uses"].startswith(
        "pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086"
    )
    assert publish_steps[-1]["with"]["repository-url"] == "https://test.pypi.org/legacy/"
    assert workflow["jobs"]["verify"]["needs"] == ["publish"]
    verify_commands = _run_commands(workflow, "verify")
    assert "--no-deps --default-index https://test.pypi.org/simple" in verify_commands
    assert "bundlewalker-web --help" in verify_commands
    assert WEB_RESOURCE_SMOKE in verify_commands
    _assert_frontend_build_gate(workflow, "build")
    assert "static/index.html" in build_commands
    assert "static/.vite/manifest.json" in build_commands
    assert "static/assets/" in build_commands
    _assert_archives_require_hashed_assets(workflow, "build")
    _assert_frontend_publish_gate(workflow)
    _assert_actions_are_sha_pinned(workflow)


def test_publishing_workflows_pin_approved_publisher_action() -> None:
    testpypi_text = (PROJECT_ROOT / ".github/workflows/publish-testpypi.yml").read_text(
        encoding="utf-8"
    )
    production_text = (PROJECT_ROOT / ".github/workflows/publish-pypi.yml").read_text(
        encoding="utf-8"
    )
    publisher = "pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086 # v1.14.3"

    assert publisher in testpypi_text
    assert publisher in production_text
    assert testpypi_text.count(publisher) == 1
    assert production_text.count(publisher) == 1


def test_testpypi_verification_retries_bounded_propagation_delay() -> None:
    workflow = _yaml(".github/workflows/publish-testpypi.yml")
    verify = workflow["jobs"]["verify"]
    install_step = next(
        step
        for step in _steps(workflow, "verify")
        if step["name"] == "Install and smoke-test published prerelease"
    )
    script = install_step["run"]
    install_command = (
        "uv pip install --python .testpypi-venv/bin/python --no-deps "
        '--default-index https://test.pypi.org/simple "bundlewalker==${{ inputs.version }}"'
    )

    assert "continue-on-error" not in verify
    assert "continue-on-error" not in install_step
    assert "retry_delays=(5 10 20 40 80)" in script
    assert "for attempt in 1 2 3 4 5 6; do" in script
    assert f"if {install_command}; then" in script
    assert 'if [ "$attempt" -eq 6 ]; then' in script
    assert "exit 1" in script
    assert "break" in script
    assert 'delay="${retry_delays[$((attempt - 1))]}"' in script
    assert 'sleep "$delay"' in script


def test_workspace_lifecycle_policy_and_commands_are_published() -> None:
    policy = (PROJECT_ROOT / "docs/workspace-compatibility.md").read_text(encoding="utf-8")
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    user_guide = (PROJECT_ROOT / "docs/user-guide.md").read_text(encoding="utf-8")
    tutorial = (PROJECT_ROOT / "docs/tutorial.md").read_text(encoding="utf-8")
    releases = (PROJECT_ROOT / "docs/maintainers/releases.md").read_text(encoding="utf-8")

    for command in (
        "bundlewalker workspace status",
        "bundlewalker workspace backup",
        "bundlewalker workspace restore",
        "bundlewalker workspace upgrade",
        "bundlewalker workspace repair",
    ):
        assert command in policy
        assert command in user_guide
    for warning in (
        "unencrypted",
        "raw source",
        ".bundlewalker",
        "pending review",
        "new or empty",
    ):
        assert warning in policy.lower()
    assert "docs/workspace-compatibility.md" in readme
    assert "workspace backup" in tutorial.lower()
    assert "pre-upgrade backup" in releases.lower()
    assert "sha-256" in releases.lower()


def test_doctor_diagnostics_and_redacted_support_reports_are_published() -> None:
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    user_guide = (PROJECT_ROOT / "docs/user-guide.md").read_text(encoding="utf-8")
    design = (
        PROJECT_ROOT / "docs/superpowers/specs/2026-07-19-bundlewalker-doctor-diagnostics-design.md"
    ).read_text(encoding="utf-8")
    implementation_plan = (
        PROJECT_ROOT / "docs/superpowers/plans/2026-07-19-bundlewalker-doctor-diagnostics.md"
    ).read_text(encoding="utf-8")
    support = (PROJECT_ROOT / "SUPPORT.md").read_text(encoding="utf-8")
    security = (PROJECT_ROOT / "SECURITY.md").read_text(encoding="utf-8")
    changelog = (PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    assert "bundlewalker doctor" in readme
    for phrase in (
        "bundlewalker doctor [PATH] [--report REPORT.json]",
        "Warnings exit `0`",
        "failures exit `1`",
        "schema version `1`",
        "read-only",
        "offline",
        "<REVIEW_ID>",
    ):
        assert phrase in user_guide
    assert "redacted JSON support report" in support
    assert "review the report" in support.lower()
    assert "private vulnerability" in security.lower()
    assert "doctor" in changelog.lower()
    for document in (design, implementation_plan):
        assert "cannot atomically prove" in document
        assert "unrelated replacement" in document
        assert "retains the owner-only partial target" in document
    for document in (readme, user_guide, support, security):
        assert "inspect and remove" in document.lower()
        assert "before retrying" in document.lower()
    assert "owner-only partial support-report target" in changelog


def test_mcp_host_documentation_is_published() -> None:
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    user_guide = (PROJECT_ROOT / "docs/user-guide.md").read_text(encoding="utf-8")
    tutorial = (PROJECT_ROOT / "docs/tutorial.md").read_text(encoding="utf-8")
    setup = (PROJECT_ROOT / "docs/vscode-copilot-mcp-setup.md").read_text(encoding="utf-8")
    compatibility = (PROJECT_ROOT / "docs/mcp-compatibility.md").read_text(encoding="utf-8")

    for document in (readme, user_guide, tutorial):
        assert "vscode-copilot-mcp-setup.md" in document
        assert "mcp-compatibility.md" in document

    for phrase in (
        ".vscode/mcp.json",
        "envFile",
        "${input:",
        "Configure Tools",
        "MCP: List Servers",
        "MCP: Browse Resources",
        "Show Output",
    ):
        assert phrase in setup

    for phrase in (
        "Visual Studio Code 1.129.1",
        "GitHub Copilot 0.57.0",
        "BundleWalker 0.4.0rc2",
        "MCP Python SDK 1.28.1",
        "MCP protocol 2025-11-25",
        "macOS",
        "resources",
        "discard",
        "apply",
        "restart",
        "transaction recovery",
    ):
        assert phrase in compatibility

    for tool in (
        "workspace_status",
        "search_concepts",
        "ask",
        "lint",
        "prepare_ingestion",
        "prepare_synthesis",
        "prepare_refresh",
        "get_pending_review",
        "apply_review",
        "discard_review",
    ):
        assert f"`{tool}`" in compatibility


def test_mcp_record_keeps_the_scripted_check_apart_from_the_host_certification() -> None:
    compatibility = (PROJECT_ROOT / "docs/mcp-compatibility.md").read_text(encoding="utf-8")

    installed = compatibility.split("## Installed 0.6.0 package\n", maxsplit=1)[1].split(
        "\n## ", maxsplit=1
    )[0]
    normalized = " ".join(installed.split())
    for phrase in (
        "BundleWalker 0.6.0",
        "MCP Python SDK 1.30.0",
        "MCP protocol 2025-11-25",
        "does not renew the VS Code/Copilot certification",
        "says nothing about a real provider",
    ):
        assert phrase in normalized
    for spec in TOOL_SPECS:
        assert f"`{spec.name}`" in installed

    host = next(
        line
        for line in compatibility.splitlines()
        if line.startswith("| Visual Studio Code with GitHub Copilot |")
    )
    assert "Certified with `0.4.0rc2`" in host
    assert "Not repeated for a later release" in host
    assert "experimental" not in compatibility


def test_contributor_documentation_keeps_historical_records_immutable() -> None:
    contributing = (PROJECT_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")

    assert "Historical plans and specifications are immutable project records." in contributing
    assert "Do not synchronize them with later edits to active documentation." in contributing
    assert "After every user-guide edit, update the embedded block" not in contributing


@pytest.mark.parametrize("archive", ("plans", "specs"))
def test_ruff_format_excludes_immutable_historical_records(archive: str) -> None:
    archive_path = PROJECT_ROOT / "docs/superpowers" / archive
    sentinel = archive_path / "_ruff-exclusion-contract.md"
    unformatted = "# Ruff exclusion contract\n\n```python\nvalues=[1,2,3]\n```\n"
    sentinel.write_text(unformatted, encoding="utf-8")

    try:
        completed = subprocess.run(
            ["ruff", "format", "--check", "."],
            cwd=PROJECT_ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
    finally:
        sentinel.unlink()

    assert completed.returncode == 0, completed.stdout + completed.stderr


def test_pypi_workflow_is_tag_gated_oidc_only_and_reuses_exact_artifacts() -> None:
    path = PROJECT_ROOT / ".github/workflows/publish-pypi.yml"
    workflow_text = path.read_text(encoding="utf-8")
    workflow = _yaml(".github/workflows/publish-pypi.yml")

    assert workflow["on"] == {"push": {"tags": ["v*"]}}
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["env"]["UV_VERSION"] == "0.11.28"
    assert list(workflow["jobs"]) == ["build", "publish", "verify", "github-release"]

    build = workflow["jobs"]["build"]
    assert build["outputs"] == {"version": "${{ steps.identity.outputs.version }}"}
    build_commands = _run_commands(workflow, "build")
    for required in (
        'test "$GITHUB_REF_TYPE" = "tag"',
        'test "$GITHUB_REF_NAME" = "v${version}"',
        r"0\.12\.0(?:rc[1-9][0-9]*)?",
        "uv sync --locked",
        "uv lock --check",
        "uv run pytest -m 'not eval' -q",
        "uv run ruff format --check .",
        "uv run ruff check .",
        "uv run pyright",
        "uv run pip-audit --strict",
        "uv build --clear --no-sources",
        'uv run twine check "${artifacts[@]}"',
        "bundlewalker --help",
        "bundlewalker-mcp --help",
        "bundlewalker-web --help",
        WEB_RESOURCE_SMOKE,
        "sha256sum",
    ):
        assert required in build_commands
    _assert_frontend_build_gate(workflow, "build")
    assert "static/index.html" in build_commands
    assert "static/.vite/manifest.json" in build_commands
    assert "static/assets/" in build_commands
    _assert_archives_require_hashed_assets(workflow, "build")
    _assert_frontend_publish_gate(workflow)
    assert "persist-credentials" in str(_steps(workflow, "build")[0])
    assert _steps(workflow, "build")[0]["with"]["persist-credentials"] == "false"

    publish = workflow["jobs"]["publish"]
    assert publish["needs"] == ["build"]
    assert publish["environment"]["name"] == "pypi"
    assert publish["permissions"] == {"id-token": "write"}
    publish_action = _steps(workflow, "publish")[-1]
    assert publish_action["uses"].startswith("pypa/gh-action-pypi-publish@")
    assert "with" not in publish_action

    verify = workflow["jobs"]["verify"]
    assert verify["needs"] == ["build", "publish"]
    assert verify["permissions"] == {"contents": "read"}
    verify_commands = _run_commands(workflow, "verify")
    assert "retry_delays=(5 10 20 40 80)" in verify_commands
    assert "--default-index https://pypi.org/simple" in verify_commands
    assert "https://pypi.org/pypi/bundlewalker/${version}/json" in verify_commands
    assert 'item["digests"]["sha256"]' in verify_commands

    release = workflow["jobs"]["github-release"]
    assert release["needs"] == ["build", "verify"]
    assert release["permissions"] == {"contents": "write"}
    release_commands = _run_commands(workflow, "github-release")
    assert "gh release create" in release_commands
    assert "--prerelease" in release_commands
    assert "gh release upload" in release_commands
    assert "gh release download" in release_commands
    assert "cmp --silent" in release_commands

    assert workflow_text.count("uv build --clear --no-sources") == 1
    assert workflow_text.count("pypa/gh-action-pypi-publish@") == 1
    assert "repository-url:" not in workflow_text
    assert "password:" not in workflow_text
    assert "secrets." not in workflow_text
    assert "continue-on-error" not in workflow_text
    for job_name in ("publish", "verify", "github-release"):
        assert any(
            step.get("uses", "").startswith("actions/download-artifact@")
            for step in _steps(workflow, job_name)
        )
    _assert_actions_are_sha_pinned(workflow)


def test_pypi_workflow_uses_its_release_lane_and_prerelease_branches() -> None:
    workflow = _yaml(".github/workflows/publish-pypi.yml")
    identity_script = _step(workflow, "build", "Validate release identity")["run"]
    pattern_match = re.search(
        r'assert re\.fullmatch\(r"(?P<pattern>[^"]+)", value\)', identity_script
    )
    assert pattern_match is not None
    version_pattern = pattern_match.group("pattern")

    for version in ("0.12.0rc1", "0.12.0rc2", "0.12.0rc10", "0.12.0"):
        assert re.fullmatch(version_pattern, version), version
    for version in ("0.12.0rc0", "0.12.1rc1", "0.12.0a2", "0.10.0", "0.9.0", "1.0.0"):
        assert re.fullmatch(version_pattern, version) is None, version

    release_script = _step(workflow, "github-release", "Create or complete the GitHub release")[
        "run"
    ]
    prerelease_match = re.search(
        r'expected_prerelease=false\s+case "\$version" in\s+'
        r"(?P<pattern>\S+)\) expected_prerelease=true ;;\s+esac",
        release_script,
    )
    assert prerelease_match is not None
    prerelease_pattern = prerelease_match.group("pattern")
    for version in ("0.12.0rc1", "0.12.0rc2", "0.12.0rc10"):
        assert fnmatchcase(version, prerelease_pattern), version
    assert not fnmatchcase("0.12.0", prerelease_pattern)
    assert not fnmatchcase("0.6.0rc1", prerelease_pattern)


def test_pypi_workflow_requires_exact_artifacts_in_every_downstream_job() -> None:
    workflow = _yaml(".github/workflows/publish-pypi.yml")
    artifact_script = _step(workflow, "build", "Validate exact artifacts and metadata")["run"]
    assert 'test "${#artifacts[@]}" -eq 2' in artifact_script
    assert (
        'test -f "dist/bundlewalker-${{ steps.identity.outputs.version }}-py3-none-any.whl"'
        in artifact_script
    )
    assert (
        'test -f "dist/bundlewalker-${{ steps.identity.outputs.version }}.tar.gz"'
        in artifact_script
    )
    verify_script = _step(workflow, "verify", "Install and smoke-test published release")["run"]
    assert 'assert len(payload["urls"]) == 2' in verify_script
    assert "assert len(local) == 2" in verify_script
    assert 'assert local == remote, {"local": local, "remote": remote}' in verify_script
    assert verify_script.index("assert local == remote") < verify_script.index("uv venv")

    for job_name in ("publish", "verify", "github-release"):
        downloads = [
            step
            for step in _steps(workflow, job_name)
            if step.get("uses", "").startswith("actions/download-artifact@")
        ]
        assert downloads
        assert all(
            step.get("with") == {"name": "python-package-distributions", "path": "dist/"}
            for step in downloads
        )


def test_pypi_workflow_does_not_count_uv_gitignore_as_distribution(
    tmp_path: Path,
) -> None:
    workflow = _yaml(".github/workflows/publish-pypi.yml")
    script = _step(workflow, "build", "Validate exact artifacts and metadata")["run"]
    selector = re.search(
        r"mapfile -t artifacts < <\((?P<command>find dist .+?) \| sort\)",
        script,
    )
    assert selector is not None

    dist = tmp_path / "dist"
    dist.mkdir()
    for name in (
        ".gitignore",
        "bundlewalker-0.4.0-py3-none-any.whl",
        "bundlewalker-0.4.0.tar.gz",
    ):
        (dist / name).touch()

    selected = subprocess.run(
        shlex.split(selector.group("command")),
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()

    assert sorted(selected) == [
        "dist/bundlewalker-0.4.0-py3-none-any.whl",
        "dist/bundlewalker-0.4.0.tar.gz",
    ]
    assert "dist/.gitignore" not in selected
    assert 'uv run twine check "${artifacts[@]}"' in script


def test_pypi_verification_runs_after_ordinary_publish_failure_read_only() -> None:
    workflow = _yaml(".github/workflows/publish-pypi.yml")
    verify = workflow["jobs"]["verify"]
    assert verify["needs"] == ["build", "publish"]
    assert verify["if"] == (
        "${{ always() && needs.build.result == 'success' && "
        "(needs.publish.result == 'success' || needs.publish.result == 'failure') }}"
    )
    assert verify["permissions"] == {"contents": "read"}
    assert "id-token" not in verify["permissions"]
    verify_commands = _run_commands(workflow, "verify")
    assert "uv build" not in verify_commands
    assert "gh-action-pypi-publish" not in str(_steps(workflow, "verify"))
    assert "continue-on-error" not in str(verify)


def test_pypi_workflow_validates_current_remote_annotated_tag_twice() -> None:
    workflow = _yaml(".github/workflows/publish-pypi.yml")
    expected_remote_query = (
        'git ls-remote --exit-code --tags origin "refs/tags/${tag}" "refs/tags/${tag}^{}"'
    )

    for job_name, step_name in (
        ("build", "Validate current remote annotated tag"),
        ("github-release", "Revalidate current remote annotated tag"),
    ):
        steps = _steps(workflow, job_name)
        assert steps[1]["name"] == step_name
        script = steps[1]["run"]
        assert expected_remote_query in script
        assert 'refs/tags/${tag}"' in script
        assert 'refs/tags/${tag}^{}"' in script
        assert 'test -n "$tag_oid"' in script
        assert 'test -n "$peeled_oid"' in script
        assert 'test "$peeled_oid" = "$GITHUB_SHA"' in script


def _run_pypi_verification(
    tmp_path: Path, responses: str, *, defect: str | None = None
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the actual verification shell and checksum code without the network or real delays."""
    workflow = _yaml(".github/workflows/publish-pypi.yml")
    script = _step(workflow, "verify", "Install and smoke-test published release")["run"]
    version = "0.12.0"
    dist = tmp_path / "dist"
    dist.mkdir()
    urls: list[dict[str, object]] = []
    for suffix in ("-py3-none-any.whl", ".tar.gz"):
        name = f"bundlewalker-{version}{suffix}"
        data = name.encode()
        (dist / name).write_bytes(b"changed" if defect == "digest" else data)
        urls.append({"filename": name, "digests": {"sha256": hashlib.sha256(data).hexdigest()}})
    if defect == "partial":
        urls.pop()
    if defect == "filename":
        urls[0]["filename"] = "unexpected.whl"
    remote_version = "0.6.0" if defect == "version" else version
    metadata = json.dumps({"info": {"version": remote_version}, "urls": urls})

    # Keep PATH empty of real network clients. Only the inline verifier runs real Python.
    bin_dir = tmp_path / ".pypi-venv" / "bin"
    bin_dir.mkdir(parents=True)
    for name in ("python", "bundlewalker", "bundlewalker-mcp", "bundlewalker-web"):
        command = bin_dir / name
        command.write_text(f"#!/bin/sh\necho {version}\n", encoding="utf-8")
        command.chmod(0o755)
    stubs = r"""
    sleep() { echo "sleep $1" >>events; }
    curl() {
        local status output
        read -r status || exit 1
        echo "json $status" >>events
        [[ "$*" == *"https://pypi.org/pypi/bundlewalker/${version}/json"* ]] || exit 1
        [[ "$status" != timeout ]] || return 28
        if [[ "$*" == *"--fail"* && "$status" != 200 ]]; then return 22; fi
        [[ "$*" == *"--write-out %{http_code}"* ]] || exit 1
        while [[ "$1" != --output ]]; do shift || exit 1; done
        output=$2
        if [[ "$status" == 200 ]]; then echo "$METADATA"; else echo "Not Found"; fi >"$output"
        printf '%s' "$status"
    }
    uv() {
        if [[ "$1" == run ]]; then
            echo verify >>events
            shift 3
            "$PYTHON" "$@"
        elif [[ "$*" == *"https://pypi.org/simple"* ]]; then
            local result
            read -r result || exit 1
            echo "install $result" >>events
            [[ "$result" == ok ]]
        fi
    }
    """
    script = script.replace("${{ needs.build.outputs.version }}", version)
    completed = subprocess.run(
        ["/bin/bash", "-eo", "pipefail", "-c", stubs + script],
        cwd=tmp_path,
        env={
            "PATH": str(tmp_path),
            "PYTHON": sys.executable,
            "RUNNER_TEMP": str(tmp_path),
            "METADATA": "not JSON" if defect == "malformed" else metadata,
        },
        input="\n".join(responses.split()) + "\n",
        capture_output=True,
        text=True,
        timeout=10,
    )
    return completed, (tmp_path / "events").read_text(encoding="utf-8").splitlines()


def test_pypi_does_not_wait_when_the_release_is_available(tmp_path: Path) -> None:
    result, events = _run_pypi_verification(tmp_path, "200 ok")
    assert result.returncode == 0, result.stdout + result.stderr
    assert events == ["json 200", "verify", "install ok"]


def test_pypi_retries_metadata_then_starts_a_fresh_install_budget(tmp_path: Path) -> None:
    result, events = _run_pypi_verification(tmp_path, "404 404 200 missing ok")
    assert result.returncode == 0, result.stdout + result.stderr
    assert events == [
        "json 404",
        "sleep 5",
        "json 404",
        "sleep 10",
        "json 200",
        "verify",
        "install missing",
        "sleep 5",
        "install ok",
    ]


@pytest.mark.parametrize("stage", ["json", "install"])
def test_pypi_propagation_stops_after_six_attempts(tmp_path: Path, stage: str) -> None:
    responses = "404 " * 6 if stage == "json" else "200 " + "missing " * 6
    result, events = _run_pypi_verification(tmp_path, responses)
    assert result.returncode != 0
    assert "::error::" in result.stdout and "6 attempts" in result.stdout
    prefix = [] if stage == "json" else ["json 200", "verify"]
    failure = "json 404" if stage == "json" else "install missing"
    expected = [item for delay in (5, 10, 20, 40, 80) for item in (failure, f"sleep {delay}")]
    assert events == [*prefix, *expected, failure]


@pytest.mark.parametrize("response", ["403", "500", "timeout"])
def test_pypi_fails_immediately_on_non_propagation_errors(tmp_path: Path, response: str) -> None:
    result, events = _run_pypi_verification(tmp_path, response)
    if response == "timeout":
        assert result.returncode == 28
    else:
        assert result.returncode != 0
        assert f"HTTP {response}" in result.stdout
    assert events == [f"json {response}"]


@pytest.mark.parametrize("defect", ["malformed", "version", "partial", "filename", "digest"])
def test_pypi_rejects_bad_metadata_without_retrying(tmp_path: Path, defect: str) -> None:
    result, events = _run_pypi_verification(tmp_path, "404 200", defect=defect)
    assert result.returncode != 0
    assert events == ["json 404", "sleep 5", "json 200", "verify"]


def test_pypi_retries_stay_in_read_only_verification() -> None:
    workflow = _yaml(".github/workflows/publish-pypi.yml")
    verify_script = _step(workflow, "verify", "Install and smoke-test published release")["run"]

    for job in ("build", "publish", "github-release"):
        assert "wait_for_pypi" not in _run_commands(workflow, job)
    assert (
        "if uv pip install --python .pypi-venv/bin/python --no-deps "
        '--default-index https://pypi.org/simple "bundlewalker==${version}"; then' in verify_script
    )
    assert "--max-time 30" in verify_script
    assert "--retry" not in verify_script


def test_pypi_release_runs_after_authoritative_recovery() -> None:
    workflow = _yaml(".github/workflows/publish-pypi.yml")
    release = workflow["jobs"]["github-release"]

    assert release["needs"] == ["build", "verify"]
    assert release["if"] == (
        "${{ always() && needs.build.result == 'success' && needs.verify.result == 'success' }}"
    )
    assert release["permissions"] == {"contents": "write"}
    release_text = str(release)
    assert "pypa/gh-action-pypi-publish@" not in release_text
    assert "uv build" not in release_text


def test_release_recovery_reruns_only_the_original_verification_job() -> None:
    plan = (
        PROJECT_ROOT
        / "docs/superpowers/plans/2026-07-21-bundlewalker-0.4.0rc1-production-release.md"
    ).read_text(encoding="utf-8")
    design = (
        PROJECT_ROOT
        / "docs/superpowers/specs/2026-07-21-bundlewalker-0.4.0rc1-production-release-design.md"
    ).read_text(encoding="utf-8")
    releases = (PROJECT_ROOT / "docs/maintainers/releases.md").read_text(encoding="utf-8")

    for document in (plan, design, releases):
        assert "Re-run failed jobs" not in document
        assert "never rerun a failed publish job" in document.lower()
    for command in (
        'gh run download "$RUN_ID" --name python-package-distributions',
        "https://pypi.org/pypi/bundlewalker/${version}/json",
        'VERIFY_JOB_ID="$(gh run view "$RUN_ID" --json jobs',
        'gh run rerun "$RUN_ID" --job "$VERIFY_JOB_ID"',
    ):
        assert command in plan
    assert "assert local == remote" in plan


def test_release_plan_fails_closed_on_environment_approval_drift() -> None:
    plan = (
        PROJECT_ROOT
        / "docs/superpowers/plans/2026-07-21-bundlewalker-0.4.0rc1-production-release.md"
    ).read_text(encoding="utf-8")

    for assertion in (
        ".protection_rules | map(.type) | sort",
        '["branch_policy", "required_reviewers"]',
        '[.protection_rules[] | select(.type == "required_reviewers")] | length',
        ".prevent_self_review == false",
        "(.reviewers | map({type, login: .reviewer.login})) == "
        '[{"type":"User","login":"HendrikReh"}]',
        ".deployment_branch_policy.protected_branches == false",
        ".deployment_branch_policy.custom_branch_policies == true",
        ".total_count == 1",
        '(.branch_policies[0].name == "v0.4.0*")',
        '(.branch_policies[0].type == "tag")',
    ):
        assert plan.count(assertion) == 2, assertion
    assert plan.count("| jq -e '") >= 4


def test_release_completion_allows_only_exactly_verified_publish_failure() -> None:
    plan = (
        PROJECT_ROOT
        / "docs/superpowers/plans/2026-07-21-bundlewalker-0.4.0rc1-production-release.md"
    ).read_text(encoding="utf-8")
    design = (
        PROJECT_ROOT
        / "docs/superpowers/specs/2026-07-21-bundlewalker-0.4.0rc1-production-release-design.md"
    ).read_text(encoding="utf-8")

    assert 'gh run watch "$RUN_ID" --exit-status' not in plan
    for job_name in (
        "Build and verify exact distributions",
        "Publish exact distributions",
        "Verify production PyPI installation and checksums",
        "Create GitHub release from exact distributions",
    ):
        assert job_name in plan
    for assertion in (
        'test "$BUILD_CONCLUSION" = success',
        'test "$VERIFY_CONCLUSION" = success',
        'test "$RELEASE_CONCLUSION" = success',
        'case "$PUBLISH_CONCLUSION" in',
        "recovered publication warning",
    ):
        assert assertion in plan
    assert "publish may conclude `failure`" in design
    assert "recovered publication warning" in design


def test_release_plan_reaudits_named_jobs_after_verification_rerun() -> None:
    plan = (
        PROJECT_ROOT
        / "docs/superpowers/plans/2026-07-21-bundlewalker-0.4.0rc1-production-release.md"
    ).read_text(encoding="utf-8")

    assert "successful workflow" not in plan.lower()
    recovery_marker = plan.index("If only exact-version installation exhausts")
    rerun_command = 'gh run rerun "$RUN_ID" --job "$VERIFY_JOB_ID"'
    rerun = plan.index(rerun_command, recovery_marker)
    assert recovery_marker < rerun
    independent_verification = plan.index(
        "- [ ] **Step 7: Independently verify production PyPI", rerun
    )
    recovery_audit = plan[rerun + len(rerun_command) : independent_verification]
    watch_command = 'gh run watch "$RUN_ID"'
    run_json_command = (
        'RUN_JSON="$(gh run view "$RUN_ID" --json status,conclusion,headBranch,headSha,url,jobs)"'
    )
    build_extraction = 'BUILD_CONCLUSION="$(job_conclusion "Build and verify exact distributions")"'
    watch = recovery_audit.index(watch_command)
    refreshed_run_json = recovery_audit.index(run_json_command, watch + len(watch_command))
    post_watch_audit = recovery_audit[watch + len(watch_command) :]
    post_refresh_audit = recovery_audit[refreshed_run_json + len(run_json_command) :]
    assert watch < refreshed_run_json
    assert 'gh run watch "$RUN_ID" --exit-status' not in recovery_audit
    assert run_json_command in post_watch_audit
    for assertion in (
        build_extraction,
        'PUBLISH_CONCLUSION="$(job_conclusion "Publish exact distributions")"',
        'VERIFY_CONCLUSION="$(job_conclusion "Verify production PyPI installation and checksums")"',
        'RELEASE_CONCLUSION="$(job_conclusion "Create GitHub release from exact distributions")"',
        'test "$BUILD_CONCLUSION" = success',
        'test "$VERIFY_CONCLUSION" = success',
        'test "$RELEASE_CONCLUSION" = success',
        'case "$PUBLISH_CONCLUSION" in',
        "recovered publication warning",
    ):
        assert assertion in post_refresh_audit


def _rehearsal_version_pattern() -> str:
    """Return the pattern of the harness, which the workflow has to check as well."""
    harness = (PROJECT_ROOT / "scripts/rehearse_production_lifecycle.py").read_text(
        encoding="utf-8"
    )
    pattern = re.search(r'^RELEASE_VERSION = re\.compile\(\s*r"(?P<pattern>[^"]+)"', harness, re.M)
    assert pattern is not None
    return pattern.group("pattern")


def test_production_lifecycle_rehearsal_is_manual_read_only_and_supported_only() -> None:
    workflow = _yaml(".github/workflows/rehearse-production-lifecycle.yml")

    assert workflow["run-name"] == "production-lifecycle-${{ inputs.version }}"
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["env"]["UV_VERSION"] == "0.11.28"
    artifact_version = workflow["env"]["LIFECYCLE_ARTIFACT_VERSION"]
    assert artifact_version == "unvalidated-version"
    assert not re.search(r'[\r\n":<>|*?/\\]', artifact_version)
    assert set(workflow["on"]) == {"workflow_dispatch"}
    version = workflow["on"]["workflow_dispatch"]["inputs"]["version"]
    assert version == {
        "description": "Exact production PyPI release or candidate (X.Y.Z or X.Y.ZrcN)",
        "required": "true",
        "type": "string",
    }

    rehearse = workflow["jobs"]["rehearse"]
    assert "environment" not in rehearse
    assert rehearse["strategy"] == {
        "fail-fast": "false",
        "matrix": {
            "os": ["ubuntu-24.04", "macos-15"],
            "python-version": ["3.13", "3.14"],
        },
    }
    assert rehearse["runs-on"] == "${{ matrix.os }}"
    commands = _run_commands(workflow, "rehearse")
    for required in (
        _rehearsal_version_pattern(),
        "UV_NO_CONFIG=1",
        "unset PYTHONPATH UV_INDEX UV_INDEX_URL UV_EXTRA_INDEX_URL UV_FIND_LINKS UV_CONFIG_FILE",
        "--default-index https://pypi.org/simple",
        '"bundlewalker==${VERSION}"',
        "scripts/rehearse_production_lifecycle.py",
        'cd "$REHEARSAL_ROOT"',
    ):
        assert required in commands
    assert "test.pypi.org" not in commands.lower()
    assert "dist/" not in commands
    assert "uv sync" not in commands

    validate_script = _step(workflow, "rehearse", "Validate exact release version")["run"]
    artifact_version_overwrite = (
        'printf \'LIFECYCLE_ARTIFACT_VERSION=%s\\n\' "$VERSION_INPUT" >> "$GITHUB_ENV"'
    )
    assert artifact_version_overwrite in validate_script
    assert validate_script.index("re.fullmatch") < validate_script.index(artifact_version_overwrite)

    run_script = _step(workflow, "rehearse", "Run production-installed rehearsal")["run"]
    assert "0.12.0|0.12.0rc*)" in run_script
    assert "--check-mcp-transition" in run_script
    assert ' "${transition[@]}"' in run_script
    assert "$${transition[@]}" not in run_script
    activate_installed_commands = 'export PATH="$VENV/bin:$PATH"'
    assert activate_installed_commands in run_script
    assert run_script.index(activate_installed_commands) < run_script.index(
        'cp "$GITHUB_WORKSPACE/scripts/rehearse_production_lifecycle.py"'
    )

    upload = _step(workflow, "rehearse", "Upload lifecycle evidence")
    assert upload["if"] == "always()"
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["retention-days"] == "90"
    artifact_name = upload["with"]["name"]
    assert "${{ inputs.version }}" not in artifact_name
    assert artifact_name == (
        "production-lifecycle-${{ env.LIFECYCLE_ARTIFACT_VERSION }}-"
        "${{ matrix.os }}-py${{ matrix.python-version }}"
    )
    assert (
        artifact_name.replace("${{ env.LIFECYCLE_ARTIFACT_VERSION }}", "0.12.0")
        == "production-lifecycle-0.12.0-${{ matrix.os }}-py${{ matrix.python-version }}"
    )
    _assert_actions_are_sha_pinned(workflow)


def test_production_lifecycle_rehearsal_policy_is_published_without_premature_claims() -> None:
    releases = (PROJECT_ROOT / "docs/maintainers/releases.md").read_text(encoding="utf-8")
    compatibility = (PROJECT_ROOT / "docs/workspace-compatibility.md").read_text(encoding="utf-8")
    changelog = (PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    for required in (
        "gh workflow run rehearse-production-lifecycle.yml --ref master -f version=0.12.0",
        "production-lifecycle-0.12.0-<os>-py<python-version>",
        "rehearse_production_lifecycle.py",
        '--workspace "$REHEARSAL_ROOT/$release"',
        "Ubuntu 24.04",
        "macOS 15",
        "Python 3.13",
        "Python 3.14",
        "does not import BundleWalker from the checkout",
        "workflow implementation is not live rehearsal evidence",
    ):
        assert required in releases
    assert "advance to the next version" in releases
    assert "rerun the same immutable version" in releases
    assert "current format `1`" in compatibility
    assert "real migration rehearsal" in compatibility
    assert "production-installed lifecycle rehearsal workflow" in changelog
    assert "0.4.0rc2 lifecycle rehearsal passed" not in changelog


def test_candidate_qualification_isolated_from_publication() -> None:
    workflow = _yaml(".github/workflows/qualification.yml")
    assert workflow["on"]["push"]["branches"] == ["release/**"]
    assert "workflow_dispatch" in workflow["on"]
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["jobs"]["measure"]["strategy"]["matrix"] == {
        "os": ["ubuntu-24.04", "macos-15"],
        "python": ["3.13", "3.14"],
    }
    assert workflow["jobs"]["qualify"]["if"] == "always()"
    assert "benchmarks.collect" in _run_commands(workflow, "measure")
    assert "scripts.acceptance" in _run_commands(workflow, "qualify")
    assert "benchmarks.qualification" in _run_commands(workflow, "qualify")
    _assert_actions_are_sha_pinned(workflow)
