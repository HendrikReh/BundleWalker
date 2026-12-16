# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import errno
import fcntl
import hashlib
import io
import json
import os
import random
import re
import shutil
import stat
import struct
import sys
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import IO, Any, Literal, cast

import pytest

from bundlewalker.backups import (
    ARCHIVE_FORMAT,
    ARCHIVE_SCHEMA_VERSION,
    MANIFEST_NAME,
    MAX_BACKUP_ENTRIES,
    MAX_MANIFEST_BYTES,
    PAYLOAD_PREFIX,
    BackupManifest,
    RestoredWorkspace,
    VerifiedBackup,
    create_quiescent_backup,
    create_workspace_backup,
    restore_workspace_backup,
    verify_backup_archive,
    zip_directory,
)
from bundlewalker.backups import create as backup_create
from bundlewalker.backups import manifest as backup_manifest
from bundlewalker.backups import restore as backup_restore
from bundlewalker.changes import ChangeValidationContext
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    ConceptType,
    DraftConcept,
    ReviewKind,
    ReviewStatus,
)
from bundlewalker.errors import (
    BackupError,
    BackupVerificationError,
    RestoreTargetError,
    ReviewPendingError,
)
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import (
    PreparedTransaction,
    discard_pending_review,
    get_pending_review,
    prepare_transaction,
    quiescent_workspace,
)
from bundlewalker.workspace import (
    DEFAULT_CONFIG_TEXT,
    MAX_WORKSPACE_CONFIG_BYTES,
    Workspace,
    discover_workspace,
    initialize_workspace,
    load_raw_source,
)

CREATED_AT = datetime(2026, 7, 18, 12, 0, tzinfo=UTC)


def _prepared_review(tmp_path: Path) -> PreparedTransaction:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    source_path = tmp_path / "Source Notes.txt"
    source_path.write_bytes(b"first line\r\nsecond line\n")
    source = load_raw_source(source_path, workspace)
    draft = DraftConcept(
        operation=ChangeOperation.CREATE,
        path=source.concept_id,
        type=ConceptType.SOURCE,
        title="Source notes",
        description="Knowledge about Source notes.",
        tags=["test"],
        body="# Source notes\n\nA grounded claim [1].\n",
        citations=[
            Citation(
                number=1,
                concept_id=source.concept_id,
                start_line=1,
                end_line=2,
            )
        ],
        base_digest=None,
    )
    change_set = ChangeSet(
        summary="Integrated source notes.",
        source_sha256=source.sha256,
        drafts=[draft],
    )
    context = ChangeValidationContext(
        mode="ingest",
        repository=OkfRepository(workspace.wiki_dir),
        readable_concepts=frozenset(),
        source=source,
    )
    return prepare_transaction(
        workspace,
        change_set,
        context,
        source,
        CREATED_AT,
        kind=ReviewKind.INGESTION,
    )


def _managed_tree_bytes(workspace: Workspace) -> dict[str, bytes]:
    roots = (
        workspace.root / "bundlewalker.toml",
        workspace.conventions_file,
        workspace.raw_dir,
        workspace.wiki_dir,
    )
    files: dict[str, bytes] = {}
    for root in roots:
        candidates = (root,) if root.is_file() else tuple(sorted(root.rglob("*")))
        for candidate in candidates:
            if candidate.is_file() and not candidate.is_symlink():
                files[candidate.relative_to(workspace.root).as_posix()] = candidate.read_bytes()
    return files


def test_restore_publishes_verified_bytes_to_absent_target(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "source", occurred_at=CREATED_AT)
    archive = tmp_path / "source.zip"
    backup = create_workspace_backup(workspace, archive)
    target = tmp_path / "restored"

    restored = restore_workspace_backup(archive, target)

    assert isinstance(restored, RestoredWorkspace)
    assert restored.workspace.root == target.resolve()
    assert restored.backup.archive_path == backup.archive_path
    assert restored.backup.archive_sha256 == backup.archive_sha256
    assert _managed_tree_bytes(restored.workspace) == _managed_tree_bytes(workspace)
    assert discover_workspace(target) == restored.workspace


def test_restore_replaces_only_an_existing_empty_directory(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "source", occurred_at=CREATED_AT)
    archive = tmp_path / "source.zip"
    create_workspace_backup(workspace, archive)
    target = tmp_path / "empty"
    target.mkdir()

    restored = restore_workspace_backup(archive, target)

    assert restored.workspace.root == target.resolve()
    assert (target / "bundlewalker.toml").is_file()


def test_restore_follows_links_on_the_way_to_the_target(tmp_path: Path) -> None:
    """Such as ``/tmp``, which is a link on macOS."""
    archive = tmp_path / "source.zip"
    _write_archive(archive)
    directory = tmp_path / "directory"
    directory.mkdir()
    (tmp_path / "link").symlink_to(directory, target_is_directory=True)

    restored = restore_workspace_backup(archive, tmp_path / "link" / "restored")

    assert restored.workspace.root == directory / "restored"
    assert discover_workspace(directory / "restored") == restored.workspace
    assert [path.name for path in directory.iterdir()] == ["restored"]


def _occupy(target: Path, kind: str) -> None:
    """Put something at a target that a restore must not replace."""
    if kind == "file":
        target.write_text("keep", encoding="utf-8")
    elif kind == "link":
        outside = target.with_name("outside")
        outside.mkdir()
        target.symlink_to(outside, target_is_directory=True)
    elif kind == "pipe":
        os.mkfifo(target)
    else:
        target.mkdir(exist_ok=True)
        (target / "keep.txt").write_text("keep", encoding="utf-8")


def _assert_still_occupied(target: Path, kind: str) -> None:
    if kind == "file":
        assert target.read_text(encoding="utf-8") == "keep"
    elif kind == "link":
        assert target.is_symlink()
        assert list(target.with_name("outside").iterdir()) == []
    elif kind == "pipe":
        assert stat.S_ISFIFO(target.lstat().st_mode)
    else:
        assert [path.name for path in target.iterdir()] == ["keep.txt"]


def _assert_no_restore_temporary(target: Path) -> None:
    assert not list(target.parent.glob(".bundlewalker-restore-*"))


@pytest.mark.parametrize("kind", ["file", "link", "pipe", "filled directory"])
def test_restore_refuses_a_target_that_is_taken(tmp_path: Path, kind: str) -> None:
    archive = tmp_path / "source.zip"
    _write_archive(archive)
    target = tmp_path / "target"
    _occupy(target, kind)

    with pytest.raises(RestoreTargetError, match="must be a new or empty directory"):
        restore_workspace_backup(archive, target)

    _assert_still_occupied(target, kind)
    _assert_no_restore_temporary(target)


@pytest.mark.parametrize("kind", ["file", "link", "pipe", "filled directory"])
def test_restore_keeps_what_appears_at_the_target_meanwhile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    archive = tmp_path / "source.zip"
    _write_archive(archive)
    target = tmp_path / "target"
    original_rename = os.rename

    def rename_too_late(source: Path, destination: Path) -> None:
        _occupy(target, kind)
        original_rename(source, destination)

    monkeypatch.setattr(os, "rename", rename_too_late)

    with pytest.raises(RestoreTargetError, match="was taken"):
        restore_workspace_backup(archive, target)

    _assert_still_occupied(target, kind)
    _assert_no_restore_temporary(target)


def test_restore_needs_the_directory_that_the_target_is_to_be_in(tmp_path: Path) -> None:
    archive = tmp_path / "source.zip"
    _write_archive(archive)

    with pytest.raises(RestoreTargetError, match="parent"):
        restore_workspace_backup(archive, tmp_path / "missing" / "target")

    assert not (tmp_path / "missing").exists()


def test_a_restore_that_cannot_be_published_leaves_an_empty_target_as_it_was(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "source.zip"
    _write_archive(archive)
    target = tmp_path / "target"
    target.mkdir()
    target.chmod(0o750)
    before = target.stat()

    def fail_rename(_source: Path, _destination: Path) -> None:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    monkeypatch.setattr(os, "rename", fail_rename)

    with pytest.raises(BackupError, match=os.strerror(errno.EIO)):
        restore_workspace_backup(archive, target)

    after = target.stat()
    assert (after.st_ino, after.st_mode) == (before.st_ino, before.st_mode)
    assert list(target.iterdir()) == []
    _assert_no_restore_temporary(target)


def _once_verified(monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]) -> None:
    """Do something after a restore has verified its archive and before it writes anything."""
    original = cast("Callable[..., str]", backup_restore.mkdtemp)

    def act_and_make_staging(*args: Any, **kwargs: Any) -> str:
        action()
        return original(*args, **kwargs)

    monkeypatch.setattr(backup_restore, "mkdtemp", act_and_make_staging)


