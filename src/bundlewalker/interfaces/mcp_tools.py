# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Low-level MCP tool definitions and workspace-application dispatch."""

import logging
import unicodedata
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import jsonschema
from jsonschema.protocols import Validator
from jsonschema.validators import validator_for
from mcp import types
from mcp.server.lowlevel.server import Server
from pydantic import BaseModel, ValidationError

from bundlewalker.application import (
    ApplicationError,
    ApplicationErrorCode,
    ConceptSearchResult,
    IngestionResult,
    InlineSource,
    LintResult,
    MutationResult,
    PendingReviewResult,
    RefreshResult,
    ReviewResult,
    SynthesisResult,
    WorkspaceApplication,
    WorkspaceStatus,
    audit,
    capture_usage,
)
from bundlewalker.application.access import Access
from bundlewalker.application.agent_access import AgentReader
from bundlewalker.interfaces.mcp_schemas import (
    HANDOFF_SPEC,
    READER_TOOL_SPECS,
    TOOL_SPECS,
    AgentSearchInput,
    AskInput,
    EmptyInput,
    EvidenceInput,
    HandoffInput,
    HandoffResult,
    LintInput,
    PrepareIngestionInput,
    PrepareRefreshInput,
    PrepareSynthesisInput,
    ReadConceptInput,
    ReviewIdInput,
    SearchInput,
    ToolSpec,
)

logger = logging.getLogger(__name__)

_MAX_TEXT_LINE_CHARACTERS = 1_024


@dataclass(frozen=True, slots=True)
class _Handler[TargetT]:
    """What answers a tool, and the input that it takes."""

    input_model: type[BaseModel]
    call: Callable[[TargetT, BaseModel], Awaitable[types.CallToolResult]]


def _handler[TargetT, InputT: BaseModel](
    input_model: type[InputT],
    answer: Callable[[TargetT, InputT], Awaitable[types.CallToolResult]],
) -> _Handler[TargetT]:
    """Pair a handler with its input model, so that a type checker can compare the two."""

    async def call(target: TargetT, tool_input: BaseModel) -> types.CallToolResult:
        if not isinstance(tool_input, input_model):
            raise TypeError(f"expected {input_model.__name__}")
        return await answer(target, tool_input)

    return _Handler(input_model, call)


@dataclass(frozen=True, slots=True)
class _Tool[TargetT]:
    """One tool with everything that does not change between calls."""

    definition: types.Tool
    validator: Validator
    handler: _Handler[TargetT]

    def validated(self, arguments: dict[str, Any]) -> BaseModel:
        """Check arguments against the advertised schema, and then parse them."""
        self.validator.validate(arguments)
        return self.handler.input_model.model_validate(arguments)


def _tools[TargetT](
    specs: tuple[ToolSpec, ...], handlers: Mapping[str, _Handler[TargetT]]
) -> dict[str, _Tool[TargetT]]:
    """Build each schema once, and refuse a tool without a handler for its input."""
    tools: dict[str, _Tool[TargetT]] = {}
    for spec in specs:
        handler = handlers[spec.name]
        if handler.input_model is not spec.input_model:
            raise TypeError(f"the handler of {spec.name} takes another input")
        schema = spec.input_model.model_json_schema()
        validator = validator_for(schema)
        validator.check_schema(schema)
        tools[spec.name] = _Tool(
            definition=types.Tool(
                name=spec.name,
                title=spec.title,
                description=spec.description,
                inputSchema=schema,
                outputSchema=spec.output_model.model_json_schema(),
                annotations=spec.annotations,
            ),
            validator=validator(schema),
            handler=handler,
        )
    return tools


