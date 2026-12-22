# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Merge authored fields into an authenticated page without rewriting unrelated YAML."""

from collections.abc import Iterable, Mapping
from typing import cast

import yaml
from yaml.tokens import AliasToken, AnchorToken

from bundlewalker.domain import OkfDocument
from bundlewalker.errors import ChangeSetError
from bundlewalker.files import path_is_symlink
from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.documents import document_digest
from bundlewalker.okf.fields import items
from bundlewalker.okf.frontmatter import (
    CoreDumper,
    PageParts,
    ParsedFrontmatter,
    parse_frontmatter,
    split_page,
)
from bundlewalker.okf.provenance import RAW_LINES_FIELD
from bundlewalker.okf.references import Inventory, resolve_reference

_SOURCE = {
    "resource",
    "id",
    "title",
    "author",
    "usage_count",
    "usage_window",
    "last_modified",
    RAW_LINES_FIELD,
}


def mapping(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


_UNVERSIONED = BundleInfo()


def source_key(
    entry: Mapping[str, object],
    *,
    owner: str = "",
    bundle: BundleInfo = _UNVERSIONED,
    inventory: Inventory | None = None,
) -> tuple[object, object, object]:
    """Resolve equivalent spellings without collapsing distinct raw line ranges."""
    lines = mapping(entry.get(RAW_LINES_FIELD))
    value, start, end = entry.get("resource"), lines.get("start"), lines.get("end")
    if isinstance(value, str) and owner and "#" not in value and "?" not in value:
        result = resolve_reference(
            value,
            owner=owner,
            field="sources.resource",
            bundle=bundle,
            inventory=inventory or Inventory({}),
        )
        if result.target:
            return "/" + result.target, start, end
    return value, start, end


def merge_provenance(
    existing: ParsedFrontmatter,
    proposed: Mapping[str, object],
    *,
    owner: str = "",
    bundle: BundleInfo = _UNVERSIONED,
    inventory: Inventory | None = None,
) -> dict[str, object]:
    def identity(entry: Mapping[str, object]) -> tuple[object, object, object]:
        return source_key(entry, owner=owner, bundle=bundle, inventory=inventory)

    old = existing.mapping
    result = {**old, **proposed}
    if "generated" in proposed:
        result["generated"] = {**mapping(old.get("generated")), **mapping(proposed["generated"])}
    remaining = [mapping(entry) for entry in items(old.get("sources"))]
    merged: list[dict[str, object]] = []

    for item in items(proposed.get("sources")):
        entry = mapping(item)
        key = identity(entry)
        matches = [e for e in remaining if identity(e) == key]
        if len(matches) > 1:
            matches = [e for e in matches if e.get("id") and e.get("id") == entry.get("id")]
            if len(matches) != 1:
                raise ChangeSetError("ambiguous sources entry")
        if matches:
            prior = matches[0]
            remaining.remove(prior)
            entry = {**prior, **entry}
            if RAW_LINES_FIELD in prior:
                entry[RAW_LINES_FIELD] = {
                    **mapping(prior[RAW_LINES_FIELD]),
                    **mapping(entry[RAW_LINES_FIELD]),
                }
        merged.append(entry)
    for entry in remaining:
        if (
            entry.keys() - _SOURCE
            or mapping(entry.get(RAW_LINES_FIELD)).keys() - {"start", "end"}
            or mapping(entry.get("usage_window")).keys() - {"from", "to"}
        ):
            raise ChangeSetError("cannot remove sources entry with unknown fields")
    if merged:
        result["sources"] = merged
    else:
        result.pop("sources", None)
    if not any("usage_count" in e and "usage_window" not in e for e in merged):
        if mapping(old.get("usage_window")).keys() - {"from", "to"}:
            raise ChangeSetError("cannot remove usage_window with unknown fields")
        result.pop("usage_window", None)
    for name in ("source_sha256", "raw_path"):
        if name not in proposed:
            result.pop(name, None)
    return result


def _dump(data: Mapping[str, object], newline: str) -> str:
    return yaml.dump(
        dict(data), Dumper=CoreDumper, allow_unicode=True, sort_keys=False, line_break=newline
    )


def patch_frontmatter(existing: ParsedFrontmatter, updated: Mapping[str, object]) -> str:
    raw = existing.text
    newline = "\r\n" if "\r\n" in raw else "\n"
    tokens = cast(Iterable[object], yaml.scan(raw, Loader=yaml.SafeLoader))  # pyright: ignore[reportUnknownMemberType]
    if any(isinstance(token, (AnchorToken, AliasToken)) for token in tokens):
        raise ChangeSetError("cannot safely edit anchored frontmatter")
    if raw.lstrip().startswith("{"):
        raw = _dump(updated, newline)
    else:
        for name, (start, end) in reversed(list(existing.ranges.items())):
            if (
                name in updated
                and updated[name] == existing.mapping[name]
                and type(updated[name]) is type(existing.mapping[name])
            ):
                continue
            new = _dump({name: updated[name]}, newline).rstrip("\r\n") if name in updated else ""
            # Collection marks may point to the following key. Leave its line break intact.
            end = len(raw[:end].rstrip("\r\n"))
            raw = raw[:start] + new + raw[end:]
        additions = {k: v for k, v in updated.items() if k not in existing.mapping}
        if additions:
            raw = raw.rstrip("\r\n") + newline + _dump(additions, newline)
    if not raw.endswith("\n"):
        raw += newline
    expected = parse_frontmatter(_dump(updated, newline)).mapping
    if parse_frontmatter(raw).mapping != expected:
        raise ChangeSetError("cannot safely patch frontmatter")
    return raw


def authenticated_text(document: OkfDocument) -> str:
    if path_is_symlink(document.path):
        raise ChangeSetError("unsafe replacement target")
    raw = document.path.read_bytes()
    if document_digest(raw) != document.digest:
        raise ChangeSetError("stale base digest")
    return raw.decode()


def page_parts(text: str) -> PageParts:
    """Cut the text of a page that is to be edited, which needs its front matter."""
    if (parts := split_page(text)) is None:
        raise ChangeSetError("cannot safely edit frontmatter")
    return parts


def edit_page(
    document: OkfDocument,
    proposed: dict[str, object],
    body: str,
    *,
    bundle: BundleInfo,
    inventory: Inventory | None = None,
) -> str:
    try:
        page = page_parts(authenticated_text(document))
        existing = parse_frontmatter(page.frontmatter)
        merged = merge_provenance(
            existing,
            proposed,
            owner=document.concept_id + ".md",
            bundle=bundle,
            inventory=inventory,
        )
        if document.metadata.tags == proposed["tags"] and "tags" in existing.mapping:
            merged["tags"] = existing.mapping["tags"]
        front = patch_frontmatter(existing, merged)
        # The closing fence is written like the opening one.
        content = body.replace("\r\n", "\n").replace("\n", page.newline)
        return page.opening + front + page.opening + content
    except (
        OSError,
        ValueError,
        TypeError,
        yaml.YAMLError,
        OverflowError,
        RecursionError,
    ) as exc:
        raise ChangeSetError("cannot safely edit frontmatter") from exc
