# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from bundlewalker.cancellation import checkpoint
from bundlewalker.files import path_mode
from bundlewalker.paths import belongs_to_another_program


def bundle_entries(
    root: Path,
    *,
    unlisted: Callable[[Path], None] | None = None,
) -> Iterator[Path]:
    """Yield every path below a bundle root that is part of the bundle.

    What another program keeps in the bundle is not part of it. Such an entry is passed
    over, and its directory is not even listed, however much it holds.

    A directory that is a symbolic link is yielded but not entered. One that cannot be
    listed is passed over, as a glob would do, after ``unlisted`` was called with it; that
    call may raise to end the walk. Lint reports both kinds.
    """
    pending = [os.fspath(root)]
    while pending:
        checkpoint()
        directory = pending.pop()
        try:
            with os.scandir(directory) as listing:
                entries: list[os.DirEntry[str]] = []
                for i, entry in enumerate(listing):
                    if i % 64 == 0:
                        checkpoint()
                    if not belongs_to_another_program(entry.name):
                        entries.append(entry)
        except OSError:
            if unlisted is not None:
                unlisted(Path(directory))
            continue
        # A tolerant scan consumes this entire walk before parsing the first file.
        for i, entry in enumerate(entries):
            if i % 64 == 0:
                checkpoint()
            yield Path(entry.path)
            try:
                enter = entry.is_dir(follow_symlinks=False)
            except OSError:
                enter = False
            if enter:
                pending.append(entry.path)


@dataclass(frozen=True, slots=True)
class BundleEntry:
    """One path of a bundle and what it was when the bundle was walked.

    To ask for its kind fails if the system would not say, as ``files.path_is_file`` does.
    """

    path: Path
    relative: str
    mode: int | None
    failure: OSError | None = None

    @property
    def is_file(self) -> bool:
        return stat.S_ISREG(self._known_mode())

    @property
    def is_directory(self) -> bool:
        return stat.S_ISDIR(self._known_mode())

    @property
    def is_symlink(self) -> bool:
        return stat.S_ISLNK(self._known_mode())

    def _known_mode(self) -> int:
        if self.failure is not None:
            raise self.failure
        return self.mode or 0


@dataclass(frozen=True, slots=True)
class BundleTree:
    """All that one walk over a bundle found, for readers that share it."""

    root: Path
    entries: tuple[BundleEntry, ...]
    unlisted: frozenset[Path]

    @classmethod
    def read(cls, root: Path) -> BundleTree:
        unlisted: set[Path] = set()
        entries = [_inspected(root, path) for path in bundle_entries(root, unlisted=unlisted.add)]
        entries.sort(key=lambda entry: entry.relative)
        return cls(root, tuple(entries), frozenset(unlisted))


def _inspected(root: Path, path: Path) -> BundleEntry:
    relative = path.relative_to(root).as_posix()
    try:
        return BundleEntry(path, relative, path_mode(path, follow_symlinks=False))
    except OSError as exc:
        return BundleEntry(path, relative, None, exc)
