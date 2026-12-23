# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What a person needs to know about the running program to report a problem with it.

The text is meant for public issues, so it names no path, person, computer or workspace.
"""

import platform
from functools import cache

from pydantic import BaseModel, ConfigDict, Field

from bundlewalker import __version__
from bundlewalker.build import Commit, read_commit
from bundlewalker.compatibility import CURRENT_WORKSPACE_FORMAT
from bundlewalker.okf.provenance import OKF_VERSION


class About(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str | None
    commit: str | None = Field(pattern=r"^[0-9a-f]{40}$")
    modified: bool
    """Whether the files differed from the commit."""
    python_version: str
    platform: str
    okf_version: str
    workspace_format: int


@cache
def current() -> About:
    """Describe the running program. The first answer stands, as the loaded code does."""
    return describe(version=__version__, commit=read_commit())


def describe(*, version: str, commit: Commit | None) -> About:
    return About(
        version=version or None,
        commit=commit.id if commit else None,
        modified=commit.modified if commit else False,
        python_version=platform.python_version(),
        platform=f"{_system()} ({platform.machine()})",
        okf_version=OKF_VERSION,
        workspace_format=CURRENT_WORKSPACE_FORMAT,
    )


def _system() -> str:
    system = platform.system()
    if system == "Darwin":
        return f"macOS {platform.mac_ver()[0]}"
    try:
        return platform.freedesktop_os_release()["PRETTY_NAME"]
    except (OSError, KeyError):
        return system
