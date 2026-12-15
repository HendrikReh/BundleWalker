# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Opening directories, making changes last and removing trees, said once for every part.

The caller knows what a file is for, and says so in its errors. An error of the operating
system therefore leaves these functions as it is, or as what the caller makes of it.
"""

import errno
import fcntl
import os
import shutil
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from pathlib import Path

# How the systems say that a volume has no hard links: exFAT and network shares among them.
NO_HARD_LINKS = frozenset({errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.ENOSYS})
# How they say that a volume has no way to flush a directory, as some network shares do.
_NO_DIRECTORY_FLUSH = frozenset({errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP})
# How they say that a name leads to a link, or to something else than a directory.
_NO_DIRECTORY = frozenset({errno.ELOOP, errno.ENOTDIR})
# Only macOS has this request.
_FULL_FLUSH: int | None = getattr(fcntl, "F_FULLFSYNC", None)


@contextmanager
def open_directory_below(
    root: Path,
    parts: tuple[str, ...],
    refuse: Callable[[str], Exception],
    *,
    create_from: int | None = None,
) -> Generator[int]:
    """Open a directory below another, part by part and through no link, for its descriptor.

    Where the parts from ``create_from`` on are missing, they are created. ``refuse`` makes
    the error to raise out of the reason why the directory cannot be opened.
    """
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptors: list[int] = []
    traversed: list[str] = []
    try:
        try:
            descriptors.append(os.open(root, flags))
            for index, part in enumerate(parts):
                traversed.append(part)
                parent = descriptors[-1]
                try:
                    descriptors.append(os.open(part, flags, dir_fd=parent))
                except FileNotFoundError:
                    if create_from is None or index < create_from:
                        raise
                    with suppress(FileExistsError):
                        os.mkdir(part, 0o700, dir_fd=parent)
                    flush_directory(parent)
                    descriptors.append(os.open(part, flags, dir_fd=parent))
        except OSError as exc:
            location = "/".join(traversed) or "."
            if exc.errno in _NO_DIRECTORY:
                raise refuse(f"contains a symlink or non-directory: {location}") from exc
            raise refuse(f"could not be opened: {location}: {exc.strerror or exc}") from exc
        yield descriptors[-1]
    finally:
        for descriptor in reversed(descriptors):
            with suppress(OSError):
                os.close(descriptor)


def flush_directory(directory: Path | int) -> None:
    """Hand the names in a directory to its drive, given its path or an open descriptor.

    Creating, renaming and removing a file changes its directory. Flushing the file does not
    flush that change. A volume that cannot flush a directory is left alone: it has nothing
    better to offer, and the work on it is not wrong for that.
    """
    descriptor = os.open(directory, os.O_RDONLY) if isinstance(directory, Path) else directory
    try:
        os.fsync(descriptor)
    except OSError as exc:
        if exc.errno not in _NO_DIRECTORY_FLUSH:
            raise
    finally:
        if isinstance(directory, Path):
            os.close(descriptor)


def flush_drive(directory: Path) -> None:
    """Have the drive of a directory write down all that it was handed before.

    On macOS, flushing a file hands it to the drive, and the drive writes it when it likes and
    in the order it likes. After a power failure, a directory can then have its new name and
    the file behind it no content. This asks the drive to write its cache down, which takes
    it some milliseconds. It belongs where a step relies on everything before it, not after
    every file. On Linux, flushing a file does this already.
    """
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        flush_directory(descriptor)
        if _FULL_FLUSH is not None:
            # A volume that does not know the request has been flushed as far as it can be.
            with suppress(OSError):
                fcntl.fcntl(descriptor, _FULL_FLUSH)
    finally:
        os.close(descriptor)


def remove_tree(root: Path) -> None:
    """Remove a directory, if there is one, with everything in it and following no link.

    What can be removed is removed, also where something else cannot be and this fails.

    On exFAT, macOS lists a name with an accent in another Unicode form than the file may
    have been created with, and does not find the file by that form when it is to be removed.
    It does when the file is to be renamed, so whatever is left of these gets a plain name.
    """
    shutil.rmtree(root, ignore_errors=True)
    if not os.path.lexists(root):
        return
    if not root.is_symlink():
        for directory, directories, files in os.walk(root, topdown=False):
            for number, name in enumerate((*directories, *files)):
                if not name.isascii():
                    plain_name = os.path.join(directory, f".removed-{number}")
                    with suppress(OSError):
                        os.rename(os.path.join(directory, name), plain_name)
    shutil.rmtree(root)
