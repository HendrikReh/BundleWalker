# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""From which commit this program was built.

``hatch_build.py`` runs this file on its own while it builds a package, so it uses nothing but the
standard library.
"""

import os
import re
import subprocess
from pathlib import Path
from typing import Final, NamedTuple

COMMIT_FILE: Final = "_commit.txt"
"""Where a built package carries the answer of ``describe_checkout``."""

_DESCRIPTION: Final = re.compile(r"([0-9a-f]{40})(-dirty)?")
_GIT_SECONDS: Final = 5


class Commit(NamedTuple):
    id: str
    modified: bool
    """Whether tracked files differed from the commit."""


def read_commit(package: Path | None = None) -> Commit | None:
    """Return the commit of a package, by default of the running one, or nothing if unknown.

    The build writes it down. An editable installation has no such record, since it would be out
    of date after the next commit. There the checkout that the package lies in is asked.
    """
    package = package or Path(__file__).parent
    try:
        description = (package / COMMIT_FILE).read_text(encoding="ascii").removesuffix("\n")
    except FileNotFoundError:
        in_checkout = package.parent.name == "src"
        description = describe_checkout(package.parents[1]) if in_checkout else None
    except (OSError, UnicodeDecodeError):
        return None
    match = _DESCRIPTION.fullmatch(description or "")
    return Commit(match[1], match[2] is not None) if match else None


def describe_checkout(root: Path) -> str | None:
    """Return the commit that is checked out, with ``-dirty`` if tracked files differ from it."""
    # Variables of a caller, such as a Git hook, could name another repository.
    environment = {name: text for name, text in os.environ.items() if not name.startswith("GIT_")}
    try:
        # Without its own entry, Git would answer for any repository that the folder lies in.
        (root / ".git").lstat()
        result = subprocess.run(
            # Tags are left out, so the answer is always the commit itself.
            ("git", "describe", "--always", "--dirty", "--abbrev=40", "--exclude=*"),
            cwd=root,
            env={**environment, "GIT_OPTIONAL_LOCKS": "0"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            text=True,
            timeout=_GIT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return None
    description = result.stdout.strip()
    return description if _DESCRIPTION.fullmatch(description) else None
