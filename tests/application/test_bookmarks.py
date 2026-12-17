# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

import pytest

from bundlewalker.application import ApplicationError
from bundlewalker.application.bookmarks import WorkspaceManager
from bundlewalker.workspace import initialize_workspace


@pytest.fixture
def manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> WorkspaceManager:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "settings"))
    return WorkspaceManager()


def test_recent_workspaces_are_bounded_and_saved_entries_survive(
    manager: WorkspaceManager, tmp_path: Path
) -> None:
    roots = [initialize_workspace(tmp_path / str(i) / "notes").root for i in range(22)]
    for root in roots[:2]:
        manager.remember(root)
    assert manager.named("notes (2)").path == str(roots[1])
    first = manager.add(roots[0], "Journal", True)
    manager.remember(roots[0])
    for root in roots[2:]:
        manager.remember(root)
    entries = WorkspaceManager().entries()
    assert len(entries) == 21
    assert entries[0].path == str(roots[-1])
    assert entries[0].last_opened is not None
    assert not any(item.path == str(roots[1]) for item in entries)
    assert manager.named("journal").id == first.id
    assert manager.named("journal").favorite


def test_repeated_add_has_one_identity_and_conflicts_do_not_replace_it(
    manager: WorkspaceManager, tmp_path: Path
) -> None:
    a = initialize_workspace(tmp_path / "a").root
    b = initialize_workspace(tmp_path / "b").root
    alias = tmp_path / "alias"
    alias.symlink_to(a, target_is_directory=True)
    entry = manager.add(a)
    assert manager.add(alias, "Favorite").id == entry.id
    with pytest.raises(ApplicationError, match="already in use"):
        manager.add(b, "favorite")
    with pytest.raises(ApplicationError, match="printable"):
        manager.update(entry.id, "invalid\nname", False)
    assert [item.name for item in manager.entries()] == ["Favorite"]
    assert manager.path.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("data", [b"invalid", b'[{"name":"incomplete","path":"/tmp"}]'])
def test_invalid_catalog_is_never_overwritten(
    manager: WorkspaceManager, tmp_path: Path, data: bytes
) -> None:
    workspace = initialize_workspace(tmp_path / "a")
    manager.path.parent.mkdir(parents=True)
    manager.path.write_bytes(data)
    with pytest.raises(ApplicationError, match="Cannot read"):
        manager.remember(workspace.root)
    assert manager.path.read_bytes() == data


def test_create_checks_saved_names_and_unavailable_paths_before_initializing(
    manager: WorkspaceManager, tmp_path: Path
) -> None:
    earlier = initialize_workspace(tmp_path / "earlier")
    saved = manager.add(earlier.root, "Field notes")
    earlier.root.rename(tmp_path / "moved")
    for name in ("field NOTES", "earlier"):
        with pytest.raises(ApplicationError):
            manager.create(tmp_path, name)
        assert not (tmp_path / name).exists()
    assert manager.entries() == [saved]


def test_catalog_write_failure_keeps_created_files_and_explains_recovery(
    manager: WorkspaceManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    replace = Path.replace

    def fail_catalog_write(path: Path, target: Path) -> Path:
        if target == manager.path:
            raise OSError("private failure")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_catalog_write)
    with pytest.raises(ApplicationError, match="Add workspace"):
        manager.create(tmp_path, "new")
    assert (tmp_path / "new" / "bundlewalker.toml").is_file()
    assert manager.entries() == []
