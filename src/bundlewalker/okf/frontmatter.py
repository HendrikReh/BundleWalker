# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Find the front matter of a page and read its YAML.

libyaml reads it, wherever the result is the same.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

import yaml
from yaml.composer import Composer
from yaml.scanner import ScannerError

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


def _read_alike(text: str) -> bool:
    """Tell whether libyaml, if it takes a text, reads the same as PyYAML's own parser."""
    if "?" in text and ("[" in text or "{" in text):
        # PyYAML's own parser refuses a question mark within brackets, as in [why?].
        return False
    return _READ_DIFFERENTLY.search(text) is None


_FENCE = "---"


@dataclass(frozen=True, slots=True)
class PageParts:
    """A page cut at its front matter. The four parts in order are the exact page."""

    opening: str
    frontmatter: str
    closing: str
    body: str

    @property
    def newline(self) -> str:
        """The line ending of the first line."""
        return self.opening.removeprefix(_FENCE)


def opens_with_fence(text: str) -> bool:
    """Tell whether a page begins with front matter, closed or not."""
    return text.startswith((f"{_FENCE}\n", f"{_FENCE}\r")) or text == _FENCE


def split_page(text: str) -> PageParts | None:
    """Cut a page at its front matter, or return ``None`` if either fence is missing."""
    if not opens_with_fence(text):
        return None
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines[1:], start=1):
        if line.rstrip("\r\n") == _FENCE:
            return PageParts(
                opening=lines[0],
                frontmatter="".join(lines[1:index]),
                closing=line,
                body="".join(lines[index + 1 :]),
            )
    return None


@dataclass(frozen=True)
class ParsedFrontmatter:
    text: str
    mapping: dict[str, object]
    ranges: dict[str, tuple[int, int]]


class CoreLoader(yaml.SafeLoader):
    """Use only YAML 1.2 core implicit types. Explicit safe legacy tags still work."""


class CoreDumper(yaml.SafeDumper):
    """Keep 1.1 quoting, and also quote strings ambiguous under 1.2."""


_CORE = {
    "null": r"null|Null|NULL|~|",
    "bool": r"true|True|TRUE|false|False|FALSE",
    "int": r"[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+",
    "float": (
        r"[-+]?(?:(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
        r"(?:[eE][-+]?[0-9]+)?|\.(?:inf|Inf|INF))|\.(?:nan|NaN|NAN)"
    ),
}


def _integer(loader: yaml.SafeLoader, node: yaml.ScalarNode) -> int:
    value = node.value
    if not re.fullmatch(_CORE["int"], value):
        raise yaml.YAMLError("invalid integer")
    return int(value, 0 if value.startswith(("0o", "0x")) else 10)


def _configure() -> None:
    for loader in (CoreLoader, _LIBYAML_LOADER):
        if loader is None:
            continue
        loader.yaml_implicit_resolvers = {}
        for tag, pattern in _CORE.items():
            loader.add_implicit_resolver(  # pyright: ignore[reportUnknownMemberType]
                "tag:yaml.org,2002:" + tag, re.compile("^(?:" + pattern + r")\Z"), None
            )
        loader.add_constructor("tag:yaml.org,2002:int", _integer)
    for tag in ("int", "float"):
        CoreDumper.add_implicit_resolver(  # pyright: ignore[reportUnknownMemberType]
            "tag:yaml.org,2002:" + tag, re.compile("^(?:" + _CORE[tag] + r")\Z"), None
        )


_configure()


def _parse(text: str, *, accelerate: bool) -> tuple[object, dict[str, tuple[int, int]]]:
    loader = (
        _LIBYAML_LOADER
        if accelerate and _LIBYAML_LOADER is not None and _read_alike(text)
        else CoreLoader
    )(text)
    ranges: dict[str, tuple[int, int]] = {}
    active: set[int] = set()
    remaining = 100_000

    def visit(node: yaml.Node) -> None:
        nonlocal remaining
        remaining -= 1
        if id(node) in active or len(active) >= 100 or remaining < 0:
            raise yaml.YAMLError("cyclic or excessive YAML expansion")
        active.add(id(node))
        if isinstance(node, yaml.MappingNode):
            keys: set[object] = set()
            for key, child in node.value:
                if not isinstance(key, yaml.ScalarNode):
                    raise yaml.YAMLError("unsupported compound mapping key")
                value = cast(object, loader.construct_object(key))  # pyright: ignore[reportUnknownMemberType]
                if value in keys:
                    raise yaml.YAMLError(f"duplicate key on line {key.start_mark.line + 1}")
                keys.add(value)
                if node is root and isinstance(value, str):
                    ranges[value] = (key.start_mark.index, child.end_mark.index)
                visit(child)
        elif isinstance(node, yaml.SequenceNode):
            for item in node.value:
                visit(item)
        active.remove(id(node))

    try:
        root = loader.get_single_node()
        if root is None:
            return None, ranges
        visit(root)
        return cast(object, loader.construct_document(root)), ranges  # pyright: ignore[reportUnknownMemberType]
    finally:
        loader.dispose()  # pyright: ignore[reportUnknownMemberType]


def load_python(text: str) -> object:
    return _parse(text, accelerate=False)[0]


def load_frontmatter(text: str) -> object:
    if _LIBYAML_LOADER is not None and _read_alike(text):
        try:
            return _parse(text, accelerate=True)[0]
        except ScannerError:
            # libyaml does not accept a missing value in some flow mappings.
            return load_python(text)
    return load_python(text)


def parse_frontmatter(text: str) -> ParsedFrontmatter:
    value, ranges = _parse(text, accelerate=False)
    if not isinstance(value, dict) or not all(
        isinstance(k, str) for k in cast(dict[object, object], value)
    ):
        raise yaml.YAMLError("expected a mapping with text keys")
    return ParsedFrontmatter(text, cast(dict[str, object], value), ranges)
