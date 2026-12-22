# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Resolve data references against listed names, without opening the target."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from bundlewalker.errors import OkfError
from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.tree import BundleTree
from bundlewalker.paths import belongs_to_another_program


@dataclass(frozen=True)
class Inventory:
    entries: dict[str, str]

    @classmethod
    def for_concepts(cls, root: Path, ids: Iterable[str]) -> "Inventory":
        """Include non-concept neighbours that suppress legacy root fallback."""
        try:
            return cls.scan(root, (name + ".md" for name in ids))
        except OSError as exc:
            raise OkfError("cannot inspect bundle entries") from exc

    @classmethod
    def scan(cls, root: Path, concepts: Iterable[str]) -> "Inventory":
        return cls.of(BundleTree.read(root), concepts)

    @classmethod
    def of(cls, tree: BundleTree, concepts: Iterable[str]) -> "Inventory":
        entries = {"": "directory"}
        for entry in tree.entries:
            if entry.is_directory:
                entries[entry.relative] = "directory"
            elif entry.is_file:
                markdown = entry.relative.endswith(".md")
                entries[entry.relative] = "markdown" if markdown else "asset"
        for name in concepts:
            if name in entries:
                entries[name] = "concept"
        return cls(entries)


@dataclass(frozen=True)
class Resolution:
    kind: str
    target: str | None = None
    fragment: str = ""
    fallback: bool = False


def resolve_reference(
    value: str, *, owner: str, field: str, bundle: BundleInfo, inventory: Inventory
) -> Resolution:
    if re.search(r"[\x00-\x1f\x7f\\]", value):
        return Resolution("invalid")
    try:
        uri = urlsplit(value)
        if uri.scheme or uri.netloc or value.startswith("//"):
            return Resolution("external")
        if not uri.path:
            return Resolution("local", fragment=uri.fragment)
        if (
            field == "sources.resource"
            and not uri.path.startswith(("/", "./", "../"))
            and "/" not in uri.path
            and "." not in uri.path
        ):
            return Resolution("scope")
        if re.search(r"%(?![0-9a-fA-F]{2})", uri.path):
            return Resolution("invalid")
        pieces = [unquote(s, errors="strict") for s in uri.path.split("/")]
    except ValueError:
        return Resolution("invalid")
    absolute = uri.path.startswith("/")

    resolved = _lookup(
        pieces,
        [] if absolute else owner.split("/")[:-1],
        False,
        inventory,
        uri.fragment,
        uri.path.endswith("/"),
    )
    if (
        resolved.kind == "missing"
        and not absolute
        and bundle.legacy
        and field not in {"body", "citation"}
    ):
        alternate = _lookup(pieces, [], True, inventory, uri.fragment, uri.path.endswith("/"))
        if alternate.kind not in {"invalid", "missing"}:
            return alternate
    return resolved


def _lookup(
    pieces: list[str],
    base: list[str],
    fallback: bool,
    inventory: Inventory,
    fragment: str,
    directory: bool,
) -> Resolution:
    for piece in pieces:
        if not piece or piece == ".":
            continue
        if re.search(r"[/\\\x00-\x1f\x7f]", piece):
            return Resolution("invalid")
        if piece == "..":
            if not base:
                return Resolution("invalid")
            base.pop()
        elif belongs_to_another_program(piece):
            return Resolution("hidden")
        else:
            base.append(piece)
    path = "/".join(base)
    kind = inventory.entries.get(path, "missing")
    if directory and kind != "directory":
        kind = "missing"
    return Resolution(kind, path, fragment, fallback)
