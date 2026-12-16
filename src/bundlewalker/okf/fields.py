# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Read flexible OKF field shapes without changing the source mapping."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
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


_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_INSTANT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-5][0-9]:[0-5][0-9](?:\.[0-9]+)?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def parse_okf_instant(value: object) -> datetime | None:
    """Compare dates at midnight UTC. A date-time always needs an offset."""
    try:
        if isinstance(value, str):
            if _DATE.fullmatch(value):
                value = date.fromisoformat(value)
            elif _INSTANT.fullmatch(value):
                value = datetime.fromisoformat(value.upper())
            else:
                return None
        if isinstance(value, datetime):
            return value.astimezone(UTC) if value.utcoffset() is not None else None
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day, tzinfo=UTC)
    except (ValueError, OverflowError):
        return None
    return None
