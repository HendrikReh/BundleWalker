# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Convert validated numeric claims into a reviewed, stable OKF representation."""

import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from hashlib import sha256

from bundlewalker.domain import OkfDocument
from bundlewalker.errors import ChangeSetError
from bundlewalker.okf.attribution import Attribution, read_attribution
from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.citations import read_citations
from bundlewalker.okf.editing import source_key
from bundlewalker.okf.fields import normalize_fields, text
from bundlewalker.okf.markdown import read_footnotes, read_markdown
from bundlewalker.okf.references import Inventory

_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_MARKER = re.compile(r"\[([0-9]{1,4})\]")


def citation_style(bundle: BundleInfo, existing: Attribution | None) -> str:
    if existing is not None and existing.style in {"footnote", "mixed"}:
        if existing.issues or existing.style == "mixed":
            raise ChangeSetError("cannot safely replace ambiguous footnotes")
        return "footnote"
    return "footnote" if bundle.version == (0, 3) else "numbered"


def _stable_ids(
    entries: Sequence[dict[str, object]],
    existing: OkfDocument | None,
    bundle: BundleInfo,
    inventory: Inventory | None,
) -> list[str]:
    def identity(entry: Mapping[str, object]) -> tuple[object, object, object]:
        owner = existing.concept_id + ".md" if existing else ""
        return source_key(entry, owner=owner, bundle=bundle, inventory=inventory)

    previous = normalize_fields(existing.metadata.model_extra or {}).sources if existing else ()
    counts = Counter(text(entry.get("id")) for entry in previous)
    assigned: dict[str, str] = {}
    result: list[str] = []
    for entry in entries:
        key = identity(entry)
        canonical = json.dumps(key, separators=(",", ":"), ensure_ascii=False)
        prior = [text(e.get("id")) for e in previous if identity(e) == key]
        label = prior[0] if len(prior) == 1 else None
        if not label or not _LABEL.fullmatch(label) or counts[label] != 1:
            digest = sha256(canonical.encode()).hexdigest()
            for length in range(16, 65, 2):
                label = "bw-" + digest[:length]
                if not counts[label] and assigned.get(label, canonical) == canonical:
                    break
            else:
                raise ChangeSetError("cannot allocate unique source ID")
        assigned[label] = canonical
        result.append(label)
    return result


def _convert(claims: str, ids: Sequence[str]) -> tuple[str, list[str]]:
    # Probe every occurrence with a distinct number through the same parser that
    # validated the draft. Code, escaped examples and image text stay byte-identical.
    matches = list(_MARKER.finditer(claims))
    counter = iter(range(1000000, 1000000 + len(matches)))
    probe = _MARKER.sub(lambda _: f"[{next(counter)}]", claims)
    visible = {number.digits for number in read_markdown(probe).numbers if number.in_text}
    pieces: list[str] = []
    labels: list[str] = []
    position = 0
    for i, match in enumerate(matches, 1000000):
        if str(i) not in visible:
            continue
        n = int(match[1])
        if not 1 <= n <= len(ids):
            raise ChangeSetError("cannot map citation marker")
        label = ids[n - 1]
        labels.append(label)
        pieces.extend((claims[position : match.start()], f"[^{label}]"))
        position = match.end()
    pieces.append(claims[position:])
    if set(labels) != set(ids):
        raise ChangeSetError("no visible claim for one or more sources")
    return "".join(pieces), labels


def render_attribution(
    numbered: str,
    entries: list[dict[str, object]],
    existing: OkfDocument | None,
    bundle: BundleInfo,
    inventory: Inventory | None = None,
) -> tuple[str, list[dict[str, object]]]:
    previous = read_attribution(existing) if existing else None
    if citation_style(bundle, previous) == "numbered":
        return numbered, entries
    layout = read_citations(numbered)
    ids = _stable_ids(entries, existing, bundle, inventory)
    claims, expected = _convert(layout.claims.rstrip(), ids)
    sources: dict[str, dict[str, object]] = {}
    definitions: list[str] = []
    for entry, label in zip(entries, ids, strict=True):
        if label in sources:
            continue
        sources[label] = {**entry, "id": label}
        title = re.sub(r"([\\\[\]<>*_~\x60])", r"\\\1", " ".join(str(entry["title"]).split()))
        resource = str(entry["resource"])
        display = f"[{title}]({resource})" if resource.startswith("/") else title
        definitions.append(f"[^{label}]: {display}")
    result = claims + "\n\n" + "\n".join(definitions)
    footnotes = read_footnotes(result)
    if list(footnotes.references) != expected or Counter(footnotes.definitions) != Counter(
        sources.keys()
    ):
        raise ChangeSetError("footnotes would change claim attribution")
    return result, list(sources.values())
