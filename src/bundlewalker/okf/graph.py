# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Body links and structured path fields form a single directed graph."""

from collections.abc import Iterator
from dataclasses import dataclass

from bundlewalker.domain import OkfDocument
from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.editing import mapping
from bundlewalker.okf.fields import normalize_fields, text
from bundlewalker.okf.markdown import read_markdown
from bundlewalker.okf.references import Inventory, Resolution, resolve_reference


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    field: str
    href: str
    fragment: str


def path_fields(document: OkfDocument) -> Iterator[tuple[str, str]]:
    extra = document.metadata.model_extra or {}
    fields = normalize_fields(extra)
    if document.metadata.resource:
        yield "resource", document.metadata.resource
    for entry in fields.sources:
        if path := text(entry.get("resource")):
            yield "sources.resource", path
    if path := text(extra.get("computation")):
        yield "computation", path
    for field in ("executor", "attester"):
        if path := text(mapping(extra.get(field)).get("resource")):
            yield field + ".resource", path
    if extra.get("status") == "deprecated" and (path := text(extra.get("superseded_by"))):
        yield "superseded_by", path


def references_for(
    document: OkfDocument, *, bundle: BundleInfo, inventory: Inventory
) -> Iterator[tuple[str, str, Resolution]]:
    owner = document.concept_id + ".md"
    for href in read_markdown(document.body).visible_links:
        yield (
            "body",
            href,
            resolve_reference(href, owner=owner, field="body", bundle=bundle, inventory=inventory),
        )
    for field, href in path_fields(document):
        yield (
            field,
            href,
            resolve_reference(href, owner=owner, field=field, bundle=bundle, inventory=inventory),
        )


def edges_for(
    document: OkfDocument, *, bundle: BundleInfo, inventory: Inventory
) -> tuple[Edge, ...]:
    return tuple(
        Edge(document.concept_id, r.target.removesuffix(".md"), field, href, r.fragment)
        for field, href, r in references_for(document, bundle=bundle, inventory=inventory)
        if r.kind == "concept" and r.target
    )
