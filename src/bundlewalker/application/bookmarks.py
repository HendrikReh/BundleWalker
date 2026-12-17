# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""A private directory of local workspaces shared by the CLI and the web launcher."""

import fcntl
import os
import secrets
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from bundlewalker.application.errors import ApplicationError, ApplicationErrorCode
from bundlewalker.conventions import ConventionsStyle
from bundlewalker.errors import BundleWalkerError, UsageError
from bundlewalker.files import path_exists, path_is_dir, path_is_file, path_is_symlink
from bundlewalker.workspace import (
    CONFIG_FILENAME,
    Workspace,
    initialize_workspace,
    load_workspace_config,
)


def _invalid(message: str) -> ApplicationError:
    return ApplicationError(ApplicationErrorCode.INVALID_INPUT, message)


class Bookmark(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    id: str = Field(pattern="^[0-9a-f]{32}$")
    name: str = Field(min_length=1, max_length=128)
    path: str = Field(max_length=4096)
    favorite: bool = False
    saved: bool = True
    last_opened: AwareDatetime | None = None

    @field_validator("name", "path")
    @classmethod
    def printable(cls, text: str) -> str:
        if not text.isprintable() or not text.strip():
            raise ValueError("invalid bookmark")
        return text

    @field_validator("path")
    @classmethod
    def absolute(cls, path: str) -> str:
        if not Path(path).is_absolute():
            raise ValueError("expected an absolute path")
        return path

    def workspace(self) -> Workspace:
        return _workspace(Path(self.path))

    @property
    def available(self) -> bool:
        try:
            self.workspace()
        except ApplicationError:
            return False
        return True


def _workspace(path: Path) -> Workspace:
    """A missing bookmark must never discover an ancestor or follow a replacement link."""
    config = path / CONFIG_FILENAME
    try:
        if path.resolve(strict=True) == path and path_is_file(config, follow_symlinks=False):
            return Workspace(root=path, config=load_workspace_config(config))
    except (OSError, ValueError, BundleWalkerError):
        pass
    raise _invalid("Workspace unavailable. Check the directory and its bundlewalker.toml.")


def _creation_target(parent: Path, name: str) -> Path:
    if not name or name in {".", ".."} or "/" in name or "\\" in name or not name.isprintable():
        raise _invalid("Use a single folder name without path separators.")
    if not parent.is_absolute() or ".." in parent.parts or not str(parent).isprintable():
        raise _invalid("Enter the full path of an existing parent folder.")
    try:
        root = parent.resolve(strict=True) / name
        if not path_is_dir(root.parent) or path_is_symlink(root):
            raise _invalid("Choose an existing parent folder and a target that is not a link.")
        if any(path_exists(p / CONFIG_FILENAME, follow_symlinks=False) for p in root.parents):
            raise _invalid("Choose a parent folder outside an existing workspace.")
        return root
    except (OSError, ValueError, RuntimeError) as error:
        raise _invalid("Check the parent folder and workspace name.") from error


_catalog = TypeAdapter(list[Bookmark])


class WorkspaceManager:
    def __init__(self) -> None:
        config = Path(os.environ.get("XDG_CONFIG_HOME", ""))
        if not config.is_absolute():
            config = Path.home() / ".config"
        self.path = config / "bundlewalker" / "workspaces.json"

    def entries(self) -> list[Bookmark]:
        try:
            data = self.path.read_bytes()
            entries = _catalog.validate_json(data)
            if (
                len({item.id for item in entries}) != len(entries)
                or len({item.path for item in entries}) != len(entries)
                or len({item.name.casefold() for item in entries}) != len(entries)
            ):
                raise ValueError("ambiguous workspace list")
            return entries
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            raise ApplicationError(
                ApplicationErrorCode.CONFIGURATION_ERROR,
                "Cannot read the workspace list. Check workspaces.json.",
            ) from error

    @contextmanager
    def _edit(self) -> Generator[list[Bookmark]]:
        # Lock a stable sibling because replacing the data file changes its inode.
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with self.path.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                entries = self.entries()
                yield entries
                with NamedTemporaryFile(dir=self.path.parent, delete_on_close=False) as temp:
                    temp.write(_catalog.dump_json(entries, indent=2))
                    temp.close()
                    Path(temp.name).replace(self.path)
        except OSError as error:
            raise ApplicationError(
                ApplicationErrorCode.WORKSPACE_ERROR, "Cannot save the workspace list."
            ) from error

    def add(self, path: Path, name: str | None = None, favorite: bool = False) -> Bookmark:
        try:
            root = path.expanduser().resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as error:
            raise _invalid("Workspace unavailable. Check the directory.") from error
        _workspace(root)
        with self._edit() as entries:
            existing = next((item for item in entries if item.path == str(root)), None)
            if existing is None:
                existing = _new_entry(root, entries, name)
                entries.append(existing)
            return _update(entries, existing, name, favorite or existing.favorite)

    def create(
        self,
        parent: Path,
        name: str,
        *,
        conventions_style: ConventionsStyle = ConventionsStyle.DEFAULT,
        favorite: bool = False,
        seed: Path | None = None,
    ) -> Bookmark:
        """Check the catalog before touching the target and save only after a successful init."""
        name = name.strip()
        created = False
        try:
            with self._edit() as entries:
                root = _creation_target(parent, name)
                if any(item.path == str(root) for item in entries):
                    raise _invalid("That folder is already listed. Choose another folder.")
                entry = _new_entry(root, entries, name)
                entries.append(entry)
                saved = _update(entries, entry, name, favorite)
                try:
                    if seed is None:
                        initialize_workspace(root, conventions_style=conventions_style)
                    else:
                        initialize_workspace(root, conventions_style=conventions_style, seed=seed)
                except UsageError as error:
                    raise _invalid("Choose a new or empty folder for the workspace.") from error
                except (OSError, ValueError, BundleWalkerError) as error:
                    raise ApplicationError(
                        ApplicationErrorCode.WORKSPACE_ERROR,
                        "Cannot create the workspace. Check the folder and write permissions.",
                    ) from error
                created = True
                return saved
        except ApplicationError as error:
            if not created:
                raise
            raise ApplicationError(
                ApplicationErrorCode.WORKSPACE_ERROR,
                "Workspace created, but the bookmark could not be saved. "
                "Use Add workspace to register the folder.",
            ) from error

    def update(self, bookmark_id: str, name: str, favorite: bool) -> None:
        with self._edit() as entries:
            _update(entries, _find(entries, bookmark_id), name, favorite)

    def remember(self, root: Path) -> None:
        """Direct launches also appear in history. Keep the 20 most recent unsaved roots."""
        with self._edit() as entries:
            item = next((entry for entry in entries if entry.path == str(root)), None)
            if item is None:
                item = _new_entry(root, entries, None)
            _recent(entries, item)

    def open(self, bookmark_id: str) -> Workspace:
        with self._edit() as entries:
            item = _find(entries, bookmark_id)
            workspace = item.workspace()
            _recent(entries, item)
            return workspace

    def display_name(self, root: Path) -> str:
        """Show the same label in the cockpit, even for two folders with the same name."""
        try:
            return next(
                (entry.name for entry in self.entries() if entry.path == str(root)), root.name
            )
        except ApplicationError:
            return root.name

    def named(self, name: str) -> Bookmark:
        for entry in self.entries():
            if entry.name.casefold() == name.casefold():
                return entry
        raise _invalid("No workspace with that name. Check the workspace list.")

    def remove(self, bookmark_id: str) -> None:
        with self._edit() as entries:
            entries.remove(_find(entries, bookmark_id))


def _find(entries: list[Bookmark], bookmark_id: str) -> Bookmark:
    for entry in entries:
        if entry.id == bookmark_id:
            return entry
    raise _invalid("The workspace is no longer listed.")


def _recent(entries: list[Bookmark], item: Bookmark) -> None:
    if item in entries:
        entries.remove(item)
    entries.insert(0, item.model_copy(update={"last_opened": datetime.now(UTC)}))
    expired = [entry for entry in entries if not entry.saved][20:]
    entries[:] = [entry for entry in entries if entry not in expired]


def _new_entry(root: Path, entries: list[Bookmark], name: str | None) -> Bookmark:
    label = name.strip() if name is not None else root.name[:128]
    if name is None:
        names = {entry.name.casefold() for entry in entries}
        suffix = 2
        while label.casefold() in names:
            label = f"{root.name[:110]} ({suffix})"
            suffix += 1
    try:
        return Bookmark(id=secrets.token_hex(16), path=str(root), name=label, saved=False)
    except ValueError as error:
        raise _invalid("Use a printable path and a name of 1 to 128 characters.") from error


def _update(entries: list[Bookmark], item: Bookmark, name: str | None, favorite: bool) -> Bookmark:
    label = item.name if name is None else name.strip()
    if any(other.id != item.id and other.name.casefold() == label.casefold() for other in entries):
        raise _invalid("That name is already in use. Choose another name.")
    try:
        updated = Bookmark(
            id=item.id, name=label, path=item.path, favorite=favorite, last_opened=item.last_opened
        )
    except ValueError as error:
        raise _invalid("Use a printable name of 1 to 128 characters.") from error
    entries[entries.index(item)] = updated
    return updated