def _once_staged(monkeypatch: pytest.MonkeyPatch, action: Callable[[Path], object]) -> None:
    """Do something after a restore has written the workspace and before it reads it back."""
    original = backup_restore.flush_directory

    def flush_and_act(directory: Path) -> None:
        original(directory)
        if directory.name.startswith(".bundlewalker-restore-"):
            action(directory)

    monkeypatch.setattr(backup_restore, "flush_directory", flush_and_act)


def test_restore_keeps_to_the_archive_that_it_opened(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "source.zip"
    replacement = tmp_path / "replacement.zip"
    _write_archive(archive)
    _write_archive(
        replacement,
        payload={**_valid_payload(), "conventions.md": b"# Replaced\n"},
        manifest_updates={"bundlewalker_version": "replacement"},
    )
    verified = verify_backup_archive(archive)
    target = tmp_path / "target"
    _once_verified(monkeypatch, lambda: os.replace(replacement, archive))

    restored = restore_workspace_backup(archive, target)

    assert restored.backup == verified
    assert _managed_tree_bytes(restored.workspace) == _valid_payload()


@pytest.mark.parametrize("change", ["other content", "cut short"])
def test_restore_refuses_an_archive_that_is_changed_after_its_verification(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    archive = tmp_path / "source.zip"
    # Larger than what a buffer may still hold from the verification.
    _write_archive(
        archive,
        payload={**_valid_payload(), "raw/large.bin": random.Random(0).randbytes(4_000_000)},
    )
    target = tmp_path / "target"

    def change_archive() -> None:
        size = archive.stat().st_size
        with archive.open("r+b") as file:
            if change == "cut short":
                file.truncate(size // 2)
            else:
                file.seek(size // 2)
                file.write(bytes(1_000))

    _once_verified(monkeypatch, change_archive)

    with pytest.raises(BackupVerificationError, match="changed during the restore"):
        restore_workspace_backup(archive, target)

    assert not target.exists()
    _assert_no_restore_temporary(target)


def test_restore_compares_each_file_with_the_manifest_while_it_writes_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "source.zip"
    _write_archive(archive)
    target = tmp_path / "target"
    size = len(_valid_payload()["conventions.md"])
    _once_verified(
        monkeypatch,
        lambda: _patch_member_stream(monkeypatch, "workspace/conventions.md", b"x" * size),
    )

    with pytest.raises(BackupVerificationError, match="identity mismatch: conventions"):
        restore_workspace_backup(archive, target)

    assert not target.exists()
    _assert_no_restore_temporary(target)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (OSError(errno.EIO, "the drive failed"), BackupError),
        (RuntimeError("the library gave up"), BackupVerificationError),
        (zipfile.BadZipFile("wrong checksum"), BackupVerificationError),
    ],
    ids=["drive", "library", "checksum"],
)
def test_restore_reports_an_archive_that_it_cannot_read_to_its_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    expected: type[BackupError],
) -> None:
    archive = tmp_path / "source.zip"
    _write_archive(archive)
    target = tmp_path / "target"

    def fail_open(*_args: object, **_kwargs: object) -> None:
        raise error

    _once_verified(monkeypatch, lambda: monkeypatch.setattr(zipfile.ZipFile, "open", fail_open))

    with pytest.raises(BackupError) as raised:
        restore_workspace_backup(archive, target)

    assert type(raised.value) is expected
    assert raised.value.__cause__ is error
    assert not target.exists()
    _assert_no_restore_temporary(target)


def _change_staged(root: Path, change: str) -> None:
    if change == "another content":
        (root / "wiki" / "index.md").write_bytes(b"# Changed\n")
    elif change == "no file":
        (root / "wiki" / "index.md").unlink()
    else:
        (root / "wiki" / "topics").rmdir()


@pytest.mark.parametrize(
    ("change", "path"),
    [
        ("another content", "wiki/index.md"),
        ("no file", "wiki/index.md"),
        ("no directory", "wiki/topics"),
    ],
)
def test_restore_reads_the_whole_workspace_back_before_it_publishes_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    path: str,
) -> None:
    archive = tmp_path / "source.zip"
    _write_archive(archive)
    target = tmp_path / "target"
    _once_staged(monkeypatch, lambda root: _change_staged(root, change))

    with pytest.raises(BackupError, match=re.escape(path)):
        restore_workspace_backup(archive, target)

    assert not target.exists()
    _assert_no_restore_temporary(target)


def test_restore_refuses_names_that_the_target_cannot_tell_apart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As a volume that ignores case cannot: ``A.md`` is there as soon as ``a.md`` is."""
    archive = tmp_path / "source.zip"
    _write_archive(
        archive,
        payload={**_valid_payload(), "wiki/topics/A.md": b"# A\n", "wiki/topics/a.md": b"# a\n"},
    )
    target = tmp_path / "target"
    original_open = os.open
    names: set[str] = set()

    def open_ignoring_case(path: Path, flags: int, *args: Any, **kwargs: Any) -> int:
        if flags & os.O_CREAT:
            if (folded := str(path).casefold()) in names:
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(path))
            names.add(folded)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", open_ignoring_case)

    with pytest.raises(BackupError, match=r"cannot tell another entry .*: wiki/topics/a\.md$"):
        restore_workspace_backup(archive, target)

    assert not target.exists()
    _assert_no_restore_temporary(target)


def _add_companions(monkeypatch: pytest.MonkeyPatch) -> None:
    """Write as macOS does on a volume such as exFAT: ``._NAME`` beside each new ``NAME``."""
    original_mkdir = os.mkdir
    original_open = os.open

    def accompany(path: Path) -> None:
        if not path.name.startswith("._"):
            path.with_name(f"._{path.name}").write_bytes(b"written by the system")

    def mkdir(path: Path, *args: Any, **kwargs: Any) -> None:
        original_mkdir(path, *args, **kwargs)
        accompany(Path(path))

    def open_file(path: Path, flags: int, *args: Any, **kwargs: Any) -> int:
        descriptor = original_open(path, flags, *args, **kwargs)
        if flags & os.O_EXCL:
            accompany(Path(path))
        return descriptor

    monkeypatch.setattr(os, "mkdir", mkdir)
    monkeypatch.setattr(os, "open", open_file)


def test_restore_leaves_the_files_of_the_operating_system_to_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A backup of a workspace on exFAT holds such files, and a restore there meets new ones."""
    archive = tmp_path / "source.zip"
    own_files = {**_valid_payload(), "raw/notes.txt": b"notes\n"}
    of_the_system = {"raw/._notes.txt": b"archived", "wiki/._topics": b"archived"}
    _write_archive(archive, payload={**own_files, **of_the_system})
    _add_companions(monkeypatch)

    restored = restore_workspace_backup(archive, tmp_path / "target")

    files = _managed_tree_bytes(restored.workspace)
    assert {path: files[path] for path in own_files} == own_files
    assert all(Path(path).name.startswith("._") for path in files.keys() - own_files.keys())
    _assert_no_restore_temporary(tmp_path / "target")


def test_restore_brings_the_files_of_the_operating_system_back(tmp_path: Path) -> None:
    archive = tmp_path / "source.zip"
    payload = {**_valid_payload(), "raw/.DS_Store": b"view", "raw/._notes.txt": b"tags"}
    _write_archive(archive, payload=payload)

    restored = restore_workspace_backup(archive, tmp_path / "target")

    assert _managed_tree_bytes(restored.workspace) == payload


def test_restore_verifies_before_it_touches_the_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "invalid.zip"
    archive.write_bytes(b"not a ZIP")
    target = tmp_path / "target"
    target.mkdir()
    before = target.stat().st_ino
    staged: list[None] = []
    _once_verified(monkeypatch, lambda: staged.append(None))

    with pytest.raises(BackupVerificationError):
        restore_workspace_backup(archive, target)

    assert staged == []
    assert target.stat().st_ino == before
    assert list(target.iterdir()) == []


def test_restore_refuses_insufficient_space_before_creating_staging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "source", occurred_at=CREATED_AT)
    archive = tmp_path / "source.zip"
    create_workspace_backup(workspace, archive)
    target = tmp_path / "target"

    def report_no_space(_path: Path) -> SimpleNamespace:
        return SimpleNamespace(free=0)

    monkeypatch.setattr(shutil, "disk_usage", report_no_space)

    with pytest.raises(BackupError, match="insufficient free space"):
        restore_workspace_backup(archive, target)

    assert not target.exists()
    _assert_no_restore_temporary(target)


def test_restore_creates_private_files_and_directories(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "source", occurred_at=CREATED_AT)
    archive = tmp_path / "source.zip"
    create_workspace_backup(workspace, archive)
    target = tmp_path / "target"

    restored = restore_workspace_backup(archive, target)

    assert stat.S_IMODE(restored.workspace.root.stat().st_mode) & 0o077 == 0
    for path in restored.workspace.root.rglob("*"):
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0