def _session_tool[T](tool: _Tool[T], access: Access) -> _Tool[T]:
    """Build the schema and validator together without changing another session's tools."""
    if (
        access.role in {"reader", "legacy"}
        or "model" not in tool.definition.inputSchema["properties"]
    ):
        return tool
    definition = tool.definition.model_copy(deep=True)
    schema = definition.inputSchema
    props = schema["properties"]
    if definition.name == "lint" and not access.grants.semantic:
        props.clear()
        definition.description = "Run deterministic offline lint."
        definition.annotations = types.ToolAnnotations(
            readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
        )
    elif not access.grants.models:
        del props["model"]
    else:
        props["model"] = {"type": "string", "enum": sorted(access.grants.models)}
        if not access.grants.configured:
            if definition.name == "lint":
                schema["if"] = {
                    "properties": {"semantic": {"const": True}},
                    "required": ["semantic"],
                }
                schema["then"] = {"required": ["model"]}
            else:
                schema.setdefault("required", []).append("model")
    validator = validator_for(schema)
    validator.check_schema(schema)
    return _Tool(definition, validator(schema), tool.handler)


def register_mcp_tools(
    server: Server[None],
    application: WorkspaceApplication,
    reader: AgentReader | None = None,
    *,
    access: Access,
) -> None:
    """Register static definitions and the workspace-bound tool dispatcher."""

    tools = {
        name: _session_tool(tool, access)
        for name, tool in _APPLICATION_TOOLS.items()
        if reader is None and access.permits(name)
    }

    async def _list_tools() -> list[types.Tool]:
        if reader is not None:
            return [tool.definition for tool in _READER_TOOLS.values()]
        return [tool.definition for tool in tools.values()]

    async def _call_tool(
        name: str,
        arguments: dict[str, Any],
    ) -> types.CallToolResult:
        if reader is not None:
            return await _dispatch_reader(reader, _READER_TOOLS.get(name), arguments)
        with audit.via("mcp"), capture_usage() as usage:
            if name not in tools:
                await audit.record("denied", "denied")
                return _unknown_tool_result()
            result = await _dispatch_tool(server, application, tools[name], arguments, access)
            if usage:
                result.meta = {"bundlewalker/usage": usage}
            return result

    server.list_tools()(_list_tools)
    server.call_tool(validate_input=False)(_call_tool)


def success_result(model: BaseModel, text: str) -> types.CallToolResult:
    """Build one successful tool result with text and validated structured data."""
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        structuredContent=model.model_dump(mode="json"),
        isError=False,
    )


def error_result(error: ApplicationError) -> types.CallToolResult:
    """Build one bounded application-error tool result."""
    payload = {
        "error": {
            "code": error.code.value,
            "message": error.safe_message,
            "retryable": error.retryable,
            "review_id": error.review_id,
        }
    }
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=error.safe_message)],
        structuredContent=payload,
        isError=True,
    )


async def report_progress(
    server: Server[None],
    token: str | int | None,
    progress: float,
    message: str,
) -> None:
    """Send one standard MCP progress notification when the client supplied a token."""
    if token is None:
        return
    await server.request_context.session.send_progress_notification(
        progress_token=token,
        progress=progress,
        total=1.0,
        message=message,
    )


async def _dispatch_reader(
    reader: AgentReader, tool: _Tool[AgentReader] | None, arguments: dict[str, Any]
) -> types.CallToolResult:
    if tool is None:
        return _unknown_tool_result()
    try:
        try:
            request = tool.validated(arguments)
        except (jsonschema.ValidationError, ValidationError):
            return error_result(
                ApplicationError(ApplicationErrorCode.INVALID_INPUT, "invalid tool input")
            )
        return await tool.handler.call(reader, request)
    except ApplicationError as error:
        return error_result(error)
    except Exception:
        logger.exception("Unexpected failure in agent reader")
        return error_result(
            ApplicationError(ApplicationErrorCode.WORKSPACE_ERROR, "Agent read failed")
        )


