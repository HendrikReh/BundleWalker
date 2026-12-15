# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Making changes to files last, said once for every part that writes some.

An error of the operating system leaves these functions as it is. The caller knows what the
file is for, and says so.
"""

import errno
import fcntl
import os
from contextlib import suppress
from pathlib import Path

# How the systems say that a volume has no hard links: exFAT and network shares among them.
NO_HARD_LINKS = frozenset({errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.ENOSYS})
# How they say that a volume has no way to flush a directory, as some network shares do.
_NO_DIRECTORY_FLUSH = frozenset({errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP})
# Only macOS has this request.
_FULL_FLUSH: int | None = getattr(fcntl, "F_FULLFSYNC", None)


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
