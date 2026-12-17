# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Read native attribution by exact ID. Display text never supplies provenance."""

from collections import Counter
from dataclasses import dataclass

from markdown_it import MarkdownIt
from mdit_py_plugins.footnote import footnote_plugin

from bundlewalker.domain import MAX_CITATION_LINE, OkfDocument
from bundlewalker.okf.citations import MAX_MARKERS, parse_references, read_citations
from bundlewalker.okf.editing import mapping
from bundlewalker.okf.fields import normalize_fields, text
from bundlewalker.okf.provenance import RAW_LINES_FIELD

_PARSER = (
    MarkdownIt("commonmark")
    .enable("table")
    .use(footnote_plugin, inline=False, move_to_end=False, always_match_refs=True)
)


@dataclass(frozen=True)
class Binding:
    label: str
    resource: str
    start: int | None
    end: int | None


@dataclass(frozen=True)
class Attribution:
    style: str
    bindings: tuple[Binding, ...]
    issues: tuple[str, ...]
    labels: tuple[str, ...]


def footnotes(body: str) -> tuple[list[str], Counter[str]]:
    labels: list[str] = []
    definitions: Counter[str] = Counter()
    if "[^" in body:
        depth = 0
        for token in _PARSER.parse(body):
            if token.type == "footnote_reference_open":
                depth += 1
                definitions[str(token.meta["label"])] += 1
            elif token.type == "footnote_reference_close":
                depth -= 1
            elif token.type == "inline" and not depth:
                labels.extend(
                    str(c.meta["label"]) for c in token.children or () if c.type == "footnote_ref"
                )
    return labels, definitions


def _binding(label: str, entry: dict[str, object]) -> Binding | None:
    resource = text(entry.get("resource"))
    if not resource:
        return None
    if RAW_LINES_FIELD not in entry:
        return Binding(label, resource, None, None)
    span = mapping(entry.get(RAW_LINES_FIELD))
    start, end = span.get("start"), span.get("end")
    if type(start) is int and type(end) is int and 1 <= start <= end <= MAX_CITATION_LINE:
        return Binding(label, resource, start, end)
    return None


def read_attribution(document: OkfDocument) -> Attribution:
    layout = read_citations(document.body)
    labels, definitions = footnotes(document.body)
    style = "numbered" if layout.heading else "none"
    if labels or definitions:
        style = "mixed" if layout.heading else "footnote"
    issues: list[str] = []
    entries: dict[str, dict[str, object]] = {}
    for source in normalize_fields(document.metadata.model_extra or {}).sources:
        if label := text(source.get("id")):
            if label in entries:
                issues.append("duplicate source ID")
            entries[label] = dict(source)
    bindings: list[Binding] = []
    if len(labels) > MAX_MARKERS:
        issues.append("too many footnote references")
    for label in labels[:MAX_MARKERS]:
        if definitions[label] != 1:
            issues.append("missing or duplicate footnote definition")
        binding = _binding(label, entries.get(label, {}))
        if binding:
            bindings.append(binding)
        elif layout.heading and label not in entries and definitions[label] == 1:
            # Numbered pages may have ordinary explanatory Markdown notes.
            issues.append("explanatory footnote has no structured source")
        else:
            issues.append("footnote without a unique valid source")
    if definitions.keys() - set(labels):
        issues.append("unused footnote definition")
    for ref in parse_references(layout.references)[0]:
        key = str(ref.number)
        if key in entries:
            resource = entries[key].get("resource")
            same_source = (
                document.metadata.type == "Source"
                and resource == document.metadata.resource
                and ref.target == f"/{document.concept_id}.md"
            )
            expected = Binding(
                key, str(resource) if same_source else ref.target, ref.start_line, ref.end_line
            )
            if _binding(key, entries[key]) != expected:
                issues.append("numbered and structured evidence disagree")
    return Attribution(style, tuple(bindings), tuple(dict.fromkeys(issues)), tuple(labels))