async def _dispatch_tool(
    server: Server[None],
    application: WorkspaceApplication,
    tool: _Tool[WorkspaceApplication],
    arguments: dict[str, Any],
    access: Access,
) -> types.CallToolResult:
    name = tool.definition.name
    try:
        try:
            tool_input = tool.validated(arguments)
        except (jsonschema.ValidationError, ValidationError):
            await audit.record("denied", "denied")
            return error_result(
                ApplicationError(
                    ApplicationErrorCode.INVALID_INPUT,
                    "invalid tool input",
                )
            )

        if access.role != "legacy":
            try:
                _authorize_provider(tool_input, access)
            except ApplicationError:
                await audit.record("denied", "denied")
                raise
        progress_messages = _progress_messages(name, tool_input)
        progress_token = _request_progress_token(server)
        if progress_messages is not None:
            await report_progress(server, progress_token, 0.0, progress_messages[0])

        result = await tool.handler.call(application, tool_input)

        if progress_messages is not None:
            try:
                await report_progress(server, progress_token, 1.0, progress_messages[1])
            except Exception:
                logger.exception(
                    "Failed to send final progress for BundleWalker tool %s",
                    name,
                )
        return result
    except ApplicationError as error:
        return error_result(error)
    except Exception:
        logger.exception("Unexpected failure while calling BundleWalker tool %s", name)
        return error_result(
            ApplicationError(
                ApplicationErrorCode.WORKSPACE_ERROR,
                "BundleWalker operation failed",
            )
        )


def _authorize_provider(request: BaseModel, access: Access) -> None:
    if isinstance(request, LintInput) and not request.semantic:
        if request.model is not None:
            raise ApplicationError(
                ApplicationErrorCode.INVALID_INPUT, "Offline lint takes no model."
            )
        return
    if isinstance(request, (AskInput, PrepareIngestionInput, PrepareRefreshInput, LintInput)):
        request.model = access.grants.select(
            request.model,
            source=isinstance(request, PrepareIngestionInput),
            semantic=isinstance(request, LintInput),
        )


@audit.observed("request_review_decision")
async def _handoff(
    application: WorkspaceApplication, request: HandoffInput
) -> types.CallToolResult:
    review = await application.get_pending_review()
    if not review or review.review_id != request.review_id:
        raise ApplicationError(
            ApplicationErrorCode.REVIEW_ID_MISMATCH, "This review is no longer pending."
        )
    if request.action == "apply" and review.status == "stale":
        raise ApplicationError(
            ApplicationErrorCode.REVIEW_STALE, "Stale review. Only the owner can discard it."
        )
    result = HandoffResult(
        review_id=review.review_id, action=request.action, status=review.status.value
    )
    return success_result(
        result,
        f"Owner decision required for {review.review_id}. No action taken. "
        "Inspect the complete diff with bundlewalker review show or in the cockpit. "
        f"Requested action is {request.action}. Confirm the exact ID before deciding.",
    )


async def _workspace_status(
    application: WorkspaceApplication, _: EmptyInput
) -> types.CallToolResult:
    status = await application.status()
    return success_result(status, _render_workspace_status(status))


async def _concept_evidence(
    application: WorkspaceApplication, request: EvidenceInput
) -> types.CallToolResult:
    evidence = await application.evidence(tuple(request.concept_ids))
    return success_result(evidence, evidence.model_dump_json())


async def _search_concepts(
    application: WorkspaceApplication, request: SearchInput
) -> types.CallToolResult:
    result = await application.search_concepts(
        request.query,
        concept_type=request.concept_type,
        limit=request.limit,
        current_only=request.current_only,
    )
    return success_result(result, _render_search_results(result))


async def _ask(application: WorkspaceApplication, request: AskInput) -> types.CallToolResult:
    answer = await application.ask(
        request.question,
        current_only=request.current_only,
        explicit_model=request.model,
    )
    return success_result(answer, answer.markdown)


async def _lint(application: WorkspaceApplication, request: LintInput) -> types.CallToolResult:
    lint = await application.lint(semantic=request.semantic, explicit_model=request.model)
    return success_result(lint, _render_lint(lint))


