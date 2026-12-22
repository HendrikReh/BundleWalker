# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""OKF v0.3 bundle metadata and provenance values that BundleWalker produces."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import cast

from bundlewalker import __version__
from bundlewalker.domain import OkfMetadata

OKF_VERSION = "0.3"
GENERATED_FIELD = "generated"
SOURCES_FIELD = "sources"
RAW_LINES_FIELD = "x-bundlewalker-raw-lines"
SOURCE_RESOURCE_PREFIX = "urn:bundlewalker:source:sha256:"

# Frontmatter that BundleWalker rewrites on every accepted write of a concept. A replacement
# must not carry these keys over from the page it replaces: they describe content that is gone.
PRODUCER_OWNED_FIELDS = frozenset({GENERATED_FIELD, SOURCES_FIELD, "usage_window"})


def producer_actor() -> str:
    """Return BundleWalker's OKF actor in the ``<producer>/<version>`` form."""
    return f"bundlewalker/{__version__ or 'unknown'}"


def format_timestamp(value: datetime) -> str:
    """Render one instant as an RFC 3339 date-time in UTC."""
    aware = value if value.utcoffset() is not None else value.replace(tzinfo=UTC)
    return aware.astimezone(UTC).isoformat().replace("+00:00", "Z")


def generated_record(*, by: str, at: datetime) -> dict[str, str]:
    """Build the ``generated`` mapping for content written at one instant."""
    return {"by": by, "at": format_timestamp(at)}


def recorded_generator(metadata: OkfMetadata) -> str | None:
    """Return a concept's ``generated.by`` actor, or ``None`` when it records none."""
    generated = (metadata.model_extra or {}).get(GENERATED_FIELD)
    if not isinstance(generated, Mapping):
        return None
    actor = cast(Mapping[object, object], generated).get("by")
    return actor if isinstance(actor, str) and actor else None
