# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Derived evidence at an explicit instant. No result is written into a bundle."""

import re
from dataclasses import dataclass
from datetime import datetime

from bundlewalker.okf.fields import FieldView, items, parse_okf_instant, text


@dataclass(frozen=True)
class Signals:
    trust: str
    current: int
    historical: int
    status: str
    raw_status: str | None
    freshness: str
    issues: tuple[str, ...]


def lifecycle(raw: object) -> str:
    if not items(raw):
        return "stable"
    return raw if isinstance(raw, str) and raw in {"stable", "draft", "deprecated"} else "unknown"


def evaluate(fields: FieldView, *, now: datetime) -> Signals:
    issues = list(fields.issues)
    cutoff = parse_okf_instant(fields.generated.get("at")) if fields.generated else None
    uncertain = bool(items(fields.raw.get("generated"))) and cutoff is None
    if uncertain:
        issues.append("unknown generation time")
    trust = "unverified"
    current = historical = 0
    for event in fields.verified:
        instant = parse_okf_instant(event.get("at"))
        actor = text(event.get("by"))
        if instant is None or not actor or not re.fullmatch(r"[^\s:/]+(?::|/)\S+", actor):
            issues.append("invalid verification")
        elif uncertain or (cutoff is not None and instant < cutoff):
            historical += 1
        else:
            current += 1
            if actor.startswith("human:"):
                trust = "human-reviewed"
            elif trust == "unverified":
                trust = "machine-confirmed"
    deadline = fields.raw.get("stale_after")
    at = parse_okf_instant(deadline)
    if at is None:
        freshness = "malformed" if items(deadline) else "unknown"
    else:
        freshness = "stale" if now >= at else "fresh"
    status = fields.raw.get("status")
    return Signals(
        trust, current, historical, lifecycle(status), text(status), freshness, tuple(issues)
    )
