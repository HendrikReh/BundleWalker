# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""A backup or a restore that fails or ends at any step leaves no half of a result.

The tests let each step that touches the file system fail once, and end the process before
each of them. The requested path must then hold what it held before, or the complete result.
"""

from __future__ import annotations

import errno
import os
import resource
from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import pytest

from bundlewalker.backups import (
    create_workspace_backup,
    restore_workspace_backup,
    verify_backup_archive,
)
from bundlewalker.errors import BackupError, BackupVerificationError, RestoreTargetError
from bundlewalker.workspace import Workspace, initialize_workspace

NOW = datetime(2026, 7, 18, 12, 0, tzinfo=UTC)
# The steps that create, flush or move something. The steps of a cleanup are not among them:
# a cleanup that fails as well may leave its staging behind.
_STEPS = ("fsync", "link", "mkdir", "open", "rename", "replace")
_LEFTOVERS = ".bundlewalker-*"

type Failure = Literal["error", "end"]


class _SimulatedEnd(BaseException):
    """Stands in for a process death; deliberately not an Exception."""


class _Steps:
    """Let the step with one number fail, or end the process before it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.trace: list[str] = []
        self._failure: Failure = "error"
        self._fail_at: int | None = None
        self._armed = False
        self._dead = False
        for name in _STEPS:
            monkeypatch.setattr(os, name, self._wrap(name, getattr(os, name)))
        for name in ("rmdir", "unlink"):
            monkeypatch.setattr(os, name, self._unless_dead(getattr(os, name)))

    def _wrap(self, name: str, original: Callable[..., Any]) -> Callable[..., Any]:
        def step(*args: Any, **kwargs: Any) -> Any:
            if self._dead:
                raise _SimulatedEnd
            if self._armed:
                self.trace.append(name)
                if len(self.trace) == self._fail_at:
                    if self._failure == "end":
                        self._dead = True
                        raise _SimulatedEnd
                    raise OSError(errno.EIO, os.strerror(errno.EIO))
            return original(*args, **kwargs)

        return step

    def _unless_dead(self, original: Callable[..., Any]) -> Callable[..., Any]:
        def step(*args: Any, **kwargs: Any) -> Any:
            if self._dead:
                raise _SimulatedEnd
            return original(*args, **kwargs)

        return step

    @contextmanager
    def failing(self, failure: Failure, at: int | None) -> Generator[None]:
        self.trace = []
        self._failure = failure
        self._fail_at = at
        self._armed = True
        try:
            yield
        finally:
            self._armed = False
            self._dead = False