def test_restore_fails_when_a_directory_cannot_be_flushed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "source", occurred_at=CREATED_AT)
    archive = tmp_path / "source.zip"
    create_workspace_backup(workspace, archive)
    target = tmp_path / "target"
    original_fsync = os.fsync

    def fail_directory_fsync(descriptor: int) -> None:
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError(errno.EIO, "injected directory fsync failure")
        original_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", fail_directory_fsync)

    with pytest.raises(BackupError):
        restore_workspace_backup(archive, target)

    assert not target.exists()
    _assert_no_restore_temporary(target)


@pytest.mark.parametrize(
    "target", ["~bundlewalker-user-that-does-not-exist/target", "/tmp/target\0invalid"]
)
def test_restore_refuses_a_target_that_is_no_path(tmp_path: Path, target: str) -> None:
    with pytest.raises(RestoreTargetError):
        restore_workspace_backup(tmp_path / "unused.zip", Path(target))


def test_restore_accepts_a_manifest_at_the_component_depth_limit(tmp_path: Path) -> None:
    archive = tmp_path / "depth-limit.zip"
    deep_path = _write_depth_archive(archive, component_depth=128)
    target = tmp_path / "target"

    verified = verify_backup_archive(archive)
    restored = restore_workspace_backup(archive, target)

    assert any(record.path == deep_path for record in verified.manifest.files)
    assert (restored.workspace.root / deep_path).read_bytes() == b"deep"


def test_verify_rejects_a_manifest_over_the_component_depth_limit(tmp_path: Path) -> None:
    archive = tmp_path / "over-depth.zip"
    _write_depth_archive(archive, component_depth=129)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)


def test_restore_removes_the_deepest_staging_without_recursion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "depth-cleanup.zip"
    _write_depth_archive(archive, component_depth=128)
    target = tmp_path / "target"
    original_recursion_limit = sys.getrecursionlimit()

    def fail_under_a_low_recursion_limit(_root: Path) -> None:
        sys.setrecursionlimit(80)
        raise BackupVerificationError("the first error")

    _once_staged(monkeypatch, fail_under_a_low_recursion_limit)

    try:
        with pytest.raises(BackupVerificationError, match="the first error"):
            restore_workspace_backup(archive, target)
    finally:
        sys.setrecursionlimit(original_recursion_limit)

    assert not target.exists()
    _assert_no_restore_temporary(target)


WIKI_DIRECTORIES = ("wiki", "wiki/entities", "wiki/sources", "wiki/syntheses", "wiki/topics")


def _valid_payload() -> dict[str, bytes]:
    return {
        "bundlewalker.toml": DEFAULT_CONFIG_TEXT.encode(),
        "conventions.md": b"# Conventions\n",
        "wiki/index.md": b"# Index\n",
        "wiki/log.md": b"# Log\n",
        "wiki/sources/index.md": b"# Sources\n",
        "wiki/topics/index.md": b"# Topics\n",
        "wiki/entities/index.md": b"# Entities\n",
        "wiki/syntheses/index.md": b"# Syntheses\n",
    }


