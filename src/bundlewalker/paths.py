# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import PurePosixPath

# Files that operating systems and file managers drop into any directory they display. They
# carry no BundleWalker meaning, so storage that otherwise fails closed on unknown entries
# ignores them instead of reading them as tampering.
_OS_METADATA_NAMES = frozenset(
    {
        ".ds_store",
        ".localized",
        "desktop.ini",
        "ehthumbs.db",
        "thumbs.db",
    }
)
_APPLEDOUBLE_PREFIX = "._"


def is_os_metadata_name(name: str) -> bool:
    """Return whether a file name is one an operating system creates on its own."""
    return name.casefold() in _OS_METADATA_NAMES or name.startswith(_APPLEDOUBLE_PREFIX)


def normalize_workspace_config_path(value: object) -> str | None:
    """Return the canonical spelling of a safe workspace-relative config path."""
    if not isinstance(value, str) or not value:
        return None
    relative = PurePosixPath(value)
    if relative.is_absolute() or ".." in relative.parts or relative == PurePosixPath("."):
        return None
    return relative.as_posix()
