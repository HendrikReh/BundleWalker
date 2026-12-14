# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import json
import math
import re
from base64 import urlsafe_b64encode
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Literal, TypedDict, cast

from pydantic_ai import Agent, RunContext
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelHTTPError,
    UnexpectedModelBehavior,
    UserError,
)
from pydantic_core import to_jsonable_python

from bundlewalker.domain import OkfMetadata
from bundlewalker.errors import (
    AgentConfigurationError,
    AgentFailure,
    AgentRunError,
    BundleWalkerError,
    ConfigurationError,
    ModelSetupProblem,
    OkfError,
    UsageError,
)
from bundlewalker.okf.documents import document_links
from bundlewalker.okf.repository import ConceptSummary, OkfRepository
from bundlewalker.retrieval import LexicalRetriever

_MODEL_ENVIRONMENT_VARIABLE = "BUNDLEWALKER_MODEL"
_MAX_LIST_ENTRIES = 50
_MAX_SEARCH_RESULTS = 10
_MAX_BODY_CHARACTERS = 64_000
_MISSING_VARIABLE = re.compile(r"Set the `([A-Z][A-Z0-9_]{0,63})` environment variable")
_MAX_SETUP_HINT_CHARACTERS = 240
_MAX_MODEL_LABEL_CHARACTERS = 80


class DirectoryEntry(TypedDict):
    kind: Literal["directory"]
    path: str


class ConceptEntry(TypedDict):
    kind: Literal["concept"]
    concept_id: str
    type: str
    title: str | None
    description: str | None
    tags: list[str]


class ToolError(TypedDict):
    error: str


class ReadResult(TypedDict):
    concept_id: str
    metadata: dict[str, Any]
    body: str
    links: list[str]
    digest: str
    truncated: bool


type ListResult = list[DirectoryEntry | ConceptEntry] | ToolError
type SearchResult = list[ConceptEntry] | ToolError
type ConceptReadResult = ReadResult | ToolError


@dataclass(slots=True)
class AgentDependencies:
    repository: OkfRepository
    retriever: LexicalRetriever
    conventions: str
    root_index: str
    read_ids: set[str] = field(default_factory=set[str])


def resolve_model(explicit_model: str | None, environment: Mapping[str, str]) -> str:
    """Resolve an agent model without reading or mutating process environment state."""
    if explicit_model is not None and (model := explicit_model.strip()):
        return model
    if model := environment.get(_MODEL_ENVIRONMENT_VARIABLE, "").strip():
        return model
    raise ConfigurationError(
        "an agent model is required; pass --model MODEL or set BUNDLEWALKER_MODEL"
    )


def build_agent[AgentT](model: object, factory: Callable[[], AgentT]) -> AgentT:
    """Build an agent and report a model that cannot be set up as a configuration problem.

    Setting a model up reads local configuration and sends nothing, so the agent library's
    own hint is kept for local display: it names the missing variable or package. A failure
    the library does not explain is reported by its type alone.
    """
    try:
        return factory()
    except UserError as exc:
        error = _setup_error(model, exc.message)
    except ImportError as exc:
        error = AgentConfigurationError(
            _cannot_use(model, _one_line(exc.msg or "") or "a provider package is missing"),
            problem=ModelSetupProblem.MISSING_PACKAGE,
        )
    except Exception as exc:
        if isinstance(exc, ValueError) and str(exc).startswith("Unknown provider"):
            error = AgentConfigurationError(
                _cannot_use(model, "the provider is not known"),
                problem=ModelSetupProblem.UNKNOWN_MODEL,
            )
        else:
            error = AgentConfigurationError(
                _cannot_use(model, f"set-up failed with {type(exc).__name__}")
            )
    raise error


async def run_agent[OutputT](
    agent: Agent[AgentDependencies, OutputT],
    prompt: str,
    dependencies: AgentDependencies,
    *,
    model: object,
    failure: str,
) -> OutputT:
    """Run an agent once and return its output.

    A failed run keeps its kind, the name of the exception type and nothing else. A provider
    error can quote the prompt, which holds the user's documents, so neither its text nor its
    traceback may leave this function: the replacement is raised after the handler has ended,
    without cause or context.
    """
    error: BundleWalkerError
    try:
        result = await agent.run(prompt, deps=dependencies)
    except UserError:
        error = AgentConfigurationError(_cannot_use(model, "the agent library refused the run"))
    except Exception as exc:
        error = AgentRunError(f"{failure} ({_failure_label(exc)})", reason=_failure_kind(exc))
    else:
        return result.output
    raise error


def _setup_error(model: object, hint: str) -> AgentConfigurationError:
    variable = _MISSING_VARIABLE.search(hint)
    if variable is not None:
        name = variable.group(1)
        return AgentConfigurationError(
            _cannot_use(model, f"the {name} environment variable is not set"),
            problem=ModelSetupProblem.MISSING_VARIABLE,
            variable=name,
        )
    if hint.startswith("Unknown model"):
        return AgentConfigurationError(
            _cannot_use(model, "the model name is not known"),
            problem=ModelSetupProblem.UNKNOWN_MODEL,
        )
    return AgentConfigurationError(
        _cannot_use(model, _one_line(hint) or "the agent library gave no reason")
    )


