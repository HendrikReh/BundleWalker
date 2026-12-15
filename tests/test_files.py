# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import errno
import fcntl
import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from bundlewalker.errors import WorkspaceError
from bundlewalker.files import flush_directory, flush_drive, open_directory_below, remove_tree

FLUSHES: list[Callable[[Path], None]] = [flush_directory, flush_drive]


def _fail_for_directories(monkeypatch: pytest.MonkeyPatch, code: int) -> list[int]:
    real_fsync = os.fsync
    refused: list[int] = []

    def fsync(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            refused.append(descriptor)
            raise OSError(code, os.strerror(code))
        real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", fsync)
    return refused


@pytest.mark.parametrize("flush", FLUSHES)
@pytest.mark.parametrize("code", [errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP])
def test_a_volume_that_cannot_flush_a_directory_is_left_alone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flush: Callable[[Path], None],
    code: int,
) -> None:
    refused = _fail_for_directories(monkeypatch, code)

    flush(tmp_path)

    assert refused


@pytest.mark.parametrize("flush", FLUSHES)
def test_a_drive_that_fails_is_reported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flush: Callable[[Path], None],
) -> None:
    _fail_for_directories(monkeypatch, errno.EIO)

    with pytest.raises(OSError, match=os.strerror(errno.EIO)):
        flush(tmp_path)


@pytest.mark.parametrize("flush", FLUSHES)
@pytest.mark.parametrize("fails", [False, True])
def test_no_descriptor_is_left_open(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flush: Callable[[Path], None],
    fails: bool,
) -> None:
    opened: list[int] = []
    real_open = os.open

    def recording_open(path: Path, flags: int) -> int:
        opened.append(real_open(path, flags))
        return opened[-1]

    monkeypatch.setattr(os, "open", recording_open)
    if fails:
        _fail_for_directories(monkeypatch, errno.EIO)
        with pytest.raises(OSError, match=os.strerror(errno.EIO)):
            flush(tmp_path)
    else:
        flush(tmp_path)

    (descriptor,) = opened
    with pytest.raises(OSError, match=os.strerror(errno.EBADF)):
        os.fstat(descriptor)


def test_a_descriptor_of_the_caller_stays_open(tmp_path: Path) -> None:
    descriptor = os.open(tmp_path, os.O_RDONLY)
    try:
        flush_directory(descriptor)
        assert stat.S_ISDIR(os.fstat(descriptor).st_mode)
    finally:
        os.close(descriptor)


@pytest.mark.skipif(not hasattr(fcntl, "F_FULLFSYNC"), reason="only macOS has this request")
@pytest.mark.parametrize("refusal", [None, errno.ENOTSUP, errno.ENOTTY])
def test_the_drive_is_asked_to_write_its_cache_down(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refusal: int | None,
) -> None:
    requests: list[int] = []

    def recording_fcntl(_descriptor: int, request: int) -> int:
        requests.append(request)
        if refusal is not None:
            raise OSError(refusal, os.strerror(refusal))
        return 0

    monkeypatch.setattr(fcntl, "fcntl", recording_fcntl)

    flush_drive(tmp_path)

    assert requests == [getattr(fcntl, "F_FULLFSYNC", None)]