def _write_archive(
    path: Path,
    *,
    payload: dict[str, bytes] | None = None,
    manifest_updates: dict[str, object] | None = None,
    extra_members: tuple[tuple[str, bytes], ...] = (),
) -> None:
    files = payload or _valid_payload()
    directories = ["raw", *WIKI_DIRECTORIES]
    manifest: dict[str, object] = {
        "archive_format": ARCHIVE_FORMAT,
        "schema_version": ARCHIVE_SCHEMA_VERSION,
        "created_at": CREATED_AT.isoformat(),
        "bundlewalker_version": "0.4.0a1",
        "workspace_format_version": 1,
        "directories": directories,
        "files": [
            {
                "path": name,
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
            for name, content in sorted(files.items())
        ],
    }
    manifest.update(manifest_updates or {})
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        archive.writestr(
            "bundlewalker-backup.json",
            json.dumps(manifest, sort_keys=True).encode(),
        )
        for directory in directories:
            archive.writestr(f"workspace/{directory}/", b"")
        for name, content in sorted(files.items()):
            archive.writestr(f"workspace/{name}", content)
        for name, content in extra_members:
            archive.writestr(name, content)


def _write_depth_archive(path: Path, *, component_depth: int) -> str:
    if component_depth < 2:
        raise ValueError("depth must include raw root and a filename")
    deep_path = PurePosixPath(
        "raw",
        *("d" for _index in range(component_depth - 2)),
        "deep.md",
    )
    payload = {**_valid_payload(), deep_path.as_posix(): b"deep"}
    directories = {
        "raw",
        "wiki",
        "wiki/sources",
        "wiki/topics",
        "wiki/entities",
        "wiki/syntheses",
    }
    directories.update(
        parent.as_posix() for parent in deep_path.parents if parent != PurePosixPath(".")
    )
    sorted_directories = sorted(directories)
    manifest = {
        "archive_format": ARCHIVE_FORMAT,
        "schema_version": ARCHIVE_SCHEMA_VERSION,
        "created_at": CREATED_AT.isoformat(),
        "bundlewalker_version": "0.4.0a1",
        "workspace_format_version": 1,
        "directories": sorted_directories,
        "files": _file_records(payload),
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        archive.writestr(MANIFEST_NAME, json.dumps(manifest, sort_keys=True).encode())
        for directory in sorted_directories:
            archive.writestr(f"{PAYLOAD_PREFIX}{directory}/", b"")
        for name, content in sorted(payload.items()):
            archive.writestr(f"{PAYLOAD_PREFIX}{name}", content)
    return deep_path.as_posix()


def _file_records(payload: dict[str, bytes] | None = None) -> list[dict[str, object]]:
    return [
        {
            "path": name,
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }
        for name, content in sorted((payload or _valid_payload()).items())
    ]


def _patch_member_info(
    monkeypatch: pytest.MonkeyPatch,
    member_name: str,
    update: Callable[[zipfile.ZipInfo], None],
) -> None:
    original_infolist = zipfile.ZipFile.infolist

    def patched_infolist(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
        infos = original_infolist(archive)
        update(next(info for info in infos if info.filename == member_name))
        return infos

    monkeypatch.setattr(zipfile.ZipFile, "infolist", patched_infolist)


def _patch_member_stream(
    monkeypatch: pytest.MonkeyPatch,
    member_name: str,
    content: bytes,
) -> None:
    original_open = zipfile.ZipFile.open

    def patched_open(
        archive: zipfile.ZipFile,
        name: str | zipfile.ZipInfo,
        mode: Literal["r"] = "r",
        pwd: bytes | None = None,
        *,
        force_zip64: bool = False,
    ) -> IO[bytes]:
        filename = name.filename if isinstance(name, zipfile.ZipInfo) else name
        if filename == member_name:
            return io.BytesIO(content)
        return original_open(
            archive,
            name,
            mode,
            pwd,
            force_zip64=force_zip64,
        )

    monkeypatch.setattr(zipfile.ZipFile, "open", patched_open)


def _rewrite_member_mode(path: Path, member_name: str, mode: int) -> None:
    replacement = path.with_name("replacement.zip")
    with (
        zipfile.ZipFile(path) as source,
        zipfile.ZipFile(replacement, "w") as target,
    ):
        for info in source.infolist():
            content = source.read(info)
            if info.filename == member_name:
                info.create_system = 3
                info.external_attr = mode << 16
            target.writestr(info, content)
    os.replace(replacement, path)


def _remove_member(path: Path, member_name: str) -> None:
    replacement = path.with_name("replacement.zip")
    with (
        zipfile.ZipFile(path) as source,
        zipfile.ZipFile(replacement, "w") as target,
    ):
        for info in source.infolist():
            if info.filename != member_name:
                target.writestr(info, source.read(info))
    os.replace(replacement, path)


def _rewrite_member_content(path: Path, member_name: str, content: bytes) -> None:
    replacement = path.with_name("replacement.zip")
    with (
        zipfile.ZipFile(path) as source,
        zipfile.ZipFile(replacement, "w") as target,
    ):
        for info in source.infolist():
            target.writestr(info, content if info.filename == member_name else source.read(info))
    os.replace(replacement, path)


def _rewrite_member_compression(path: Path, member_name: str, compression: int) -> None:
    replacement = path.with_name("replacement.zip")
    with (
        zipfile.ZipFile(path) as source,
        zipfile.ZipFile(replacement, "w") as target,
    ):
        for info in source.infolist():
            content = source.read(info)
            if info.filename == member_name:
                info.compress_type = compression
            target.writestr(info, content)
    os.replace(replacement, path)


def _corrupt_compressed_member(path: Path, member_name: str) -> None:
    archive_bytes = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo(member_name)
    header_offset = info.header_offset
    name_size, extra_size = struct.unpack_from("<HH", archive_bytes, header_offset + 26)
    content_offset = header_offset + 30 + name_size + extra_size
    archive_bytes[content_offset : content_offset + info.compress_size] = (
        b"\xff" * info.compress_size
    )
    path.write_bytes(archive_bytes)


def test_verify_accepts_exact_current_archive(tmp_path: Path) -> None:
    archive = tmp_path / "backup.zip"
    _write_archive(archive)

    verified = verify_backup_archive(archive)

    assert isinstance(verified, VerifiedBackup)
    assert isinstance(verified.manifest, BackupManifest)
    assert verified.archive_path == archive.resolve()
    assert verified.archive_sha256 == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert verified.manifest.workspace_format_version == 1
    assert verified.file_count == len(_valid_payload())
    assert verified.byte_count == sum(map(len, _valid_payload().values()))


def test_verify_accepts_stored_empty_directory_member(tmp_path: Path) -> None:
    archive = tmp_path / "stored-directory.zip"
    _write_archive(archive)
    _rewrite_member_compression(archive, "workspace/raw/", zipfile.ZIP_STORED)

    verified = verify_backup_archive(archive)

    assert verified.file_count == len(_valid_payload())


def _record(path: str) -> dict[str, object]:
    return {"path": path, "size": 0, "sha256": hashlib.sha256(b"").hexdigest()}


@pytest.mark.parametrize(
    "updates",
    [
        {"archive_format": "other"},
        {"schema_version": 2},
        {"workspace_format_version": 2},
        {"unknown": True},
        {"directories": ["wiki", "wiki"]},
        {"directories": ["raw", "wiki/"]},
        {"directories": ["raw", "wiki"], "files": [_record("raw/a.md"), _record("raw/a.md")]},
        {"directories": ["raw", "wiki"], "files": [_record("wiki")]},
        {"directories": ["raw", "wiki"], "files": [_record("wiki/./a.md")]},
        {"directories": ["raw", "wiki"], "files": [_record("other/a.md")]},
    ],
)
def test_verify_rejects_invalid_manifest(
    tmp_path: Path,
    updates: dict[str, object],
) -> None:
    archive = tmp_path / "invalid.zip"
    _write_archive(archive, manifest_updates=updates)

    with pytest.raises(BackupVerificationError, match="manifest"):
        verify_backup_archive(archive)


@pytest.mark.parametrize(
    "name",
    [
        "../escape",
        "/absolute",
        "workspace/../escape",
        "workspace\\escape",
        "C:/escape",
        "workspace//double",
    ],
)
def test_verify_rejects_unsafe_or_unexpected_member(tmp_path: Path, name: str) -> None:
    archive = tmp_path / "unsafe.zip"
    _write_archive(archive, extra_members=((name, b"unsafe"),))

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)


def test_verify_rejects_duplicate_zip_member(tmp_path: Path) -> None:
    archive = tmp_path / "duplicate.zip"
    with pytest.warns(UserWarning, match="Duplicate name"):
        _write_archive(
            archive,
            extra_members=(("workspace/wiki/index.md", b"duplicate"),),
        )

    with pytest.raises(BackupVerificationError, match="duplicate"):
        verify_backup_archive(archive)


def test_verify_rejects_digest_and_size_mismatch(tmp_path: Path) -> None:
    archive = tmp_path / "changed.zip"
    manifest_files = [
        {
            "path": name,
            "size": len(content),
            "sha256": (
                "0" * 64 if name == "wiki/index.md" else hashlib.sha256(content).hexdigest()
            ),
        }
        for name, content in sorted(_valid_payload().items())
    ]
    _write_archive(archive, manifest_updates={"files": manifest_files})

    with pytest.raises(BackupVerificationError, match="digest"):
        verify_backup_archive(archive)


def test_verify_rejects_symlink_attributes(tmp_path: Path) -> None:
    archive = tmp_path / "symlink.zip"
    _write_archive(archive)
    replacement = tmp_path / "replacement.zip"
    with (
        zipfile.ZipFile(archive) as source,
        zipfile.ZipFile(replacement, "w") as target,
    ):
        for info in source.infolist():
            content = source.read(info)
            if info.filename == "workspace/wiki/index.md":
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
            target.writestr(info, content)
    os.replace(replacement, archive)

    with pytest.raises(BackupVerificationError, match=r"symlink|special"):
        verify_backup_archive(archive)


def test_verify_rejects_missing_manifest_without_extracting(tmp_path: Path) -> None:
    archive = tmp_path / "missing-manifest.zip"
    with zipfile.ZipFile(archive, "w") as target:
        target.writestr("workspace/wiki/", b"")

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_duplicate_manifest_without_extracting(tmp_path: Path) -> None:
    archive = tmp_path / "duplicate-manifest.zip"
    with pytest.warns(UserWarning, match="Duplicate name"):
        _write_archive(
            archive,
            extra_members=((MANIFEST_NAME, b"{}"),),
        )

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


@pytest.mark.parametrize(
    "member_name",
    [MANIFEST_NAME, "workspace/wiki/index.md"],
)
def test_verify_rejects_encrypted_member_flag_without_extracting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    member_name: str,
) -> None:
    archive = tmp_path / "encrypted.zip"
    _write_archive(archive)

    def mark_encrypted(info: zipfile.ZipInfo) -> None:
        info.flag_bits |= 0x1

    _patch_member_info(monkeypatch, member_name, mark_encrypted)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_special_file_mode_without_extracting(tmp_path: Path) -> None:
    archive = tmp_path / "special.zip"
    _write_archive(archive)
    _rewrite_member_mode(
        archive,
        "workspace/wiki/index.md",
        stat.S_IFIFO | 0o600,
    )

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


@pytest.mark.parametrize("unsafe_path", ["wiki/\x00index.md", "wiki/./index.md"])
def test_verify_rejects_nul_and_dot_segments_without_extracting(
    tmp_path: Path,
    unsafe_path: str,
) -> None:
    archive = tmp_path / "unsafe-manifest-path.zip"
    records = _file_records()
    for record in records:
        if record["path"] == "wiki/index.md":
            record["path"] = unsafe_path
    records.sort(key=lambda record: str(record["path"]))
    _write_archive(archive, manifest_updates={"files": records})

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_unsorted_manifest_directories_without_extracting(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "unsorted-directories.zip"
    _write_archive(archive, manifest_updates={"directories": ["wiki", "raw"]})

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_unsorted_manifest_files_without_extracting(tmp_path: Path) -> None:
    archive = tmp_path / "unsorted-files.zip"
    _write_archive(archive, manifest_updates={"files": list(reversed(_file_records()))})

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_overlapping_manifest_paths_without_extracting(tmp_path: Path) -> None:
    archive = tmp_path / "overlapping-paths.zip"
    records = _file_records()
    records.append(
        {
            "path": "wiki",
            "size": 0,
            "sha256": hashlib.sha256(b"").hexdigest(),
        }
    )
    records.sort(key=lambda record: str(record["path"]))
    _write_archive(
        archive,
        manifest_updates={
            "directories": [
                "raw",
                "wiki/entities",
                "wiki/sources",
                "wiki/syntheses",
                "wiki/topics",
            ],
            "files": records,
        },
    )

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_manifest_larger_than_limit_without_extracting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "oversized-manifest.zip"
    _write_archive(archive)

    def report_oversized_manifest(info: zipfile.ZipInfo) -> None:
        info.file_size = MAX_MANIFEST_BYTES + 1

    _patch_member_info(monkeypatch, MANIFEST_NAME, report_oversized_manifest)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_more_than_entry_limit_without_extracting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "too-many-entries.zip"
    _write_archive(archive)
    original_infolist = zipfile.ZipFile.infolist

    class ReportedOversizedInfoList(list[zipfile.ZipInfo]):
        def __len__(self) -> int:
            return MAX_BACKUP_ENTRIES + 2

    def oversized_infolist(source: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
        return ReportedOversizedInfoList(original_infolist(source))

    monkeypatch.setattr(zipfile.ZipFile, "infolist", oversized_infolist)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_path_larger_than_limit_without_extracting(tmp_path: Path) -> None:
    archive = tmp_path / "oversized-path.zip"
    records = _file_records()
    records.append(
        {
            "path": "a" * 4_097,
            "size": 0,
            "sha256": hashlib.sha256(b"").hexdigest(),
        }
    )
    records.sort(key=lambda record: str(record["path"]))
    _write_archive(archive, manifest_updates={"files": records})

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_missing_configured_roots_without_extracting(tmp_path: Path) -> None:
    archive = tmp_path / "missing-configured-root.zip"
    payload = _valid_payload()
    payload["bundlewalker.toml"] = DEFAULT_CONFIG_TEXT.replace(
        'raw_dir = "raw"',
        'raw_dir = "incoming"',
    ).encode()
    _write_archive(archive, payload=payload)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"bundlewalker.toml": None}, "backup does not contain bundlewalker.toml"),
        (
            {"bundlewalker.toml": b"#" * (MAX_WORKSPACE_CONFIG_BYTES + 1)},
            "backup workspace configuration is too large",
        ),
        ({"bundlewalker.toml": b"version = "}, "backup workspace configuration is invalid"),
        ({"bundlewalker.toml": b"# \xff\n"}, "backup workspace configuration is invalid"),
        ({"conventions.md": None}, "backup is missing a configured managed path"),
        ({"notes.md": b"# Notes\n"}, "backup contains an unmanaged file"),
    ],
    ids=[
        "no configuration",
        "large configuration",
        "broken configuration",
        "configuration that is no text",
        "no conventions",
        "other file",
    ],
)
def test_verify_rejects_a_manifest_that_lists_no_workspace(
    tmp_path: Path,
    changes: dict[str, bytes | None],
    message: str,
) -> None:
    archive = tmp_path / "no-workspace.zip"
    payload = {
        name: content
        for name, content in (_valid_payload() | changes).items()
        if content is not None
    }
    _write_archive(archive, payload=payload)

    with pytest.raises(BackupVerificationError) as raised:
        verify_backup_archive(archive)

    assert str(raised.value) == message