def _remove_hard_links(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer as a volume does that has none, such as exFAT."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))

    monkeypatch.setattr(os, "link", refuse)


def _workspace(tmp_path: Path) -> Workspace:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    (workspace.raw_dir / "source.txt").write_bytes(b"exact\r\nbytes\x00\xff" * 500)
    (workspace.raw_dir / "empty.txt").touch()
    (workspace.wiki_dir / "topics" / "nested").mkdir()
    return workspace


def _managed_tree(root: Path) -> dict[str, bytes | None]:
    """Return every path below a root, with the content of each file, without private state."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in sorted(root.rglob("*"))
        if path.relative_to(root).parts[0] != ".bundlewalker"
    }


def _open_descriptors() -> set[str]:
    return set(os.listdir("/dev/fd"))


@contextmanager
def _file_size_limit(size: int) -> Generator[None]:
    """Make every write past this size fail, in the middle of the write that crosses it."""
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (size, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


@pytest.mark.parametrize("target_exists", [False, True])
@pytest.mark.parametrize("failure", ["error", "end"])
def test_a_restore_that_stops_at_any_step_leaves_no_part_of_a_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: Failure,
    target_exists: bool,
) -> None:
    workspace = _workspace(tmp_path)
    archive = tmp_path / "knowledge.zip"
    create_workspace_backup(workspace, archive)
    archived = archive.read_bytes()
    expected = _managed_tree(workspace.root)
    steps = _Steps(monkeypatch)

    def attempt(directory: Path, at: int | None) -> bool:
        """Restore into an empty directory, and return whether that came to its end."""
        directory.mkdir()
        target = directory / "restored"
        if target_exists:
            target.mkdir(mode=0o750)
        descriptors = _open_descriptors()
        try:
            with steps.failing(failure, at):
                restore_workspace_backup(archive, target)
        except (BackupError, BackupVerificationError, RestoreTargetError):
            assert failure == "error"
            assert not list(directory.glob(_LEFTOVERS)), f"step {at} left its staging behind"
            assert [path.name for path in directory.iterdir()] == ["restored"] * target_exists
        except _SimulatedEnd:
            assert failure == "end"
        else:
            assert _managed_tree(target) == expected
            assert [path.name for path in directory.iterdir()] == ["restored"]
            assert _open_descriptors() == descriptors
            return True
        if failure == "error":
            assert _open_descriptors() == descriptors
        if target.exists() and any(target.iterdir()):
            assert _managed_tree(target) == expected, f"step {at} left a part of the workspace"
        else:
            assert target.exists() == target_exists
        # Whatever is left is none of BundleWalker's business: the same restore works again.
        for leftover in directory.glob(_LEFTOVERS):
            assert leftover.is_dir()
        if not target.exists() or not any(target.iterdir()):
            restore_workspace_backup(archive, target)
        assert _managed_tree(target) == expected
        return False

    assert attempt(tmp_path / "undisturbed", None)
    trace = list(steps.trace)
    assert {"mkdir", "open", "fsync", "rename"} <= set(trace)
    stopped = [not attempt(tmp_path / f"{at}", at) for at in range(1, len(trace) + 1)]

    assert all(stopped)
    assert archive.read_bytes() == archived
    assert _managed_tree(workspace.root) == expected


@pytest.mark.parametrize("hard_links", [True, False])
@pytest.mark.parametrize("failure", ["error", "end"])
def test_a_backup_that_stops_at_any_step_leaves_no_part_of_an_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: Failure,
    hard_links: bool,
) -> None:
    workspace = _workspace(tmp_path)
    before = _managed_tree(workspace.root)
    if not hard_links:
        _remove_hard_links(monkeypatch)
    steps = _Steps(monkeypatch)
    expected = create_workspace_backup(
        workspace, tmp_path / "expected.zip", clock=lambda: NOW
    ).archive_sha256

    def attempt(directory: Path, at: int | None) -> bool:
        directory.mkdir()
        output = directory / "knowledge.zip"
        try:
            with steps.failing(failure, at):
                create_workspace_backup(workspace, output, clock=lambda: NOW)
        except _SimulatedEnd:
            assert failure == "end"
        except Exception:
            assert failure == "error"
            assert list(directory.iterdir()) == [], f"step {at} left something behind"
        else:
            assert [path.name for path in directory.iterdir()] == ["knowledge.zip"]
            assert verify_backup_archive(output).archive_sha256 == expected
            return True
        if not hard_links and output.exists() and not output.stat().st_size:
            # The one thing that can be left behind: the name was taken, the archive not moved.
            assert (failure, steps.trace[-1]) == ("end", "replace")
            output.unlink()
        if output.exists():
            assert verify_backup_archive(output).archive_sha256 == expected
        else:
            create_workspace_backup(workspace, output, clock=lambda: NOW)
            assert verify_backup_archive(output).archive_sha256 == expected
        return False

    assert attempt(tmp_path / "undisturbed", None)
    trace = list(steps.trace)
    assert {"open", "fsync", "link"} <= set(trace)
    assert ("replace" in trace) == (not hard_links)
    stopped = [not attempt(tmp_path / f"{at}", at) for at in range(1, len(trace) + 1)]

    assert all(stopped)
    assert _managed_tree(workspace.root) == before


def test_a_write_that_fails_halfway_ends_a_restore_without_a_trace(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    archive = tmp_path / "knowledge.zip"
    create_workspace_backup(workspace, archive)
    target = tmp_path / "restored"

    with (
        _file_size_limit(1_000),
        pytest.raises(BackupError, match=os.strerror(errno.EFBIG)),
    ):
        restore_workspace_backup(archive, target)

    assert not target.exists()
    assert not list(tmp_path.glob(_LEFTOVERS))


def test_a_write_that_fails_halfway_ends_a_backup_without_a_trace(tmp_path: Path) -> None:
    workspace = _workspace(tmp_path)
    output = tmp_path / "knowledge.zip"

    with (
        _file_size_limit(1_000),
        pytest.raises(BackupError, match=os.strerror(errno.EFBIG)),
    ):
        create_workspace_backup(workspace, output)

    assert not output.exists()
    assert not list(tmp_path.glob(_LEFTOVERS))
