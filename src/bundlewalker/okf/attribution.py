# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Read native attribution by exact ID. Display text never supplies provenance."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from bundlewalker.domain import MAX_CITATION_LINE, OkfDocument
from bundlewalker.okf.citations import (
    MAX_MARKERS,
    CitationLayout,
    Reference,
    parse_references,
    read_citations,
)
from bundlewalker.okf.editing import mapping
from bundlewalker.okf.fields import normalize_fields, text
from bundlewalker.okf.markdown import read_footnotes
from bundlewalker.okf.provenance import RAW_LINES_FIELD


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
    references, _ = parse_references(layout.references)
    return attribution_for(document, layout, references)


def attribution_for(
    document: OkfDocument, layout: CitationLayout, references: Iterable[Reference]
) -> Attribution:
    """Check structured and footnote evidence against the page's parsed numbered citations."""
    footnotes = read_footnotes(document.body)
    labels, definitions = footnotes.references, Counter(footnotes.definitions)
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
    for ref in references:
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
    return Attribution(style, tuple(bindings), tuple(dict.fromkeys(issues)), labels)
