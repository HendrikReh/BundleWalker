# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Derived evidence at an explicit instant. No result is written into a bundle."""

from __future__ import annotations

import re
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

import yaml

from bundlewalker.domain import OkfDocument
from bundlewalker.errors import ChangeSetError
from bundlewalker.okf.cache import BoundedCache
from bundlewalker.okf.editing import authenticated_text
from bundlewalker.okf.fields import FieldView, items, normalize_fields, parse_okf_instant, text
from bundlewalker.okf.frontmatter import CoreDumper, parse_frontmatter
from bundlewalker.okf.markdown import text_key

CONTENT_DIGEST = "x-bundlewalker-content-sha256"

# Computing one parses the front matter and dumps the page as YAML. The digests are remembered
# by concept, by the bytes of the file and by the body. Costs are estimated bytes of memory.
_CONTENT_DIGESTS = BoundedCache[tuple[str, str, bytes], str](budget=16 * 1024 * 1024)


def content_digest(key: str, values: Mapping[str, object], body: str) -> str:
    """Bind the page identity and content, excluding the growing verification list."""
    metadata = {k: v for k, v in values.items() if k != "verified"}
    canonical = yaml.dump(
        [key, metadata, body], Dumper=CoreDumper, sort_keys=True, allow_unicode=True
    )
    return sha256(canonical.encode()).hexdigest()


def _current_content_digest(document: OkfDocument) -> str:
    """Return the content digest of a page that is still on disk as it was read."""
    # Checked each time: a changed revision must not be confirmed from memory.
    text = authenticated_text(document)
    key = (document.concept_id, document.digest, text_key(document.body))
    digest = _CONTENT_DIGESTS.get(key)
    if digest is None:
        # Hash the original metadata, including fields normalized away by the reader.
        lines = text.splitlines(keepends=True)
        end = next(i for i, line in enumerate(lines[1:], 1) if line.rstrip("\r\n") == "---")
        values = parse_frontmatter("".join(lines[1:end])).mapping
        digest = content_digest(document.concept_id, values, document.body)
        _CONTENT_DIGESTS.put(key, digest, 512 + len(document.concept_id))
    return digest


def document_signals(document: OkfDocument, *, now: datetime) -> Signals:
    fields = normalize_fields(document.metadata.model_extra or {})
    digest = None
    if any(CONTENT_DIGEST in event for event in fields.verified):
        # An unreadable or changed revision cannot substantiate a bound check.
        with suppress(ChangeSetError, OSError, ValueError, RecursionError, yaml.YAMLError):
            digest = _current_content_digest(document)
    return evaluate(fields, now=now, digest=digest)


@dataclass(frozen=True)
class Signals:
    trust: str
    current: int
    historical: int
    status: str
    raw_status: str | None
    freshness: str
    issues: tuple[str, ...]
    bound: bool = False


def lifecycle(raw: object) -> str:
    if not items(raw):
        return "stable"
    return raw if isinstance(raw, str) and raw in {"stable", "draft", "deprecated"} else "unknown"


def evaluate(fields: FieldView, *, now: datetime, digest: str | None = None) -> Signals:
    issues = list(fields.issues)
    cutoff = parse_okf_instant(fields.generated.get("at")) if fields.generated else None
    uncertain = bool(items(fields.raw.get("generated"))) and cutoff is None
    if uncertain:
        issues.append("unknown generation time")
    trust = "unverified"
    current = historical = 0
    bound = False
    # Never fall back to a timestamp-only check after a content-bound review.
    has_bindings = any(CONTENT_DIGEST in event for event in fields.verified)
    for event in fields.verified:
        instant = parse_okf_instant(event.get("at"))
        actor = text(event.get("by"))
        if instant is None or not actor or not re.fullmatch(r"[^\s:/]+(?::|/)\S+", actor):
            issues.append("invalid verification")
        elif (
            uncertain
            or instant > now
            or (cutoff is not None and instant < cutoff)
            or (has_bindings and (digest is None or event.get(CONTENT_DIGEST) != digest))
        ):
            historical += 1
        else:
            current += 1
            bound = has_bindings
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
        trust, current, historical, lifecycle(status), text(status), freshness, tuple(issues), bound
    )
