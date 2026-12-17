# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Inspect contracts without loading or running any referenced artifact."""

from dataclasses import dataclass

from markdown_it import MarkdownIt

from bundlewalker.domain import OkfDocument
from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.editing import mapping
from bundlewalker.okf.fields import items, normalize_fields, text
from bundlewalker.okf.references import Inventory, resolve_reference


@dataclass(frozen=True)
class ComputationState:
    state: str
    issues: tuple[str, ...] = ()


def computation_blocks(body: str) -> int:
    tokens = MarkdownIt("commonmark").parse(body)
    level = 0
    count = 0
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            depth = int(token.tag[1:])
            if level and depth <= level:
                break
            if (
                not level
                and token.markup.startswith("#")
                and tokens[i + 1].content == "Computation"
            ):
                level = depth
        elif level and token.type == "fence" and token.content.strip():
            count += 1
    return count


def computation_state(
    document: OkfDocument, *, bundle: BundleInfo, inventory: Inventory
) -> ComputationState:
    if document.metadata.type != "Attested Computation":
        return ComputationState("not-applicable")
    raw = document.metadata.model_extra or {}
    issues: list[str] = []

    def valid(field: str, value: object) -> bool:
        if not text(value):
            return False
        reference = resolve_reference(
            str(value),
            owner=document.concept_id + ".md",
            field=field,
            bundle=bundle,
            inventory=inventory,
        )
        return reference.kind in {"concept", "asset", "markdown", "external"}

    if not text(raw.get("runtime")):
        issues.append("missing runtime")
    if not valid("attester.resource", mapping(raw.get("attester")).get("resource")):
        issues.append("missing attester")
    executor = mapping(raw.get("executor"))
    if executor and not valid("executor.resource", executor.get("resource")):
        issues.append("invalid executor resource")
    if any(not text(value) for value in items(executor.get("receipt"))):
        issues.append("invalid receipt")
    parameters = normalize_fields(raw).parameters
    if len(parameters) != len(items(raw.get("parameters"))) or any(
        not isinstance(p.get("required", False), bool) for p in parameters
    ):
        issues.append("invalid parameters")
    blocks = computation_blocks(document.body)
    declared = raw.get("computation")
    if not (valid("computation", declared) if items(declared) else blocks):
        issues.append("missing computation")
    state = "not-attestable" if issues else "not-evaluated"
    if blocks > 1 or (blocks and items(declared)):
        issues.append("multiple computation definitions")
    return ComputationState(state, tuple(issues))
