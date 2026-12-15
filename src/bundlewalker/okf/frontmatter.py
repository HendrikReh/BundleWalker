# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read the YAML of front matter: with libyaml, wherever the result is the same."""

from __future__ import annotations

import re
from contextlib import suppress

import yaml
from yaml.composer import Composer

# With a tab, a tag, a block scalar, or a byte-order mark in it, libyaml takes texts that
# PyYAML's own parser refuses, or reads another value from them.
_READ_DIFFERENTLY = re.compile(r"[\t!|>\N{BOM}]")


def _libyaml_loader() -> type[yaml.CSafeLoader] | None:
    """Return a loader that uses libyaml, or ``None`` if PyYAML was built without it."""
    if not yaml.__with_libyaml__:
        return None

    class LibyamlLoader(Composer, yaml.CSafeLoader):
        """Let libyaml split the text, and PyYAML's own code build the values.

        ``CSafeLoader`` alone builds them in nested C calls without a limit, and a file with
        100,000 opening brackets ends the process. Here it ends in a ``RecursionError``.
        """

        def __init__(self, stream: str) -> None:
            yaml.CSafeLoader.__init__(self, stream)
            Composer.__init__(self)

    return LibyamlLoader


_LIBYAML_LOADER = _libyaml_loader()


def load_frontmatter(text: str) -> object:
    """Return what ``yaml.safe_load`` returns, or fail as it does, but faster.

    Parsing front matter is a large part of reading a wiki, and libyaml does it several times
    faster. Yet the two parsers disagree about some texts, and not every installation of PyYAML
    has libyaml. Which pages are valid must not depend on that, so libyaml's result counts only
    where both give the same, and PyYAML's own parser decides about everything else.
    """
    if _LIBYAML_LOADER is not None and _read_alike(text):
        with suppress(yaml.YAMLError, ValueError, OverflowError):
            return yaml.load(text, Loader=_LIBYAML_LOADER)
    return yaml.safe_load(text)


def _read_alike(text: str) -> bool:
    """Tell whether libyaml, if it takes a text, reads the same as PyYAML's own parser."""
    if "?" in text and ("[" in text or "{" in text):
        # PyYAML's own parser refuses a question mark within brackets, as in [why?].
        return False
    return _READ_DIFFERENTLY.search(text) is None
