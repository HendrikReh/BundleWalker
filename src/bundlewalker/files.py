# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Making changes to files last, said once for every part that writes some.

An error of the operating system leaves these functions as it is. The caller knows what the
file is for, and says so.
"""

import errno
import os
from pathlib import Path

# How the systems say that a volume has no hard links: exFAT and network shares among them.
NO_HARD_LINKS = frozenset({errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.ENOSYS})
# How they say that a volume has no way to flush a directory, as some network shares do.
_NO_DIRECTORY_FLUSH = frozenset({errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP})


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
