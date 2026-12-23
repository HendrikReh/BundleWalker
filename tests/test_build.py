# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""From which commit a program was built: what the build writes down and what is read later."""

import runpy
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from bundlewalker import build

PROJECT = Path(__file__).parents[1]
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _git(directory: Path, *arguments: str) -> str:
    return subprocess.run(
        (
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *arguments,
        ),
        cwd=directory,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    package = root / "src" / "bundlewalker"
    package.mkdir(parents=True)
    (package / "module.py").write_text("ONE = 1\n", encoding="utf-8")
    _git(root, "init", "--quiet")
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "--message", "First")
    # A tag must not take the place of the commit.
    _git(root, "tag", "--annotate", "v1.0.0", "--message", "Release")
    return root


def test_a_checkout_gives_the_full_commit(checkout: Path) -> None:
    head = _git(checkout, "rev-parse", "HEAD")

    assert build.describe_checkout(checkout) == head
    assert build.read_commit(checkout / "src" / "bundlewalker") == build.Commit(head, False)


def test_changed_tracked_files_are_told_and_untracked_ones_are_not(checkout: Path) -> None:
    head = _git(checkout, "rev-parse", "HEAD")
    package = checkout / "src" / "bundlewalker"
    (checkout / "notes.txt").write_text("untracked\n", encoding="utf-8")
    assert build.read_commit(package) == build.Commit(head, False)

    (package / "module.py").write_text("ONE = 2\n", encoding="utf-8")

    assert build.read_commit(package) == build.Commit(head, True)


def test_git_variables_of_the_caller_do_not_lead_to_another_repository(
    checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = _git(checkout, "rev-parse", "HEAD")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))

    assert build.describe_checkout(checkout) == head


def test_a_folder_inside_a_foreign_repository_has_no_commit(checkout: Path) -> None:
    unpacked = checkout / "vendor" / "bundlewalker-1.0.0"
    package = unpacked / "src" / "bundlewalker"
    package.mkdir(parents=True)

    assert build.describe_checkout(unpacked) is None
    assert build.read_commit(package) is None


def test_an_installed_package_never_asks_the_repository_around_it(checkout: Path) -> None:
    # As in a virtual environment whose third folder up happens to be a repository.
    package = checkout / "site-packages" / "bundlewalker"
    package.mkdir(parents=True)

    assert build.read_commit(package) is None


def test_the_commit_of_the_build_comes_before_that_of_a_checkout(checkout: Path) -> None:
    package = checkout / "src" / "bundlewalker"

    (package / build.COMMIT_FILE).write_text(f"{COMMIT}\n", encoding="utf-8")
    assert build.read_commit(package) == build.Commit(COMMIT, False)
    (package / build.COMMIT_FILE).write_text(f"{COMMIT}-dirty\n", encoding="utf-8")
    assert build.read_commit(package) == build.Commit(COMMIT, True)


@pytest.mark.parametrize(
    "content", [b"", b"v1.0.0\n", COMMIT[:12].encode(), b"\xff\xfe", f"{COMMIT}\nmore\n".encode()]
)
def test_a_damaged_record_counts_as_no_record(tmp_path: Path, content: bytes) -> None:
    (tmp_path / build.COMMIT_FILE).write_bytes(content)

    assert build.read_commit(tmp_path) is None


def test_a_missing_git_is_no_failure(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "")

    assert build.describe_checkout(checkout) is None


class _HookInterface:
    """As much of Hatch's interface as the hook uses. Tests run without Hatch."""

    def __init__(self, root: Path, target_name: str) -> None:
        self.root = str(root)
        self.target_name = target_name


def _run_hook(
    monkeypatch: pytest.MonkeyPatch, root: Path, target: str, version: str
) -> dict[str, str]:
    """Return what the hook adds to a package: the content by its place in the package."""
    name = ""
    for part in ("hatchling", "builders", "hooks", "plugin", "interface"):
        name = f"{name}.{part}".lstrip(".")
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    monkeypatch.setattr(sys.modules[name], "BuildHookInterface", _HookInterface, raising=False)
    # The hook runs the module of the checkout that it packs.
    module = root / "src" / "bundlewalker" / "build.py"
    module.write_text(Path(build.__file__).read_text(encoding="utf-8"), encoding="utf-8")
    hook: Any = runpy.run_path(str(PROJECT / "hatch_build.py"))["CommitHook"](root, target)
    data: dict[str, Any] = {"force_include": {}}
    hook.initialize(version, data)
    added = {
        place: Path(source).read_text(encoding="utf-8")
        for source, place in data["force_include"].items()
    }
    hook.finalize(version, data, "")
    assert not any(Path(source).exists() for source in data["force_include"])
    return added


@pytest.mark.parametrize(
    ("target", "place"),
    [
        ("sdist", "src/bundlewalker/_commit.txt"),
        ("wheel", "bundlewalker/_commit.txt"),
    ],
)
def test_the_build_writes_the_commit_into_both_packages(
    checkout: Path, monkeypatch: pytest.MonkeyPatch, target: str, place: str
) -> None:
    head = _git(checkout, "rev-parse", "HEAD")

    assert _run_hook(monkeypatch, checkout, target, "standard") == {place: f"{head}\n"}


def test_an_editable_installation_gets_no_record(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _run_hook(monkeypatch, checkout, "wheel", "editable") == {}


def test_a_build_outside_a_checkout_adds_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "src" / "bundlewalker").mkdir(parents=True)

    assert _run_hook(monkeypatch, tmp_path, "wheel", "standard") == {}