async def _prepare_ingestion(
    application: WorkspaceApplication, request: PrepareIngestionInput
) -> types.CallToolResult:
    ingestion = await application.prepare_ingestion(
        InlineSource(source_name=request.source_name, content=request.content),
        explicit_model=request.model,
    )
    return success_result(ingestion, _render_ingestion(ingestion))


async def _prepare_synthesis(
    application: WorkspaceApplication, request: PrepareSynthesisInput
) -> types.CallToolResult:
    synthesis = await application.prepare_synthesis(
        request.question,
        current_only=request.current_only,
        explicit_model=request.model,
    )
    return success_result(synthesis, _render_synthesis(synthesis))


async def _prepare_refresh(
    application: WorkspaceApplication, request: PrepareRefreshInput
) -> types.CallToolResult:
    refresh = await application.prepare_refresh(
        request.instruction,
        request.concept_id,
        current_only=request.current_only,
        explicit_model=request.model,
    )
    return success_result(refresh, _render_refresh(refresh))


async def _get_pending_review(
    application: WorkspaceApplication, _: EmptyInput
) -> types.CallToolResult:
    review = await application.get_pending_review()
    text = "No pending review." if review is None else render_pending_review(review)
    return success_result(PendingReviewResult(review=review), text)


async def _apply_review(
    application: WorkspaceApplication, request: ReviewIdInput
) -> types.CallToolResult:
    mutation = await application.apply_review(request.review_id)
    return success_result(mutation, _render_mutation(mutation))


async def _discard_review(
    application: WorkspaceApplication, request: ReviewIdInput
) -> types.CallToolResult:
    mutation = await application.discard_review(request.review_id)
    return success_result(mutation, _render_mutation(mutation))


async def _read_search(reader: AgentReader, request: AgentSearchInput) -> types.CallToolResult:
    result = await reader.search(
        request.query,
        request.concept_type,
        request.limit,
        current_only=request.current_only,
        verified_only=request.verified_only,
    )
    return success_result(result, result.model_dump_json())


async def _read_concept(reader: AgentReader, request: ReadConceptInput) -> types.CallToolResult:
    result = await reader.read(request.concept_id)
    return success_result(result, result.model_dump_json())


async def _read_evidence(reader: AgentReader, request: EvidenceInput) -> types.CallToolResult:
    result = await reader.evidence(request.concept_ids)
    return success_result(result, result.model_dump_json())


_APPLICATION_TOOLS = _tools(
    (*TOOL_SPECS, HANDOFF_SPEC),
    {
        "request_review_decision": _handler(HandoffInput, _handoff),
        "workspace_status": _handler(EmptyInput, _workspace_status),
        "search_concepts": _handler(SearchInput, _search_concepts),
        "concept_evidence": _handler(EvidenceInput, _concept_evidence),
        "ask": _handler(AskInput, _ask),
        "lint": _handler(LintInput, _lint),
        "prepare_ingestion": _handler(PrepareIngestionInput, _prepare_ingestion),
        "prepare_synthesis": _handler(PrepareSynthesisInput, _prepare_synthesis),
        "prepare_refresh": _handler(PrepareRefreshInput, _prepare_refresh),
        "get_pending_review": _handler(EmptyInput, _get_pending_review),
        "apply_review": _handler(ReviewIdInput, _apply_review),
        "discard_review": _handler(ReviewIdInput, _discard_review),
    },
)
_READER_TOOLS = _tools(
    READER_TOOL_SPECS,
    {
        "search_concepts": _handler(AgentSearchInput, _read_search),
        "read_concept": _handler(ReadConceptInput, _read_concept),
        "concept_evidence": _handler(EvidenceInput, _read_evidence),
    },
)


def _request_progress_token(server: Server[None]) -> str | int | None:
    meta = server.request_context.meta
    if meta is None:
        return None
    return meta.progressToken


