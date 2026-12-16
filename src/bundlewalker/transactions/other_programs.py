# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Taking what other programs keep in the wiki along into the wiki that replaces it."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from bundlewalker.errors import TransactionError
from bundlewalker.files import path_is_dir, path_is_symlink
from bundlewalker.paths import belongs_to_another_program
from bundlewalker.transactions import disk
from bundlewalker.workspace import Workspace

# How often the files of other programs are copied before an apply gives up on a program
# that writes to them every time.
_CARRY_OVER_ATTEMPTS = 3


def carry_over(workspace: Workspace, prospective: Path) -> None:
    """Give the new wiki what other programs keep in the live one, as it is right now.

    A file manager, an editor or a note-taking app keeps files of its own in a wiki. They
    are no part of a review: the new wiki is staged without them, and they may come, change
    and go while a review waits. The swap replaces the whole directory, though, and would
    take them away with the old wiki. So they are copied into the new one.

    A program may write while its files are copied. The copy is therefore repeated until
    those files are the same after it as before it, and given up after a few attempts.
    """
    live = workspace.wiki_dir
    try:
        for _ in range(_CARRY_OVER_ATTEMPTS):
            before = _other_programs_state(live)
            replace_entries(live, prospective)
            if _other_programs_state(live) == before:
                return
    except OSError as exc:
        raise TransactionError(
            "could not carry over what another program keeps in the wiki: "
            f"{_entry_and_reason(exc, live, prospective)}"
        ) from exc
    raise TransactionError(
        "what other programs keep in the wiki kept changing while it was carried over"
    )


def _entry_and_reason(error: OSError, *trees: Path) -> str:
    """Name what an error is about by its path below a wiki tree, followed by the reason."""
    reason = error.strerror or type(error).__name__
    filename: object = error.filename
    if not isinstance(filename, str | Path):
        return reason
    name = os.fspath(filename)
    for tree in trees:
        if name.startswith(f"{tree}{os.sep}"):
            name = name[len(f"{tree}{os.sep}") :]
            break
    return f"{name}: {reason}"


def _other_programs_entries(root: Path) -> list[tuple[str, Path]]:
    """Find what other programs keep in a wiki tree, by relative POSIX path.

    An entry of theirs is found wherever it lies in the tree. It is listed as one entry,
    whatever it holds.
    """
    found: list[tuple[str, Path]] = []
    pending = [("", root)]
    while pending:
        prefix, directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                relative = f"{prefix}{entry.name}"
                if belongs_to_another_program(entry.name):
                    found.append((relative, Path(entry.path)))
                elif entry.is_dir(follow_symlinks=False):
                    pending.append((f"{relative}/", Path(entry.path)))
    found.sort()
    return found


def _other_programs_state(root: Path) -> list[tuple[str, str, int, int]]:
    """Describe what other programs keep in a wiki tree, to tell whether it has changed.

    A file is described by its size and the time it was last written, a link by where it
    points. Reading none of the files keeps this cheap enough to do twice for every copy.
    """
    state: list[tuple[str, str, int, int]] = []
    pending = _other_programs_entries(root)
    while pending:
        relative, path = pending.pop()
        try:
            status = path.lstat()
            if stat.S_ISLNK(status.st_mode):
                state.append((relative, f"link to {os.readlink(path)}", 0, 0))
            elif stat.S_ISDIR(status.st_mode):
                state.append((relative, "directory", 0, 0))
                with os.scandir(path) as entries:
                    pending.extend(
                        (f"{relative}/{entry.name}", Path(entry.path)) for entry in entries
                    )
            elif stat.S_ISREG(status.st_mode):
                state.append((relative, "file", status.st_size, status.st_mtime_ns))
        except FileNotFoundError:
            # Gone since it was listed. It is missing from this description, and the one
            # it is compared with says whether that is a change.
            continue
    state.sort()
    return state


def replace_entries(live: Path, prospective: Path) -> None:
    """Put a copy of what other programs keep in the live wiki into the new one.

    Whatever an earlier or interrupted attempt left in the new wiki is removed first, so
    that the outcome depends on the live wiki alone.
    """
    changed: set[Path] = set()
    for _, left_over in _other_programs_entries(prospective):
        if path_is_dir(left_over) and not path_is_symlink(left_over):
            shutil.rmtree(left_over)
        else:
            left_over.unlink()
        changed.add(left_over.parent)
    for relative, source in _other_programs_entries(live):
        destination = prospective.joinpath(*relative.split("/"))
        if not path_is_dir(destination.parent):
            # The new wiki has no such directory, and so no place for what was kept in it.
            continue
        if _copy_other_programs_entry(source, destination):
            changed.add(destination.parent)
    for directory in changed:
        disk.sync_directory(directory)


def _copy_other_programs_entry(source: Path, destination: Path) -> bool:
    """Copy one entry as it is, never following a link; say whether there is a copy now.

    An entry that has gone since it was listed has no copy. Neither has a socket, a pipe or
    a device: the program that owns it makes a new one.
    """
    try:
        status = source.lstat()
        if stat.S_ISLNK(status.st_mode):
            destination.symlink_to(os.readlink(source))
        elif stat.S_ISDIR(status.st_mode):
            destination.mkdir()
            with os.scandir(source) as entries:
                names = sorted(entry.name for entry in entries)
            for name in names:
                _copy_other_programs_entry(source / name, destination / name)
            shutil.copystat(source, destination, follow_symlinks=False)
            # Whatever the directory allowed its owner, the copy can be replaced next time.
            destination.chmod(stat.S_IMODE(status.st_mode) | stat.S_IRWXU)
            disk.sync_directory(destination)
        elif stat.S_ISREG(status.st_mode):
            shutil.copy2(source, destination, follow_symlinks=False)
            disk.sync_file(destination)
        else:
            return False
    except FileNotFoundError:
        if path_is_dir(destination) and not path_is_symlink(destination):
            shutil.rmtree(destination)
        else:
            destination.unlink(missing_ok=True)
        return False
    return True
