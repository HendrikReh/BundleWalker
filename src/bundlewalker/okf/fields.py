# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read flexible OKF field shapes without changing the source mapping."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast


def items(value: object) -> tuple[object, ...]:
    if value is None or value == "":
        return ()
    if isinstance(value, list):
        return tuple(cast(list[object], value))
    return (value,)


def text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


@dataclass(frozen=True, slots=True)
class FieldView:
    raw: Mapping[str, object]
    tags: tuple[str, ...]
    sources: tuple[Mapping[str, object], ...]
    verified: tuple[Mapping[str, object], ...]
    parameters: tuple[Mapping[str, object], ...]
    generated: Mapping[str, object] | None
    issues: tuple[str, ...]


def normalize_fields(raw: Mapping[str, object]) -> FieldView:
    issues: list[str] = []

    def entries(field: str, *required: str) -> tuple[Mapping[str, object], ...]:
        result: list[Mapping[str, object]] = []
        for i, value in enumerate(items(raw.get(field))):
            if isinstance(value, dict):
                entry = cast(dict[str, object], value)
                if all(
                    bool(items(entry.get(k))) if k == "at" else bool(text(entry.get(k)))
                    for k in required
                ):
                    result.append(entry)
                    continue
            issues.append(f"{field}[{i}] requires {', '.join(required)}")
        return tuple(result)

    raw_tags = items(raw.get("tags"))
    tags = tuple(v for v in raw_tags if isinstance(v, str) and v)
    if len(tags) != len(raw_tags):
        issues.append("invalid tag")
    generated = raw.get("generated")
    generation = None
    if isinstance(generated, dict) and text(cast(dict[str, object], generated).get("by")):
        generation = cast(dict[str, object], generated)
    elif items(raw.get("generated")):
        issues.append("generated requires by")
    return FieldView(
        raw,
        tags,
        entries("sources", "resource"),
        entries("verified", "by", "at"),
        entries("parameters", "name", "type"),
        generation,
        tuple(issues),
    )
