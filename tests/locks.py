# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Hold a workspace lock in a test the way another BundleWalker process would."""

from __future__ import annotations

import fcntl
import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def workspace_held_elsewhere(root: Path) -> Generator[None]:
    """Keep the exclusive lock of the workspace at ``root`` for the length of the block.

    A lock belongs to the open file it was taken on, so a second open file in the same
    process competes with BundleWalker's own exactly as another process would.
    """
    parent = root / ".bundlewalker"
    parent.mkdir(mode=0o700, exist_ok=True)
    descriptor = os.open(parent / "transaction.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)