def test_verify_rejects_a_directory_that_is_none_of_the_workspace(tmp_path: Path) -> None:
    archive = tmp_path / "other-directory.zip"
    _write_archive(
        archive,
        manifest_updates={"directories": ["other", "raw", *WIKI_DIRECTORIES]},
        extra_members=(("workspace/other/", b""),),
    )

    with pytest.raises(BackupVerificationError) as raised:
        verify_backup_archive(archive)

    assert str(raised.value) == "backup contains an unmanaged directory"


def test_verify_rejects_configuration_larger_than_limit_without_extracting(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "oversized-config.zip"
    records = _file_records()
    for record in records:
        if record["path"] == "bundlewalker.toml":
            record["size"] = MAX_WORKSPACE_CONFIG_BYTES + 1
    _write_archive(archive, manifest_updates={"files": records})

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


@pytest.mark.parametrize("delta", [-1, 1])
def test_verify_rejects_declared_size_different_from_stream_without_extracting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    delta: int,
) -> None:
    archive = tmp_path / "forged-stream-size.zip"
    _write_archive(archive)
    original = _valid_payload()["conventions.md"]
    forged = original[:-1] if delta < 0 else original + b"x"
    _patch_member_stream(monkeypatch, "workspace/conventions.md", forged)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_sha_mismatch_when_zip_crc_is_valid_without_extracting(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "sha-mismatch.zip"
    records = _file_records()
    for record in records:
        if record["path"] == "wiki/index.md":
            record["sha256"] = "0" * 64
    _write_archive(archive, manifest_updates={"files": records})
    with zipfile.ZipFile(archive) as source:
        assert source.testzip() is None

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_future_workspace_format_without_extracting(tmp_path: Path) -> None:
    archive = tmp_path / "future-workspace.zip"
    _write_archive(archive, manifest_updates={"workspace_format_version": 2})

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_safe_extra_member_not_in_manifest_without_extracting(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "extra-member.zip"
    _write_archive(
        archive,
        extra_members=(("workspace/wiki/extra.md", b"# Extra\n"),),
    )

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_manifest_member_missing_from_zip_without_extracting(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "missing-member.zip"
    _write_archive(archive)
    _remove_member(archive, "workspace/wiki/log.md")

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


@pytest.mark.parametrize(
    ("member_name", "forged_mode"),
    [
        (MANIFEST_NAME, stat.S_IFDIR | 0o700),
        ("workspace/raw/", stat.S_IFREG | 0o600),
        ("workspace/wiki/index.md", stat.S_IFDIR | 0o700),
    ],
)
def test_verify_rejects_member_name_and_mode_type_disagreement_without_extracting(
    tmp_path: Path,
    member_name: str,
    forged_mode: int,
) -> None:
    archive = tmp_path / "wrong-member-type.zip"
    _write_archive(archive)
    _rewrite_member_mode(archive, member_name, forged_mode)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_manifest_ancestor_validation_is_linear_in_entry_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    real_posix_path = PurePosixPath

    def bounded_posix_path(value: str) -> PurePosixPath:
        nonlocal calls
        calls += 1
        if calls > 5_000:
            raise AssertionError("manifest path validation exceeded its linear work budget")
        return real_posix_path(value)

    monkeypatch.setattr(backup_manifest, "PurePosixPath", bounded_posix_path)
    records = tuple(
        {
            "path": f"raw/{index:04}.txt",
            "size": 0,
            "sha256": hashlib.sha256(b"").hexdigest(),
        }
        for index in range(1_000)
    )

    manifest = BackupManifest.model_validate(
        {
            "archive_format": ARCHIVE_FORMAT,
            "schema_version": ARCHIVE_SCHEMA_VERSION,
            "created_at": CREATED_AT,
            "bundlewalker_version": "0.4.0a1",
            "workspace_format_version": 1,
            "directories": ("raw", "wiki"),
            "files": records,
        },
        strict=True,
    )

    assert len(manifest.files) == 1_000
    assert calls <= 5_000


def test_verify_rejects_unsupported_compression_as_typed_error_without_extracting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "unsupported-compression.zip"
    _write_archive(archive)

    def report_unsupported_compression(info: zipfile.ZipInfo) -> None:
        info.compress_type = 99

    _patch_member_info(
        monkeypatch,
        "workspace/wiki/index.md",
        report_unsupported_compression,
    )

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


@pytest.mark.parametrize("flag", [0x20, 0x40])
def test_verify_rejects_unsupported_zip_flags_as_typed_error_without_extracting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: int,
) -> None:
    archive = tmp_path / "unsupported-flag.zip"
    _write_archive(archive)

    def report_unsupported_flag(info: zipfile.ZipInfo) -> None:
        info.flag_bits |= flag

    _patch_member_info(monkeypatch, "workspace/wiki/index.md", report_unsupported_flag)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_raw_member_nul_without_extracting(tmp_path: Path) -> None:
    archive = tmp_path / "raw-nul.zip"
    payload = _valid_payload()
    content = payload.pop("wiki/index.md")
    payload["wiki/index.mdX"] = content
    records = _file_records(payload)
    for record in records:
        if record["path"] == "wiki/index.mdX":
            record["path"] = "wiki/index.md"
    records.sort(key=lambda record: str(record["path"]))
    _write_archive(archive, payload=payload, manifest_updates={"files": records})
    unsafe_name = b"workspace/wiki/index.mdX"
    nul_name = b"workspace/wiki/index.md\x00"
    archive_bytes = archive.read_bytes()
    assert archive_bytes.count(unsafe_name) == 2
    archive.write_bytes(archive_bytes.replace(unsafe_name, nul_name))

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


@pytest.mark.parametrize(
    "reserved_variant",
    [
        ".BundleWalker",
        "\uff0e\uff22\uff55\uff4e\uff44\uff4c\uff45\uff37\uff41\uff4c\uff4b\uff45\uff52",
    ],
)
def test_verify_rejects_portable_reserved_managed_root_collision_without_extracting(
    tmp_path: Path,
    reserved_variant: str,
) -> None:
    archive = tmp_path / "reserved-case-variant.zip"
    payload = _valid_payload()
    content = payload.pop("conventions.md")
    conventions_path = f"{reserved_variant}/conventions.md"
    payload[conventions_path] = content
    payload["bundlewalker.toml"] = DEFAULT_CONFIG_TEXT.replace(
        'conventions_file = "conventions.md"',
        f'conventions_file = "{conventions_path}"',
    ).encode()
    _write_archive(archive, payload=payload)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_rejects_nonempty_directory_member_without_extracting(tmp_path: Path) -> None:
    archive = tmp_path / "nonempty-directory.zip"
    _write_archive(archive)
    _rewrite_member_content(archive, "workspace/raw/", b"unexpected")

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_preflights_zip64_entry_count_before_zipfile_allocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "zip64-too-many.zip"
    entry_count = MAX_BACKUP_ENTRIES + 2
    zip64_eocd = struct.pack(
        "<4sQHHIIQQQQ",
        b"PK\x06\x06",
        44,
        45,
        45,
        0,
        0,
        entry_count,
        entry_count,
        0,
        0,
    )
    locator = struct.pack("<4sIQI", b"PK\x06\x07", 0, 0, 1)
    eocd = struct.pack(
        "<4sHHHHIIH",
        b"PK\x05\x06",
        0,
        0,
        0xFFFF,
        0xFFFF,
        0xFFFFFFFF,
        0xFFFFFFFF,
        0,
    )
    archive.write_bytes(zip64_eocd + locator + eocd)

    def unexpected_zipfile(*args: object, **kwargs: object) -> None:
        raise AssertionError("ZipFile must not see an over-limit central directory")

    monkeypatch.setattr(zipfile, "ZipFile", unexpected_zipfile)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_preflights_central_directory_size_before_zipfile_allocation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "central-directory-too-large.zip"
    excessive_size = MAX_MANIFEST_BYTES + MAX_BACKUP_ENTRIES * 128 + 1
    archive.write_bytes(
        struct.pack(
            "<4sHHHHIIH",
            b"PK\x05\x06",
            0,
            0,
            0,
            0,
            excessive_size,
            0,
            0,
        )
    )

    def unexpected_zipfile(*args: object, **kwargs: object) -> None:
        raise AssertionError("ZipFile must not see an oversized central directory")

    monkeypatch.setattr(zipfile, "ZipFile", unexpected_zipfile)

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_treats_exact_classic_entry_sentinel_as_literal_count(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "classic-max-count.zip"
    archive.write_bytes(
        struct.pack(
            "<4sHHHHIIH",
            b"PK\x05\x06",
            0,
            0,
            0xFFFF,
            0xFFFF,
            0,
            0,
            0,
        )
    )
    observed_counts: list[int] = []

    def capture_preflight(
        source: IO[bytes],
        *,
        directory_offset: int,
        directory_size: int,
        directory_end: int,
        declared_entries: int,
    ) -> None:
        del source, directory_offset, directory_size, directory_end
        observed_counts.append(declared_entries)

    class ReachedZipFile(Exception):
        pass

    def reached_zipfile(*args: object, **kwargs: object) -> None:
        raise ReachedZipFile

    monkeypatch.setattr(zip_directory, "_preflight_central_directory", capture_preflight)
    monkeypatch.setattr(zipfile, "ZipFile", reached_zipfile)

    with pytest.raises(ReachedZipFile):
        verify_backup_archive(archive)
    assert observed_counts == [0xFFFF]
    assert list(tmp_path.iterdir()) == [archive]


def test_verify_wraps_corrupt_deflate_stream_as_typed_error_without_extracting(
    tmp_path: Path,
) -> None:
    archive = tmp_path / "corrupt-deflate.zip"
    _write_archive(archive)
    _corrupt_compressed_member(archive, "workspace/conventions.md")

    with pytest.raises(BackupVerificationError):
        verify_backup_archive(archive)
    assert list(tmp_path.iterdir()) == [archive]


def _before_the_members_are_read(
    monkeypatch: pytest.MonkeyPatch,
    action: Callable[[], object],
) -> None:
    """Do something after an archive was hashed and before its members are looked at."""
    original = zipfile.ZipFile

    def act_and_open(*args: Any, **kwargs: Any) -> zipfile.ZipFile:
        action()
        return original(*args, **kwargs)

    monkeypatch.setattr(zipfile, "ZipFile", act_and_open)


def test_verify_keeps_to_the_file_that_it_opened(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "replaced.zip"
    replacement = tmp_path / "replacement.zip"
    _write_archive(archive)
    _write_archive(replacement, manifest_updates={"bundlewalker_version": "replacement"})
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    _before_the_members_are_read(monkeypatch, lambda: os.replace(replacement, archive))

    verified = verify_backup_archive(archive)

    assert verified.archive_sha256 == digest
    assert verified.manifest.bundlewalker_version == "0.4.0a1"


def test_verify_rejects_an_archive_that_is_changed_meanwhile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = tmp_path / "changed.zip"
    other = tmp_path / "other.zip"
    _write_archive(archive)
    _write_archive(other, manifest_updates={"bundlewalker_version": "other"})
    _before_the_members_are_read(monkeypatch, lambda: archive.write_bytes(other.read_bytes()))

    with pytest.raises(BackupVerificationError, match="changed while it was verified"):
        verify_backup_archive(archive)


def test_verify_says_that_there_is_no_archive(tmp_path: Path) -> None:
    with pytest.raises(BackupVerificationError, match=os.strerror(errno.ENOENT)):
        verify_backup_archive(tmp_path / "missing.zip")


@pytest.mark.parametrize("kind", ["directory", "link", "pipe"])
def test_verify_needs_a_regular_file(tmp_path: Path, kind: str) -> None:
    archive = tmp_path / "archive.zip"
    if kind == "directory":
        archive.mkdir()
    elif kind == "link":
        _write_archive(tmp_path / "real.zip")
        archive.symlink_to(tmp_path / "real.zip")
    elif kind == "pipe":
        os.mkfifo(archive)

    with pytest.raises(BackupVerificationError, match="must be a regular file"):
        verify_backup_archive(archive)


@pytest.mark.parametrize("path", ["~bundlewalker-user-that-does-not-exist/a.zip", "a\0b.zip"])
def test_verify_refuses_an_archive_path_that_is_no_path(path: str) -> None:
    with pytest.raises(BackupVerificationError):
        verify_backup_archive(Path(path))


@pytest.mark.parametrize("missing", ["raw/nested", "wiki/topics"])
def test_verify_rejects_an_entry_outside_the_listed_directories(
    tmp_path: Path,
    missing: str,
) -> None:
    archive = tmp_path / "unlisted.zip"
    payload = {**_valid_payload(), "raw/nested/source.txt": b"source\n"}
    _write_archive(archive, payload=payload)
    if missing == "wiki/topics":
        _remove_member(archive, "workspace/wiki/topics/")
        directories = ["raw", "raw/nested", "wiki", "wiki/entities", "wiki/sources"]
        _write_archive(archive, payload=payload, manifest_updates={"directories": directories})

    with pytest.raises(BackupVerificationError, match="manifest is invalid"):
        verify_backup_archive(archive)


@pytest.mark.parametrize("unsafe_path", ["C:escape", "raw/C:escape"])
def test_verify_rejects_drive_relative_manifest_path(
    tmp_path: Path,
    unsafe_path: str,
) -> None:
    archive = tmp_path / "drive-relative-manifest.zip"
    records = _file_records()
    for record in records:
        if record["path"] == "wiki/index.md":
            record["path"] = unsafe_path
    records.sort(key=lambda record: str(record["path"]))
    _write_archive(archive, manifest_updates={"files": records})

    with pytest.raises(BackupVerificationError, match="manifest"):
        verify_backup_archive(archive)


@pytest.mark.parametrize(
    "unsafe_name",
    ["workspace/C:escape", "workspace/raw/C:escape"],
)
def test_verify_rejects_drive_relative_raw_member_name(
    tmp_path: Path,
    unsafe_name: str,
) -> None:
    archive = tmp_path / "drive-relative-member.zip"
    _write_archive(archive, extra_members=((unsafe_name, b"unsafe"),))

    with pytest.raises(BackupVerificationError, match="unsafe member path"):
        verify_backup_archive(archive)


def test_verify_rejects_non_utc_manifest_timestamp(tmp_path: Path) -> None:
    archive = tmp_path / "non-utc-timestamp.zip"
    _write_archive(
        archive,
        manifest_updates={"created_at": "2026-07-18T14:00:00+02:00"},
    )

    with pytest.raises(BackupVerificationError, match="manifest"):
        verify_backup_archive(archive)


def test_create_backup_is_verified_and_contains_only_managed_bytes(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    unrelated = workspace.root / "private-note.txt"
    unrelated.write_text("outside managed scope\n", encoding="utf-8")
    git_marker = workspace.root / ".git" / "config"
    git_marker.parent.mkdir()
    git_marker.write_text("private git config\n", encoding="utf-8")
    output = tmp_path / "knowledge.zip"

    verified = create_workspace_backup(
        workspace,
        output,
        clock=lambda: CREATED_AT,
        bundlewalker_version="0.4.0a1",
    )

    assert verified == verify_backup_archive(output)
    archived = {record.path for record in verified.manifest.files}
    assert "bundlewalker.toml" in archived
    assert "conventions.md" in archived
    assert "private-note.txt" not in archived
    assert not any(path.startswith(".git") for path in archived)
    assert not any(path.startswith(".bundlewalker") for path in archived)
    assert stat.S_IMODE(output.stat().st_mode) & 0o077 == 0


def test_create_backup_preserves_every_managed_file_byte_for_byte(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    (workspace.raw_dir / "exact-source.bin").write_bytes(b"first line\r\nsecond line\n\x00\xff")
    before = _managed_tree_bytes(workspace)
    output = tmp_path / "exact-bytes.zip"

    create_workspace_backup(
        workspace,
        output,
        clock=lambda: CREATED_AT,
        bundlewalker_version="0.4.0a1",
    )

    with zipfile.ZipFile(output) as archive:
        archived = {
            name.removeprefix("workspace/"): archive.read(name)
            for name in archive.namelist()
            if name.startswith("workspace/") and not name.endswith("/")
        }
    assert archived == before


def test_create_backup_preserves_custom_paths_and_empty_directories(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    configured = workspace.root / "configured"
    configured.mkdir()
    workspace.wiki_dir.rename(configured / "wiki")
    workspace.raw_dir.rename(configured / "raw")
    workspace.conventions_file.rename(configured / "conventions.md")
    (workspace.root / "bundlewalker.toml").write_text(
        "version = 1\n"
        'wiki_dir = "configured/wiki"\n'
        'raw_dir = "configured/raw"\n'
        'conventions_file = "configured/conventions.md"\n'
        "max_source_characters = 100000\n",
        encoding="utf-8",
    )
    workspace = discover_workspace(workspace.root)

    verified = create_workspace_backup(workspace, tmp_path / "custom.zip")

    assert "configured/raw" in verified.manifest.directories
    assert "configured/conventions.md" in {record.path for record in verified.manifest.files}


def _temporary_outputs(directory: Path) -> list[Path]:
    return list(directory.glob(".bundlewalker-backup-*"))


@pytest.mark.parametrize("kind", ["file", "link", "link to nothing", "directory", "pipe"])
def test_create_backup_refuses_an_output_that_exists(tmp_path: Path, kind: str) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "backup.zip"
    other = tmp_path / "other.zip"
    if kind == "file":
        output.write_bytes(b"keep")
    elif kind == "directory":
        output.mkdir()
    elif kind == "pipe":
        os.mkfifo(output)
    else:
        output.symlink_to(other)
        if kind == "link":
            other.write_bytes(b"keep")
    before = output.lstat()

    with pytest.raises(BackupError, match="already exists"):
        create_workspace_backup(workspace, output)

    # Resolving the destination can advance a symlink's access time on Linux.
    after = output.lstat()
    assert os.path.samestat(before, after)
    assert after.st_mode == before.st_mode
    assert after.st_nlink == before.st_nlink
    assert after.st_uid == before.st_uid
    assert after.st_gid == before.st_gid
    assert after.st_size == before.st_size
    assert after.st_mtime_ns == before.st_mtime_ns
    assert after.st_ctime_ns == before.st_ctime_ns
    if stat.S_ISLNK(before.st_mode):
        assert output.readlink() == other
    if kind in {"file", "link"}:
        assert output.read_bytes() == b"keep"
    assert other.exists() == (kind == "link")
    assert _temporary_outputs(tmp_path) == []


@pytest.mark.parametrize("output", ["backup.zip", "raw/backup.zip", "new/backup.zip", "."])
def test_create_backup_refuses_an_output_in_the_workspace(tmp_path: Path, output: str) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    before = _managed_tree_bytes(workspace)
    (tmp_path / "link").symlink_to(workspace.root, target_is_directory=True)

    for root in (workspace.root, tmp_path / "link", workspace.root / "wiki" / ".."):
        with pytest.raises(BackupError, match="outside the workspace"):
            create_workspace_backup(workspace, root / output)

    assert not (workspace.root / output).is_file()
    assert _managed_tree_bytes(workspace) == before


@pytest.mark.parametrize("parent", ["missing", "file"])
def test_create_backup_needs_the_directory_of_the_output(tmp_path: Path, parent: str) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    (tmp_path / "file").write_bytes(b"keep")

    with pytest.raises(BackupError, match="parent"):
        create_workspace_backup(workspace, tmp_path / parent / "backup.zip")

    assert not (tmp_path / "missing").exists()


@pytest.mark.parametrize("output", ["~bundlewalker-user-that-does-not-exist/a.zip", "a\0b.zip"])
def test_create_backup_refuses_an_output_that_is_no_path(tmp_path: Path, output: str) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)

    with pytest.raises(BackupError, match="output could not be inspected"):
        create_workspace_backup(workspace, Path(output))


def test_create_backup_follows_links_on_the_way_to_the_output(tmp_path: Path) -> None:
    """Such as ``/tmp``, which is a link on macOS."""
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    directory = tmp_path / "directory"
    directory.mkdir()
    (tmp_path / "link").symlink_to(directory, target_is_directory=True)

    verified = create_workspace_backup(workspace, tmp_path / "link" / "backup.zip")

    assert verified.archive_path == directory / "backup.zip"
    assert verify_backup_archive(tmp_path / "link" / "backup.zip") == verified
    assert [path.name for path in directory.iterdir()] == ["backup.zip"]


def test_create_backup_refuses_pending_review_without_discarding_it(tmp_path: Path) -> None:
    prepared = _prepared_review(tmp_path)

    with pytest.raises(ReviewPendingError):
        create_workspace_backup(prepared.workspace, tmp_path / "blocked.zip")

    assert prepared.transaction_dir.is_dir()
    assert not (tmp_path / "blocked.zip").exists()

    pending = get_pending_review(prepared.workspace)
    assert pending is not None
    discard_pending_review(prepared.workspace, pending.review_id)
    assert get_pending_review(prepared.workspace) is None


def _assert_failed_creation_is_atomic(
    workspace: Workspace,
    output: Path,
    before: dict[str, bytes],
) -> None:
    assert not output.exists()
    assert not list(output.parent.glob(".bundlewalker-backup-*"))
    assert _managed_tree_bytes(workspace) == before


def _while_archived(
    monkeypatch: pytest.MonkeyPatch,
    relative: str,
    action: Callable[[], object],
) -> None:
    """Do something after the first part of a file was read and before the rest of it is."""
    original = zipfile.ZipFile.open
    pending = [action]

    def open_member(archive: zipfile.ZipFile, name: Any, *args: Any, **kwargs: Any) -> IO[bytes]:
        member = original(archive, name, *args, **kwargs)
        if args == ("w",) and name.filename == f"workspace/{relative}":
            write = member.write

            def act_and_write(content: bytes) -> int:
                if pending:
                    pending.pop()()
                return write(content)

            monkeypatch.setattr(member, "write", act_and_write)
        return member

    monkeypatch.setattr(zipfile.ZipFile, "open", open_member)


def _once_listed(monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]) -> None:
    """Do something after a backup has listed the workspace and before it opens a file."""
    original = cast("Callable[..., tuple[int, str]]", backup_create.mkstemp)

    def act_and_make_temporary(*args: Any, **kwargs: Any) -> tuple[int, str]:
        action()
        return original(*args, **kwargs)

    monkeypatch.setattr(backup_create, "mkstemp", act_and_make_temporary)


def test_create_backup_names_the_file_that_it_fails_at(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "failure.zip"
    before = _managed_tree_bytes(workspace)

    def fail() -> None:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    _while_archived(monkeypatch, "conventions.md", fail)

    with pytest.raises(BackupError, match=rf"at conventions\.md: .*{os.strerror(errno.EIO)}"):
        create_workspace_backup(workspace, output)

    _assert_failed_creation_is_atomic(workspace, output, before)


def test_create_backup_cleans_up_after_verification_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "verification-failure.zip"
    before = _managed_tree_bytes(workspace)

    def fail_verification(_path: Path) -> VerifiedBackup:
        raise BackupVerificationError("injected verification failure")

    monkeypatch.setattr(backup_create, "verify_backup_archive", fail_verification)

    with pytest.raises(BackupVerificationError, match="injected verification"):
        create_workspace_backup(workspace, output)

    _assert_failed_creation_is_atomic(workspace, output, before)


def test_create_backup_refuses_insufficient_free_space_without_temporary_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "too-small.zip"
    before = _managed_tree_bytes(workspace)

    def report_no_space(_path: Path) -> SimpleNamespace:
        return SimpleNamespace(free=0)

    monkeypatch.setattr(
        shutil,
        "disk_usage",
        report_no_space,
    )

    with pytest.raises(BackupError, match="insufficient free space"):
        create_workspace_backup(workspace, output)

    _assert_failed_creation_is_atomic(workspace, output, before)


def test_create_backup_needs_a_clock_that_knows_its_timezone(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "naive-clock.zip"

    with pytest.raises(BackupError, match="clock"):
        create_workspace_backup(workspace, output, clock=lambda: CREATED_AT.replace(tzinfo=None))

    assert not output.exists()


def _without_hard_links(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer as a volume does that has none, such as exFAT."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))

    monkeypatch.setattr(os, "link", refuse)


def test_create_backup_works_on_a_volume_without_hard_links(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "copied.zip"
    _without_hard_links(monkeypatch)

    verified = create_workspace_backup(workspace, output)

    assert verify_backup_archive(output) == verified
    assert stat.S_IMODE(output.stat().st_mode) & 0o077 == 0
    assert _temporary_outputs(tmp_path) == []


@pytest.mark.parametrize("kind", ["file", "link", "directory"])
@pytest.mark.parametrize("hard_links", [True, False])
def test_create_backup_keeps_what_appears_at_the_output_meanwhile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hard_links: bool,
    kind: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "raced.zip"
    original_verify = backup_create.verify_backup_archive
    if not hard_links:
        _without_hard_links(monkeypatch)

    def verify_and_compete(path: Path) -> VerifiedBackup:
        if kind == "file":
            output.write_bytes(b"competitor")
        elif kind == "link":
            output.symlink_to(tmp_path / "elsewhere.zip")
        else:
            output.mkdir()
        return original_verify(path)

    monkeypatch.setattr(backup_create, "verify_backup_archive", verify_and_compete)

    with pytest.raises(BackupError, match="already exists"):
        create_workspace_backup(workspace, output)

    if kind == "file":
        assert output.read_bytes() == b"competitor"
    elif kind == "link":
        assert output.is_symlink()
    else:
        assert list(output.iterdir()) == []
    assert not (tmp_path / "elsewhere.zip").exists()
    assert _temporary_outputs(tmp_path) == []


@pytest.mark.parametrize("name", ["back\\slash.txt", "C:notes.txt"])
def test_create_backup_names_a_file_whose_name_no_archive_can_hold(
    tmp_path: Path,
    name: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    (workspace.raw_dir / name).write_bytes(b"source")
    output = tmp_path / "unsafe-name.zip"
    before = _managed_tree_bytes(workspace)

    with pytest.raises(BackupError, match=re.escape(repr(f"raw/{name}"))):
        create_workspace_backup(workspace, output)

    _assert_failed_creation_is_atomic(workspace, output, before)


def test_create_backup_refuses_a_workspace_with_too_many_entries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "too-many.zip"
    before = _managed_tree_bytes(workspace)
    monkeypatch.setattr(backup_create, "MAX_BACKUP_ENTRIES", 5)

    with pytest.raises(BackupError, match="more than 5 files and directories"):
        create_workspace_backup(workspace, output)

    _assert_failed_creation_is_atomic(workspace, output, before)


def test_create_backup_rejects_managed_symlink(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    (workspace.raw_dir / "linked.txt").symlink_to(outside)
    output = tmp_path / "symlink.zip"
    before = _managed_tree_bytes(workspace)

    with pytest.raises(BackupError, match="symlink"):
        create_workspace_backup(workspace, output)

    _assert_failed_creation_is_atomic(workspace, output, before)


@pytest.mark.parametrize(
    ("config_key", "default_root"),
    [("raw_dir", "raw"), ("wiki_dir", "wiki")],
)
def test_create_backup_does_not_look_behind_a_linked_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    config_key: str,
    default_root: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    outside = tmp_path / "outside-managed"
    outside.mkdir()
    (workspace.root / "linked-managed").symlink_to(outside, target_is_directory=True)
    (workspace.root / "bundlewalker.toml").write_text(
        DEFAULT_CONFIG_TEXT.replace(
            f'{config_key} = "{default_root}"',
            f'{config_key} = "linked-managed"',
        ),
        encoding="utf-8",
    )
    workspace = discover_workspace(workspace.root)
    original_listdir = os.listdir
    listed: list[Path] = []

    def record_listdir(path: Path) -> list[str]:
        listed.append(Path(path).resolve())
        return original_listdir(path)

    monkeypatch.setattr(os, "listdir", record_listdir)
    output = tmp_path / f"{config_key}.zip"

    with pytest.raises(BackupError, match="symlink: linked-managed"):
        create_workspace_backup(workspace, output)

    assert outside not in listed
    assert not output.exists()
    assert _temporary_outputs(tmp_path) == []


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs are unavailable")
def test_create_backup_rejects_managed_fifo(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    os.mkfifo(workspace.raw_dir / "pipe")
    output = tmp_path / "fifo.zip"
    before = _managed_tree_bytes(workspace)

    with pytest.raises(BackupError, match="regular file or directory"):
        create_workspace_backup(workspace, output)

    _assert_failed_creation_is_atomic(workspace, output, before)


@pytest.mark.skipif(os.geteuid() == 0, reason="the superuser can list every directory")
@pytest.mark.parametrize("managed", ["raw", "raw/private", "wiki/topics", "wiki/topics/private"])
def test_create_backup_refuses_a_directory_that_it_cannot_list(
    tmp_path: Path,
    managed: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    locked = workspace.root / managed
    locked.mkdir(exist_ok=True)
    (locked / "notes.md").write_text("the only copy\n", encoding="utf-8")
    output = tmp_path / "unlistable.zip"
    before = _managed_tree_bytes(workspace)
    readable = stat.S_IMODE(locked.stat().st_mode)
    locked.chmod(0)
    try:
        with pytest.raises(BackupError, match=f"cannot be listed: {managed}$"):
            create_workspace_backup(workspace, output)
    finally:
        locked.chmod(readable)

    _assert_failed_creation_is_atomic(workspace, output, before)


def _change_managed_file(path: Path, change: str) -> None:
    if change == "replaced":
        path.with_name("replacement").write_bytes(path.read_bytes())
        path.with_name("replacement").replace(path)
    elif change == "cut short":
        path.write_bytes(b"")
    elif change == "longer":
        with path.open("ab") as file:
            file.write(b"more\n")
    elif change == "mode":
        path.chmod(0o400)
    else:
        path.unlink()
        if change == "link":
            path.symlink_to(path.with_name("bundlewalker.toml"))
        elif change == "pipe":
            os.mkfifo(path)


@pytest.mark.parametrize("moment", ["listed", "archived"])
@pytest.mark.parametrize(
    "change", ["replaced", "cut short", "longer", "mode", "missing", "link", "pipe"]
)
def test_create_backup_notices_a_file_that_is_changed_meanwhile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    moment: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "changed.zip"

    def change_file() -> None:
        _change_managed_file(workspace.conventions_file, change)

    if moment == "listed":
        _once_listed(monkeypatch, change_file)
    else:
        _while_archived(monkeypatch, "conventions.md", change_file)

    with pytest.raises(BackupError, match=r"conventions\.md"):
        create_workspace_backup(workspace, output)

    assert not output.exists()
    assert _temporary_outputs(tmp_path) == []


@pytest.mark.parametrize("added", ["raw/added.txt", "wiki/topics/added.md", "wiki/added"])
def test_create_backup_notices_an_entry_that_is_added_meanwhile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    added: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "added.zip"
    _while_archived(monkeypatch, "conventions.md", (workspace.root / added).mkdir)

    with pytest.raises(BackupError, match="changed during the backup"):
        create_workspace_backup(workspace, output)

    assert not output.exists()
    assert _temporary_outputs(tmp_path) == []


def test_create_backup_notices_a_directory_that_is_replaced_by_a_link(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    (workspace.raw_dir / "source.txt").write_bytes(b"source\n")
    outside = tmp_path / "outside"
    shutil.copytree(workspace.raw_dir, outside)
    output = tmp_path / "linked.zip"

    def replace_directory() -> None:
        workspace.raw_dir.rename(workspace.root / "parked")
        workspace.raw_dir.symlink_to(outside, target_is_directory=True)

    _once_listed(monkeypatch, replace_directory)

    with pytest.raises(BackupError, match=r"changed during the backup: raw/source\.txt"):
        create_workspace_backup(workspace, output)

    assert not output.exists()
    assert _temporary_outputs(tmp_path) == []


def test_create_backup_holds_quiescent_lock_through_verification_and_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "locked.zip"
    original_verify = backup_create.verify_backup_archive
    original_link = os.link
    observations: list[str] = []

    def assert_lock_is_held(stage: str) -> None:
        descriptor = os.open(workspace.root / ".bundlewalker/transaction.lock", os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(descriptor)
        observations.append(stage)

    def inspect_temporary(path: Path) -> VerifiedBackup:
        assert_lock_is_held("verification")
        assert path.parent == output.parent
        assert path.name.startswith(".bundlewalker-backup-")
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
        return original_verify(path)

    def inspect_publication(source: Path, destination: Path) -> None:
        assert_lock_is_held("publication")
        original_link(source, destination)

    monkeypatch.setattr(backup_create, "verify_backup_archive", inspect_temporary)
    monkeypatch.setattr(os, "link", inspect_publication)

    verified = create_workspace_backup(workspace, output)

    assert verified.archive_path == output
    assert observations == ["verification", "publication"]


def test_create_quiescent_backup_reuses_held_guard(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    output = tmp_path / "guarded.zip"

    with quiescent_workspace(workspace) as quiescent:
        verified = create_quiescent_backup(
            quiescent,
            output,
            clock=lambda: CREATED_AT,
            bundlewalker_version="0.4.0a1",
        )

    assert verified == verify_backup_archive(output)


def test_create_backup_is_deterministic_for_fixed_source_and_metadata(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=CREATED_AT)
    first = tmp_path / "first.zip"
    second = tmp_path / "second.zip"

    create_workspace_backup(
        workspace,
        first,
        clock=lambda: CREATED_AT,
        bundlewalker_version="0.4.0a1",
    )
    create_workspace_backup(
        workspace,
        second,
        clock=lambda: CREATED_AT,
        bundlewalker_version="0.4.0a1",
    )

    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as archive:
        assert {info.date_time for info in archive.infolist()} == {(1980, 1, 1, 0, 0, 0)}


def test_create_backup_refuses_stale_review_and_keeps_it_discardable(tmp_path: Path) -> None:
    prepared = _prepared_review(tmp_path)
    (prepared.workspace.wiki_dir / "index.md").write_text(
        "# Concurrent edit\n",
        encoding="utf-8",
    )
    output = tmp_path / "stale-blocked.zip"

    with pytest.raises(ReviewPendingError):
        create_workspace_backup(prepared.workspace, output)

    pending = get_pending_review(prepared.workspace)
    assert pending is not None
    assert pending.status is ReviewStatus.STALE
    discard_pending_review(prepared.workspace, pending.review_id)
    assert get_pending_review(prepared.workspace) is None
    assert not output.exists()
