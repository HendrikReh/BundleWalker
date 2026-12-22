# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What a name and a path may look like, said once for the whole package.

Three rules, each built on the one before it:

- ``can_name_a_file``: the operating system takes the text as a path at all.
- ``relative_parts``: the text is a relative path in its one normal form, so it cannot leave
  the directory that it is relative to.
- ``bundlewalker.domain.is_concept_id``: such a path is a concept ID that is accepted from
  outside.

A module that checks a path uses one of them and adds what only it needs. None writes the
rule again.
"""

import os
import re
import unicodedata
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

# The name of a page or raw source that BundleWalker writes, as a part of a regular expression.
SLUG_PATTERN = "[a-z0-9]+(?:-[a-z0-9]+)*"


def is_os_metadata_name(name: str) -> bool:
    """Return whether a file name is one an operating system creates on its own."""
    return name.casefold() in _OS_METADATA_NAMES or name.startswith(_APPLEDOUBLE_PREFIX)


def belongs_to_another_program(name: str) -> bool:
    """Return whether a name inside a wiki is another program's and not part of the wiki.

    Editors, file managers, version control and synchronizers keep files of their own next
    to the documents they work on: ``.obsidian/``, ``.git/``, ``.DS_Store``, a lock or swap
    file for as long as a document is open. By the convention that all of them follow, such
    a name starts with a dot. The files that operating systems add without one count too.

    BundleWalker neither reads nor writes below such a name, whatever it holds.
    """
    return name.startswith(".") or is_os_metadata_name(name)


def names_of_other_programs(_directory: str, names: list[str]) -> set[str]:
    """Pick the names that are not part of a wiki, the way ``shutil.copytree`` asks for them."""
    return {name for name in names if belongs_to_another_program(name)}


def can_name_a_file(text: str) -> bool:
    """Return whether an operating system takes text as a path or as a part of one.

    It refuses a NUL character, and a character that cannot be encoded for the file system,
    with a ``ValueError``. Code that expects an ``OSError`` from the file system does not
    catch that, so such text has to be refused before it is used as a path.

    A name that a directory listing gave is always taken: bytes that are no text arrive as
    escapes, which encode back to the same bytes.
    """
    if "\x00" in text:
        return False
    try:
        os.fsencode(text)
    except UnicodeEncodeError:
        return False
    return True


def relative_parts(path: str) -> tuple[str, ...] | None:
    """Return the parts of a relative path in its one normal form, or ``None`` if it is not one.

    The parts are separated by single slashes, and none is empty, ``.`` or ``..``. Such a
    path does not start or end with a slash, has exactly one spelling, and names something
    below the directory that it is relative to, never the directory itself or anything
    outside it. Text that no file system takes is not a path.

    What a part looks like otherwise is left open: a file system holds names with
    backslashes, control characters and colons, and a path to a file that exists may have
    them.
    """
    parts = tuple(path.split("/"))
    if any(part in {"", ".", ".."} for part in parts) or not can_name_a_file(path):
        return None
    return parts


def normalize_workspace_config_path(value: object) -> str | None:
    """Return the normal form of a configured workspace-relative path, or ``None``.

    The configuration is written by hand, so ``archive/`` and ``./wiki`` are accepted and
    brought into the form that ``relative_parts`` asks for. A path that is absolute, names the
    workspace itself, or contains ``..`` is refused.
    """
    if not isinstance(value, str) or not value:
        return None
    relative = PurePosixPath(value)
    if relative.is_absolute() or ".." in relative.parts or relative == PurePosixPath("."):
        return None
    normalized = relative.as_posix()
    return normalized if relative_parts(normalized) is not None else None


def paths_overlap(first: str, second: str) -> bool:
    """Return whether one of two relative paths is the other one or lies in it.

    Names that differ in case or in their Unicode form only count as the same. They are to
    some volumes, the usual ones of macOS among them, and a workspace can be moved to such a
    volume at any time.
    """
    one, other = (
        [unicodedata.normalize("NFKC", part).casefold() for part in path.split("/")]
        for path in (first, second)
    )
    shorter = min(len(one), len(other))
    return one[:shorter] == other[:shorter]


def slugify(text: str, *, fallback: str) -> str:
    """Return the slug for a title or file name, or the fallback if no letter of it remains."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.casefold()).strip("-") or fallback
