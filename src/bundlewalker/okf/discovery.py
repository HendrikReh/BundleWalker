# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""File identity is independent of whether the contents describe a concept."""

from pathlib import Path
from unicodedata import normalize

from bundlewalker.errors import InvalidDocumentError
from bundlewalker.okf.tree import bundle_entries


class NonConcept(InvalidDocumentError):
    """Ordinary Markdown. Only callers explicitly demanding a concept should fail."""


def path_key(relative: str) -> str:
    return normalize("NFKC", relative).casefold()


def occupied_paths(root: Path) -> frozenset[str]:
    return frozenset(path_key(p.relative_to(root).as_posix()) for p in bundle_entries(root))
