# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bundle metadata is independent of individual concept metadata."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from bundlewalker.errors import OkfError
from bundlewalker.files import path_exists, path_is_file, path_is_symlink
from bundlewalker.okf.fields import text
from bundlewalker.okf.frontmatter import load_frontmatter


@dataclass(frozen=True, slots=True)
class BundleInfo:
    block: str = ""
    declared: str | None = None
    version: tuple[int, int] | None = None
    title: str | None = None
    description: str | None = None
    license: str | None = None

    @property
    def legacy(self) -> bool:
        return self.declared is None or (self.version is not None and self.version <= (0, 2))


def split_bundle_metadata(text: str) -> tuple[str, str]:
    lines = text.splitlines(keepends=True)
    if lines and lines[0].rstrip("\r\n") == "---":
        for i, line in enumerate(lines[1:], start=1):
            if line.rstrip("\r\n") == "---":
                return "".join(lines[: i + 1]), "".join(lines[i + 1 :])
    return "", text


def bundle_info(content: str) -> BundleInfo:
    block, _ = split_bundle_metadata(content)
    if not block:
        if content.splitlines()[:1] == ["---"]:
            raise OkfError("unclosed root metadata")
        return BundleInfo()
    try:
        data = load_frontmatter("\n".join(block.splitlines()[1:-1]))
    except (ValueError, RecursionError, OverflowError, yaml.YAMLError) as exc:
        raise OkfError("invalid root metadata") from exc
    if not isinstance(data, dict):
        raise OkfError("root metadata must be a mapping")
    mapping = cast(dict[str, object], data)
    value = mapping.get("okf_version")
    declared = None if value is None or value == "" else str(value)
    m = re.fullmatch(r"([0-9]{1,9})\.([0-9]{1,9})", declared or "")
    version = (int(m[1]), int(m[2])) if m else None
    return BundleInfo(
        block,
        declared,
        version,
        text(mapping.get("title")),
        text(mapping.get("description")),
        text(mapping.get("license")),
    )


def read_bundle_info(root: Path) -> BundleInfo:
    index = root / "index.md"
    try:
        if path_is_symlink(index):
            raise OkfError("unsafe root index")
        if not path_is_file(index):
            if path_exists(index):
                raise OkfError("invalid root index")
            return BundleInfo()
        return bundle_info(index.read_bytes().decode("utf-8"))
    except (OSError, UnicodeError) as exc:
        raise OkfError("cannot read root index") from exc


def index_kind(content: str | None, heading: str) -> str:
    """Only overwrite the listing grammar emitted by render_index."""
    if content is None:
        return "absent"
    lines = split_bundle_metadata(content)[1].strip().splitlines()
    if not lines or lines[0] != heading:
        return "custom"
    for line in lines[1:]:
        if line in {"", "## Directories", "## Concepts"}:
            continue
        if not re.fullmatch(r"\* \[.*\]\([^ )]+\) - .*", line):
            return "custom"
    return "managed"