def _cannot_use(model: object, problem: str) -> str:
    label = (
        repr(model[:_MAX_MODEL_LABEL_CHARACTERS])
        if isinstance(model, str)
        else type(model).__name__
    )
    return f"agent model {label} cannot be used: {problem}"


def _one_line(text: str) -> str:
    line = " ".join(text.split())
    if len(line) <= _MAX_SETUP_HINT_CHARACTERS:
        return line
    return line[: _MAX_SETUP_HINT_CHARACTERS - 1] + "…"


def _status_code(error: ModelHTTPError) -> int:
    """Return the status code, or 0 if the provider library did not supply a number."""
    status = cast(object, error.status_code)
    return status if isinstance(status, int) else 0


def _failure_label(error: Exception) -> str:
    """Name a failed run by its exception type, and by its status code if it has one."""
    name = type(error).__name__
    if isinstance(error, ModelHTTPError):
        return f"{name}, status {_status_code(error)}"
    return name


def _failure_kind(error: Exception) -> AgentFailure:
    """Classify a failed run by exception type and status code only."""
    if isinstance(error, ModelHTTPError):
        status = _status_code(error)
        if status in {401, 403}:
            return AgentFailure.CREDENTIALS_REJECTED
        if status == 404:
            return AgentFailure.MODEL_NOT_FOUND
        if status == 429:
            return AgentFailure.RATE_LIMITED
        if status >= 500:
            return AgentFailure.PROVIDER_FAILED
        return AgentFailure.REQUEST_REJECTED
    if isinstance(error, (ModelAPIError, TimeoutError, ConnectionError)):
        return AgentFailure.PROVIDER_UNREACHABLE
    if isinstance(error, UnexpectedModelBehavior):
        return AgentFailure.OUTPUT_REJECTED
    return AgentFailure.UNKNOWN


def list_concepts(
    ctx: RunContext[AgentDependencies],
    path: str = "",
) -> ListResult:
    """List at most 50 immediate wiki entries below a safe relative directory.

    Args:
        ctx: The current agent run context.
        path: A wiki-relative directory without an absolute path or ``..`` traversal.
    """
    try:
        concepts = ctx.deps.repository.list(path)
        directories = _child_directories(ctx.deps.repository, path)
    except OkfError as exc:
        return _tool_error(exc)

    entries: list[DirectoryEntry | ConceptEntry] = [
        DirectoryEntry(kind="directory", path=directory) for directory in directories
    ]
    entries.extend(_summary_entry(summary) for summary in concepts)
    return entries[:_MAX_LIST_ENTRIES]


def search_concepts(
    ctx: RunContext[AgentDependencies],
    query: str,
    type: str | None = None,
    limit: int = _MAX_SEARCH_RESULTS,
) -> SearchResult:
    """Search wiki metadata and return at most ten ranked concept summaries.

    Args:
        ctx: The current agent run context.
        query: Text to match against concept metadata and bodies.
        type: An optional exact OKF concept type filter.
        limit: Requested result count; values above ten are capped at ten.
    """
    if limit < 1:
        return ToolError(error="search limit must be at least 1")
    bounded_limit = min(limit, _MAX_SEARCH_RESULTS)
    try:
        summaries = ctx.deps.retriever.search(query, type, bounded_limit)
    except (OkfError, UsageError) as exc:
        return _tool_error(exc)
    return [_summary_entry(summary) for summary in summaries]


def read_concept(
    ctx: RunContext[AgentDependencies],
    concept_id: str,
) -> ConceptReadResult:
    """Read one safe wiki concept, capped at 64,000 body characters.

    Binary values in permissive metadata extras become URL-safe Base64 text. Non-finite
    floats become stable strings, and unordered sets become canonically sorted arrays.

    Args:
        ctx: The current agent run context.
        concept_id: A wiki-relative concept ID without ``.md``, absolute paths, or traversal.
    """
    try:
        document = ctx.deps.repository.get(concept_id)
    except OkfError as exc:
        return _tool_error(exc)

    try:
        body = document.body[:_MAX_BODY_CHARACTERS]
        result = ReadResult(
            concept_id=document.concept_id,
            metadata=metadata_for_agent(document.metadata),
            body=body,
            links=list(document_links(document)),
            digest=document.digest,
            truncated=len(document.body) > len(body),
        )
        json.dumps(result, ensure_ascii=True, allow_nan=False)
    except Exception:
        return ToolError(error=f"concept could not be serialized: {concept_id}")

    ctx.deps.read_ids.add(document.concept_id)
    return result


read_tools = (list_concepts, search_concepts, read_concept)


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


def _summary_entry(summary: ConceptSummary) -> ConceptEntry:
    return ConceptEntry(
        kind="concept",
        concept_id=summary.concept_id,
        type=summary.type,
        title=summary.title,
        description=summary.description,
        tags=list(summary.tags),
    )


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


def _child_directories(repository: OkfRepository, directory: str) -> list[str]:
    parent = PurePosixPath("." if directory in {"", "."} else directory)
    children: set[str] = set()
    for document in repository.scan().values():
        document_parent = PurePosixPath(document.concept_id).parent
        try:
            relative_parent = document_parent.relative_to(parent)
        except ValueError:
            continue
        if relative_parent.parts:
            children.add((parent / relative_parent.parts[0]).as_posix())
    return sorted(children)


def _tool_error(exc: OkfError | UsageError) -> ToolError:
    return ToolError(error=str(exc))
