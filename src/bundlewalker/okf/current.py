# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Follow only deprecated-to-stable successor chains inside this bundle."""

from collections.abc import Mapping

from bundlewalker.domain import OkfDocument
from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.fields import text
from bundlewalker.okf.references import Inventory, resolve_reference
from bundlewalker.okf.signals import lifecycle


def current_target(
    concept_id: str,
    *,
    documents: Mapping[str, OkfDocument],
    bundle: BundleInfo,
    inventory: Inventory,
) -> str | None:
    seen: set[str] = set()
    while concept_id in documents and concept_id not in seen:
        seen.add(concept_id)
        extra = documents[concept_id].metadata.model_extra or {}
        status = lifecycle(extra.get("status"))
        if status == "stable":
            return concept_id
        successor = text(extra.get("superseded_by"))
        if status != "deprecated" or not successor:
            return None
        result = resolve_reference(
            successor,
            owner=concept_id + ".md",
            field="superseded_by",
            bundle=bundle,
            inventory=inventory,
        )
        if result.kind != "concept" or not result.target:
            return None
        concept_id = result.target.removesuffix(".md")
    return None
