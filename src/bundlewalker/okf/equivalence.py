# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Substantive refresh comparison. Authentication always uses the original bytes."""

import re
from dataclasses import dataclass

from bundlewalker.domain import OkfDocument
from bundlewalker.errors import ChangeSetError
from bundlewalker.okf.attribution import read_attribution
from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.citations import Reference, parse_references, read_citations
from bundlewalker.okf.editing import mapping, source_key
from bundlewalker.okf.fields import items, parse_okf_instant
from bundlewalker.okf.provenance import RAW_LINES_FIELD
from bundlewalker.okf.references import Inventory
from bundlewalker.okf.writer import render_attribution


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


def equivalent_content(
    before: OkfDocument,
    candidate: OkfDocument,
    *,
    bundle: BundleInfo | None = None,
    inventory: Inventory | None = None,
) -> bool:
    bundle = bundle or BundleInfo()
    if before.metadata.type != candidate.metadata.type:
        return False
    attribution = read_attribution(before)
    if attribution.style == "footnote":
        record = mapping((before.metadata.model_extra or {}).get("generated"))
        if "generated" in (before.metadata.model_extra or {}) and (
            not record.get("by") or not parse_okf_instant(record.get("at"))
        ):
            return False
        return _matches_native(before, candidate, bundle, inventory)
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
                and source_key(
                    entry, owner=before.concept_id + ".md", bundle=bundle, inventory=inventory
                )
                == (ref.target, ref.start_line, ref.end_line)
                for entry in sources
            ):
                return False
    return True


def _matches_native(
    before: OkfDocument, candidate: OkfDocument, bundle: BundleInfo, inventory: Inventory | None
) -> bool:
    a, b = before.metadata, candidate.metadata
    if (a.title, a.tags, a.description) != (b.title, b.tags, b.description):
        return False
    layout = read_citations(candidate.body)
    refs, invalid = parse_references(layout.references)
    if invalid or not refs:
        return False
    entries: list[dict[str, object]] = []
    for ref in refs:
        entry: dict[str, object] = {"resource": ref.target, "title": "Source"}
        if ref.start_line is not None:
            entry[RAW_LINES_FIELD] = {"start": ref.start_line, "end": ref.end_line}
        entries.append(entry)
    try:
        native, _ = render_attribution(candidate.body, entries, before, bundle, inventory)
    except ChangeSetError:
        return False

    def claims(body: str) -> str:
        # Only the trailing definition block is presentation. Identically
        # shaped examples inside code are substantive text.
        return re.sub(
            r"(?:\n\[\^[a-zA-Z0-9_.-]+\]: [^\n]*)+\Z", "", body.replace("\r\n", "\n").rstrip("\n")
        ).rstrip("\n")

    return claims(before.body) == claims(native)
