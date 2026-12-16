# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Substantive refresh comparison. Authentication always uses the original bytes."""

from dataclasses import dataclass

from bundlewalker.domain import OkfDocument
from bundlewalker.okf.citations import Reference, parse_references, read_citations
from bundlewalker.okf.editing import mapping, source_key
from bundlewalker.okf.fields import items, parse_okf_instant


@dataclass(frozen=True)
class ContentKey:
    title: str | None
    description: str | None
    tags: tuple[str, ...]
    claims: str
    references: tuple[Reference, ...]


def content_key(document: OkfDocument) -> ContentKey | None:
    layout = read_citations(document.body.replace("\r\n", "\n"))
    refs, invalid = parse_references(layout.references)
    if invalid or (layout.heading and len(layout.references.strip().splitlines()) != len(refs)):
        return None
    meta = document.metadata
    return ContentKey(
        meta.title, meta.description, tuple(meta.tags), layout.claims.rstrip("\n"), tuple(refs)
    )


def equivalent_content(before: OkfDocument, candidate: OkfDocument) -> bool:
    key = content_key(before)
    if key is None or key != content_key(candidate):
        return False
    extra = before.metadata.model_extra or {}
    if "generated" in extra:
        record = mapping(extra["generated"])
        if (
            not isinstance(record.get("by"), str)
            or not record.get("by")
            or parse_okf_instant(record.get("at")) is None
        ):
            return False
        sources = [mapping(e) for e in items(extra.get("sources"))]
        if len(key.references) != len(sources):
            return False
        for ref in key.references:
            if not any(
                str(entry.get("id")) == str(ref.number)
                and source_key(entry) == (ref.target, ref.start_line, ref.end_line)
                for entry in sources
            ):
                return False
    return True