def _lose_accented_names(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Answer as exFAT on macOS does: it lists such a name and cannot remove it by that."""
    refused: list[str] = []

    def losing(original: Callable[..., None]) -> Callable[..., None]:
        def remove(path: str | Path, **kwargs: Any) -> None:
            name = Path(path).name
            if not name.isascii():
                refused.append(name)
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), path)
            original(path, **kwargs)

        return remove

    for name in ("rmdir", "unlink"):
        monkeypatch.setattr(os, name, losing(getattr(os, name)))
    return refused


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "tree"
    for directory in ("plain/nested", "größen/höhen", "empty"):
        (root / directory).mkdir(parents=True)
    for name in ("a.txt", "plain/nested/b.txt", "größen/maß.txt", "größen/höhen/größe.txt"):
        (root / name).write_text(name, encoding="utf-8")
    (root / "plain" / "link").symlink_to(tmp_path, target_is_directory=True)
    return root


@pytest.mark.parametrize("lost_names", [False, True])
def test_a_tree_is_removed_whatever_its_names_are(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    lost_names: bool,
) -> None:
    root = _tree(tmp_path)
    (tmp_path / "outside.txt").write_text("keep", encoding="utf-8")
    refused = _lose_accented_names(monkeypatch) if lost_names else []

    remove_tree(root)

    assert bool(refused) == lost_names
    assert [path.name for path in tmp_path.iterdir()] == ["outside.txt"]


@pytest.mark.skipif(os.geteuid() == 0, reason="the superuser can remove everything")
def test_a_tree_that_cannot_be_removed_is_reported(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    locked = root / "plain" / "nested"
    locked.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            remove_tree(root)
    finally:
        locked.chmod(0o700)

    assert [path for path in root.rglob("*") if path.is_file()] == [locked / "b.txt"]


def test_only_a_directory_is_removed_as_a_tree(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("keep", encoding="utf-8")
    (tmp_path / "directory").mkdir()
    (tmp_path / "directory" / "größe.txt").write_text("keep", encoding="utf-8")
    (tmp_path / "link").symlink_to(tmp_path / "directory", target_is_directory=True)

    remove_tree(tmp_path / "missing")
    with pytest.raises(NotADirectoryError):
        remove_tree(tmp_path / "file")
    with pytest.raises(OSError, match="link"):
        remove_tree(tmp_path / "link")

    assert (tmp_path / "file").read_text(encoding="utf-8") == "keep"
    assert (tmp_path / "link" / "größe.txt").read_text(encoding="utf-8") == "keep"


def _refuse(reason: str) -> WorkspaceError:
    return WorkspaceError(f"the folder {reason}")


def test_a_directory_is_opened_part_by_part_and_closed_again(tmp_path: Path) -> None:
    (tmp_path / "raw" / "old").mkdir(parents=True)
    (tmp_path / "raw" / "old" / "note.md").touch()

    with open_directory_below(tmp_path, ("raw", "old"), _refuse) as descriptor:
        assert os.listdir(descriptor) == ["note.md"]

    with pytest.raises(OSError, match=os.strerror(errno.EBADF)):
        os.fstat(descriptor)


def test_only_the_parts_that_may_be_missing_are_created(tmp_path: Path) -> None:
    (tmp_path / "raw").mkdir()

    with open_directory_below(tmp_path, ("raw", "a", "b"), _refuse, create_from=1):
        assert (tmp_path / "raw" / "a" / "b").is_dir()

    with (
        pytest.raises(WorkspaceError, match=r"could not be opened: wiki: No such file"),
        open_directory_below(tmp_path, ("wiki", "a"), _refuse, create_from=1),
    ):
        pass
    assert not (tmp_path / "wiki").exists()


@pytest.mark.parametrize("kind", ["link", "file"])
def test_a_link_or_a_file_in_the_place_of_a_directory_is_named(tmp_path: Path, kind: str) -> None:
    (tmp_path / "elsewhere").mkdir()
    if kind == "link":
        (tmp_path / "raw").symlink_to("elsewhere")
    else:
        (tmp_path / "raw").touch()

    with (
        pytest.raises(WorkspaceError) as raised,
        open_directory_below(tmp_path, ("raw",), _refuse),
    ):
        pass

    assert str(raised.value) == "the folder contains a symlink or non-directory: raw"


def test_a_full_disk_is_not_called_a_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_arguments: object, **_options: object) -> None:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(os, "mkdir", fail)

    with (
        pytest.raises(WorkspaceError) as raised,
        open_directory_below(tmp_path, ("raw", "a"), _refuse, create_from=0),
    ):
        pass

    assert str(raised.value) == ("the folder could not be opened: raw: No space left on device")


def test_an_error_in_the_block_is_not_one_of_the_directory(tmp_path: Path) -> None:
    with pytest.raises(PermissionError), open_directory_below(tmp_path, (), _refuse):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