def _progress_messages(name: str, tool_input: BaseModel) -> tuple[str, str] | None:
    messages = {
        "ask": ("Answering workspace question", "Answered workspace question"),
        "search_concepts": ("Searching concepts", "Completed search"),
        "concept_evidence": ("Checking evidence", "Checked evidence"),
        "lint": ("Checking workspace", "Completed workspace checks"),
        "prepare_ingestion": ("Preparing ingestion review", "Prepared ingestion review"),
        "prepare_synthesis": ("Preparing synthesis review", "Prepared synthesis review"),
        "prepare_refresh": ("Preparing refresh review", "Prepared refresh review"),
    }
    if isinstance(tool_input, LintInput) and tool_input.semantic:
        return ("Running semantic lint", "Completed semantic lint")
    return messages.get(name)


def _render_ingestion(result: IngestionResult) -> str:
    if result.review is None:
        return "Source is already present; no review was created."
    return _render_prepared_review("Ingestion Review", result.review)


def _render_synthesis(result: SynthesisResult) -> str:
    return _render_prepared_review("Synthesis Review", result.review)


def _render_refresh(result: RefreshResult) -> str:
    if result.review is None:
        return _bounded_line(f"Synthesis is already current: {result.concept_id}")
    return _render_prepared_review("Refresh Review", result.review)


def _render_prepared_review(title: str, review: ReviewResult) -> str:
    return (
        f"# {title}\n\n"
        f"- Review ID: `{review.review_id}`\n"
        f"- Summary: {review.summary}\n"
        f"- Review resource: {review.resource_uri}\n\n"
        f"## Diff\n\n{review.diff}"
    )


def _render_mutation(result: MutationResult) -> str:
    return _bounded_line(f"Review {result.review_id} was {result.status}.")


def _unknown_tool_result() -> types.CallToolResult:
    return error_result(
        ApplicationError(
            ApplicationErrorCode.INVALID_INPUT,
            "unknown or unsupported tool",
        )
    )


def _render_workspace_status(status: WorkspaceStatus) -> str:
    concepts = ", ".join(
        f"{_bounded_line(concept_type)}={count}"
        for concept_type, count in sorted(status.concept_counts.items())
    )
    lines = [
        f"Workspace: {_bounded_line(status.display_name)}",
        f"Configuration version: {status.config_version}",
        _bounded_line(f"Concepts: {concepts or 'none'}"),
    ]
    if status.pending_review is None:
        lines.append("Pending review: none")
    else:
        review = status.pending_review
        lines.append(
            _bounded_line(
                "Pending review: "
                f"{review.review_id} ({review.kind}, {review.status}) - {review.summary}"
            )
        )
    if status.invalid_documents > 0:
        lines.append(
            f"Invalid documents: {status.invalid_documents} "
            "(left out of results; the lint tool names them)"
        )
    return "\n".join(lines)


def _render_search_results(result: ConceptSearchResult) -> str:
    if not result.items:
        return "No matching concepts."
    return "\n".join(_bounded_line(f"{item.concept_id} - {item.title}") for item in result.items)


def _render_lint(result: LintResult) -> str:
    if not result.findings:
        return "No lint findings."
    return "\n".join(
        _bounded_line(f"[{finding.severity}] {finding.code} ({finding.origin}): {finding.message}")
        for finding in result.findings
    )


def render_pending_review(review: ReviewResult) -> str:
    """Render the pending review, the same for the tool and for the resource."""
    return (
        "# Pending Review\n\n"
        f"- Review ID: `{review.review_id}`\n"
        f"- Kind: {review.kind}\n"
        f"- Status: {review.status}\n"
        f"- Summary: {review.summary}\n\n"
        f"## Diff\n\n{review.diff}"
    )


def _bounded_line(value: str) -> str:
    sanitized = "".join(
        " " if unicodedata.category(character) == "Cc" else character for character in value
    )
    line = " ".join(sanitized.split())
    if len(line) <= _MAX_TEXT_LINE_CHARACTERS:
        return line
    return line[: _MAX_TEXT_LINE_CHARACTERS - 1] + "…"
