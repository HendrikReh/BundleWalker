# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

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
        directory = pending.pop()
        try:
            with os.scandir(directory) as listing:
                entries = [entry for entry in listing if not belongs_to_another_program(entry.name)]
        except OSError:
            if unlisted is not None:
                unlisted(Path(directory))
            continue
        for entry in entries:
            yield Path(entry.path)
            try:
                enter = entry.is_dir(follow_symlinks=False)
            except OSError:
                enter = False
            if enter:
                pending.append(entry.path)
