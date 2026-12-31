# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What an agent is given and what names its model.

Nothing here needs the model library. It takes most of a second to import, so a command that
runs no model must not import it: see ``bundlewalker.agents.runtime``.
"""

from __future__ import annotations

import asyncio
import json
import math
import sys
from base64 import urlsafe_b64encode
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import import_module, resources
from typing import TYPE_CHECKING, Any, cast

from pydantic_core import to_jsonable_python

from bundlewalker.agents.budget import RunLimits
from bundlewalker.domain import OkfMetadata
from bundlewalker.errors import ConfigurationError
from bundlewalker.evidence import ResolvedCitation
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.retrieval import LexicalRetriever

if TYPE_CHECKING:
    from pydantic_ai.models import KnownModelName, Model

type AgentModel = Model | KnownModelName | str
"""A model: its name, such as ``provider:model``, or a model object of the model library."""

_MODEL_ENVIRONMENT_VARIABLE = "BUNDLEWALKER_MODEL"
_RUNTIME = "bundlewalker.agents.runtime"


@dataclass(slots=True)
class AgentDependencies:
    repository: OkfRepository
    retriever: LexicalRetriever
    conventions: str
    root_index: str
    read_ids: set[str] = field(default_factory=set[str])
    current_only: bool = False
    as_of: datetime = field(default_factory=lambda: datetime.now(UTC))
    clock: Callable[[], datetime] | None = None
    limits: RunLimits = field(default_factory=RunLimits)
    # Retain both revisions if the same page changes between successful tool reads.
    read_revisions: set[tuple[str, str]] = field(default_factory=set[tuple[str, str]])
    supporting_revisions: set[tuple[str, str]] = field(default_factory=set[tuple[str, str]])
    resolutions: set[ResolvedCitation] = field(default_factory=set[ResolvedCitation])
    passages: dict[tuple[str, str], list[tuple[int, int]]] = field(
        default_factory=dict[tuple[str, str], list[tuple[int, int]]]
    )
    lengths: dict[tuple[str, str], int] = field(default_factory=dict[tuple[str, str], int])

    def instant(self) -> datetime:
        """One evaluation time per tool request, including calls during a long model run."""
        return self.clock() if self.clock else self.as_of

    def record(self, key: str, digest: str, start: int, end: int, length: int) -> None:
        revision = key, digest
        self.read_ids.add(key)
        self.read_revisions.add(revision)
        self.lengths[revision] = length
        ranges = self.passages.setdefault(revision, [])
        merged: list[tuple[int, int]] = []
        for left, right in sorted([*ranges, (start, end)]):
            if merged and left <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
            else:
                merged.append((left, right))
        self.passages[revision] = merged

    def covered(self, key: str, digest: str) -> bool:
        revision = key, digest
        return revision in self.lengths and self.passages[revision] == [(0, self.lengths[revision])]

    @property
    def complete_ids(self) -> frozenset[str]:
        incomplete = {k for k, d in self.read_revisions if not self.covered(k, d)}
        return frozenset(self.read_ids - incomplete)


def resolve_model(explicit_model: str | None, environment: Mapping[str, str]) -> str:
    """Resolve an agent model without reading or mutating process environment state."""
    if explicit_model is not None and (model := explicit_model.strip()):
        return model
    if model := environment.get(_MODEL_ENVIRONMENT_VARIABLE, "").strip():
        return model
    raise ConfigurationError(
        "an agent model is required; pass --model MODEL or set BUNDLEWALKER_MODEL"
    )


async def import_model_library() -> None:
    """Import the model library before an agent is built, without holding the event loop.

    An agent is built and run on the event loop. A server answers every request on that
    loop, and the first run of a process would keep all of them waiting while the library is
    imported. A worker thread imports it instead.
    """
    if _RUNTIME not in sys.modules:
        await asyncio.to_thread(import_module, _RUNTIME)


def read_prompt(name: str) -> str:
    return resources.files("bundlewalker.agents.prompts").joinpath(name).read_text(encoding="utf-8")


def counted(text: str) -> dict[str, int | str]:
    return {"character_count": len(text), "content": text}


def workspace_context(dependencies: AgentDependencies) -> dict[str, Any]:
    """Return the part of a payload that every agent gets."""
    return {
        "workspace_conventions": counted(dependencies.conventions),
        "root_index": counted(dependencies.root_index),
    }


def frame_untrusted_data(payload: Mapping[str, Any]) -> str:
    """Encode protected-context payloads without executable delimiter tokens."""
    serialized = json.dumps(
        payload,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    escaped = serialized.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    return f"UNTRUSTED_DATA_JSON_V1\n{escaped}"


def metadata_for_agent(metadata: OkfMetadata) -> dict[str, Any]:
    """Recursively normalize permissive metadata into deterministic JSON values."""
    value = _normalize_json_value(metadata.model_dump(mode="python"))
    if not isinstance(value, dict):
        raise TypeError("metadata serialization must produce an object")
    return cast(dict[str, Any], value)


def _normalize_json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    if isinstance(value, bytes):
        return urlsafe_b64encode(value).decode("ascii")
    if isinstance(value, Mapping):
        return _normalize_json_mapping(cast(Mapping[Any, Any], value))
    if isinstance(value, (set, frozenset)):
        unordered = cast(set[Any] | frozenset[Any], value)
        items = [_normalize_json_value(item) for item in unordered]
        return sorted(items, key=_canonical_json)
    if isinstance(value, (list, tuple)):
        sequence = cast(list[Any] | tuple[Any, ...], value)
        return [_normalize_json_value(item) for item in sequence]

    converted = to_jsonable_python(value, bytes_mode="base64", inf_nan_mode="strings")
    if converted is value:
        raise TypeError(f"unsupported metadata value: {type(value).__name__}")
    return _normalize_json_value(converted)


def _normalize_json_key(value: Any) -> str | int | float | bool | None:
    normalized = _normalize_json_value(value)
    if normalized is None or isinstance(normalized, (str, bool, int, float)):
        return normalized
    return _canonical_json(normalized)


def _normalize_json_mapping(mapping: Mapping[Any, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    member_names: set[str] = set()
    for raw_key, raw_value in mapping.items():
        key = _normalize_json_key(raw_key)
        member_name = _json_member_name(key)
        if member_name in member_names:
            raise ValueError(f"duplicate canonical JSON metadata key: {member_name}")
        member_names.add(member_name)
        result[member_name] = _normalize_json_value(raw_value)
    return result


def _json_member_name(value: str | int | float | bool | None) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value, allow_nan=False, ensure_ascii=True, separators=(",", ":"))


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
