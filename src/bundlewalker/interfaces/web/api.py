# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Capability-shaped JSON routes for the local web interface."""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from functools import wraps
from json import JSONDecodeError
from pathlib import Path
from tempfile import TemporaryFile
from typing import BinaryIO, Final

from pydantic import BaseModel, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from bundlewalker.application import (
    MAX_CONCEPT_PAGE_SIZE,
    ApplicationError,
    ApplicationErrorCode,
    InlineSource,
    WorkspaceApplication,
    bundle_copy,
    capture,
    exchange,
    maintenance,
    managed,
)
from bundlewalker.application import explorer as ex
from bundlewalker.application.about import About
from bundlewalker.application.administration import Workspace
from bundlewalker.application.bookmarks import WorkspaceManager
from bundlewalker.domain import is_concept_id
from bundlewalker.interfaces.web import contracts as dto
from bundlewalker.interfaces.web.contracts import (
    WebAddBookmarkRequest,
    WebAskRequest,
    WebBookmark,
    WebBookmarkRequest,
    WebBookmarksResponse,
    WebCreateWorkspaceRequest,
    WebCreateWorkspaceResponse,
    WebEditBookmarkRequest,
    WebEvidenceRequest,
    WebEvidenceResponse,
    WebIngestionRequest,
    WebLintRequest,
    WebPickDirectoryRequest,
    WebPickDirectoryResponse,
    WebRefreshRequest,
    WebRelationshipResponse,
    WebSynthesisRequest,
    to_web_answer,
    to_web_concept,
    to_web_concept_page,
    to_web_ingestion,
    to_web_lint,
    to_web_mutation,
    to_web_refresh,
    to_web_review,
    to_web_search,
    to_web_synthesis,
    to_web_workspace,
)
from bundlewalker.interfaces.web.errors import map_application_error
from bundlewalker.interfaces.web.folder_picker import choose_workspace_directory

_DEFAULT_SEARCH_LIMIT: Final = 10
_MAX_SEARCH_LIMIT: Final = 10

type _Handler = Callable[[Request], Awaitable[Response]]


def _bounded(handler: _Handler) -> _Handler:
    """Answer every application failure of a route with its bounded JSON error.

    Nothing else is caught here. In particular, a response that violates its own contract is
    a server fault: it reaches the unexpected-error handler, which logs it and answers 500
    with a diagnostic ID, instead of being blamed on the request.
    """

    @wraps(handler)
    async def bounded(request: Request) -> Response:
        try:
            return await handler(request)
        except managed.ExpiredCursor:
            return JSONResponse(
                dto.WebErrorResponse(
                    error=dto.WebErrorDetail(
                        code="cursor_expired",
                        message="This view changed or expired. Reload to continue.",
                        retryable=False,
                    )
                ).model_dump(mode="json"),
                status_code=409,
            )
        except ApplicationError as error:
            return _application_error(error)

    return bounded


async def _read_json[ModelT: BaseModel](request: Request, model: type[ModelT]) -> ModelT:
    """Parse one request body; only a failure in here is the caller's mistake."""
    try:
        return model.model_validate(await request.json())
    except (JSONDecodeError, ValidationError, UnicodeDecodeError, UnicodeEncodeError):
        raise ApplicationError(
            ApplicationErrorCode.INVALID_INPUT,
            "request body does not match the expected JSON contract",
        ) from None


def _relationships_handler(application: WorkspaceApplication) -> _Handler:
    @_bounded
    async def relationships(request: Request) -> Response:
        key = request.path_params["concept_id"]
        if not isinstance(key, str) or not is_concept_id(key):
            raise _invalid_concept_id()
        result = await application.relationships(key)
        return _json_response(WebRelationshipResponse(digest=result.digest, items=result.items))

    return relationships


def _evidence_handler(application: WorkspaceApplication) -> _Handler:
    @_bounded
    async def evidence(request: Request) -> Response:
        payload = await _read_json(request, WebEvidenceRequest)
        result = await application.evidence(tuple(payload.concept_ids))
        return _json_response(WebEvidenceResponse(items=result.items))

    return evidence


class ArchiveResponse(Response):
    """Own the unlinked spool through compression, send failure or disconnect."""

    def __init__(self, application: WorkspaceApplication):
        super().__init__()
        self.application = application

    async def _prepare(self, output: BinaryIO, receive: Receive) -> bool:
        async def disconnected() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        writer = asyncio.create_task(self.application.export_archive(output))
        closed = asyncio.create_task(disconnected())
        try:
            done, _ = await asyncio.wait((writer, closed), return_when=asyncio.FIRST_COMPLETED)
            if closed in done:
                return False
            await writer
            return True
        finally:
            closed.cancel()
            writer.cancel()
            await asyncio.gather(closed, writer, return_exceptions=True)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        opening = asyncio.create_task(asyncio.to_thread(TemporaryFile, mode="w+b"))

        async def close() -> None:
            # Even a disconnect during open must claim and close the resulting file.
            stream = await opening
            await asyncio.to_thread(stream.close)

        try:
            output = await asyncio.shield(opening)
            try:
                if not await self._prepare(output, receive):
                    return
            except ApplicationError as error:
                await _application_error(error)(scope, receive, send)
                return
            response = StreamingResponse(
                iter(lambda: output.read(exchange.BLOCK), b""),
                media_type="application/zip",
                headers={"Content-Disposition": 'attachment; filename="okf-bundle.zip"'},
            )
            await response(scope, receive, send)
        finally:
            closing = asyncio.create_task(close())
            try:
                await asyncio.shield(closing)
            except asyncio.CancelledError:
                # A second cancellation must not abandon queued cleanup.
                while not closing.done():
                    with suppress(asyncio.CancelledError):
                        await asyncio.wait((closing,))
                closing.result()
                raise


def _explorer_routes(application: WorkspaceApplication) -> tuple[Route, ...]:
    @_bounded
    async def download(request: Request) -> Response:
        await _read_json(request, dto.WebExportRequest)
        return ArchiveResponse(application)

    @_bounded
    async def export_bundle(request: Request) -> Response:
        await _read_json(request, dto.WebExportRequest)
        archive = await application.export_bundle()
        return _json_response(dto.WebExportResponse(archive=archive))

    @_bounded
    async def preview(request: Request) -> Response:
        payload = await _read_json(request, dto.WebCaptureRequest)
        content = await asyncio.to_thread(capture.preview, payload.kind, payload.data)
        return _json_response(dto.WebCaptureResponse(content=content))

    @_bounded
    async def explore(_: Request) -> Response:
        return _json_response(await application.explore_bundle())

    @_bounded
    async def passage(request: Request) -> Response:
        payload = await _read_json(request, dto.WebPassageRequest)
        return _json_response(
            await application.read_passage(payload.id, payload.digest, payload.start, payload.end)
        )

    async def edit_request(request: Request) -> maintenance.Maintenance:
        p = await _read_json(request, dto.WebEditRequest)
        if p.action == "version":
            try:
                dto.WebIngestionRequest(source_name=p.source_name, content=p.content)
            except ValidationError as error:
                raise ex.invalid("Check the source name and content.") from error
        return maintenance.Maintenance(**p.model_dump())

    @_bounded
    async def edits(request: Request) -> Response:
        return _json_response(
            to_web_review(await application.prepare_revision(await edit_request(request)))
        )

    @_bounded
    async def compare(request: Request) -> Response:
        change = await edit_request(request)
        diff = await application.compare_source(change)
        return _json_response(dto.WebComparisonResponse(diff=diff))

    return (
        Route("/api/v1/export", download, methods=["POST"]),
        Route("/api/v1/explorer/export", export_bundle, methods=["POST"]),
        Route("/api/v1/capture", preview, methods=["POST"]),
        Route("/api/v1/explorer/edits", edits, methods=["POST"]),
        Route("/api/v1/explorer/compare", compare, methods=["POST"]),
        Route("/api/v1/explorer", explore, methods=["GET"]),
        Route("/api/v1/explorer/passage", passage, methods=["POST"]),
    )


def _managed_routes(application: WorkspaceApplication) -> tuple[Route, ...]:
    @_bounded
    async def library(request: Request) -> Response:
        params = dict(request.query_params)
        if len(params) != len(request.query_params.multi_items()):
            raise ex.invalid("Duplicate Library parameter.")
        cursor = params.pop("cursor", None)
        limit = _bounded_integer(
            params.pop("limit", None),
            default=10 if params.get("query") and cursor is None else 100,
            minimum=1,
            maximum=100,
            label="page size",
        )
        try:
            selection = dto.WebLibraryRequest.model_validate(
                {**params, "current_only": _current(request) == "true"}
            )
        except ValidationError:
            raise ex.invalid("Invalid Library filters.") from None
        return _json_response(
            to_web_concept_page(await application.library(selection, limit, cursor))
        )

    @_bounded
    async def health(request: Request) -> Response:
        result = await application.health(request.query_params.get("cursor"))
        lint = to_web_lint(result.lint)
        return _json_response(
            dto.WebHealthResponse(
                findings=lint.findings,
                deterministic_has_errors=lint.deterministic_has_errors,
                total=result.total,
                checked=result.checked,
                counts=result.counts,
                severities=result.severities,
                titles=result.titles,
                next_cursor=result.next_cursor,
            )
        )

    @_bounded
    async def neighborhood(request: Request) -> Response:
        payload = await _read_json(request, dto.WebNeighborhoodRequest)
        result = await application.neighborhood(payload.id, payload.digest, payload.view)
        return _json_response(
            dto.WebNeighborhoodResponse(
                pages=result.pages, issues=result.issues, truncated=result.truncated
            )
        )

    return (
        Route("/api/v1/library", library, methods=["GET"]),
        Route("/api/v1/health", health, methods=["GET"]),
        Route("/api/v1/neighborhood", neighborhood, methods=["POST"]),
    )


def create_about_route(about: About) -> Route:
    """Create the one route that both the manager and every cockpit have."""
    answer = dto.WebAboutResponse(**about.model_dump())

    async def show(_: Request) -> Response:
        return _json_response(answer)

    return Route("/api/v1/about", show, methods=["GET"])


def create_api_routes(
    application: WorkspaceApplication, manager: WorkspaceManager
) -> tuple[Route, ...]:
    """Create authenticated JSON routes bound to one workspace facade."""

    @_bounded
    async def workspace(request: Request) -> Response:
        session = request.state.browser_session
        name = await asyncio.to_thread(manager.display_name, application.workspace.root)
        if request.headers.get("prefer") == "return=minimal":
            pending = await application.pending_summary()
            response = _json_response(
                dto.WebWorkspaceStartResponse(
                    display_name=name or application.workspace.root.name,
                    config_version=application.workspace.config.version,
                    pending_review=dto.to_web_pending(pending),
                    csrf_token=session.csrf_token,
                )
            )
            response.headers["Preference-Applied"] = "return=minimal"
            return response
        status = await application.status()
        return _json_response(to_web_workspace(status, session.csrf_token, display_name=name))

    @_bounded
    async def concepts(request: Request) -> Response:
        limit = _bounded_integer(
            request.query_params.get("limit"),
            default=MAX_CONCEPT_PAGE_SIZE,
            minimum=1,
            maximum=MAX_CONCEPT_PAGE_SIZE,
            label="concept page limit",
        )
        page = await application.list_concepts(
            cursor=request.query_params.get("cursor"),
            limit=limit,
        )
        return _json_response(to_web_concept_page(page))

    @_bounded
    async def search(request: Request) -> Response:
        query = request.query_params.get("query", "")
        limit = _bounded_integer(
            request.query_params.get("limit"),
            default=_DEFAULT_SEARCH_LIMIT,
            minimum=1,
            maximum=_MAX_SEARCH_LIMIT,
            label="search limit",
        )
        current = _current(request)
        result = await application.search_concepts(
            query,
            concept_type=request.query_params.get("type"),
            current_only=current == "true",
            limit=limit,
        )
        return _json_response(to_web_search(result))

    @_bounded
    async def concept(request: Request) -> Response:
        concept_id = request.path_params["concept_id"]
        if not isinstance(concept_id, str) or not is_concept_id(concept_id):
            raise _invalid_concept_id()
        result = await application.read_concept(concept_id)
        return _json_response(to_web_concept(result))

    @_bounded
    async def ask(request: Request) -> Response:
        payload = await _read_json(request, WebAskRequest)
        result = await application.ask(
            payload.question,
            current_only=payload.current_only,
            explicit_model=payload.model,
        )
        return _json_response(to_web_answer(result))

    @_bounded
    async def lint(request: Request) -> Response:
        payload = await _read_json(request, WebLintRequest)
        result = await application.lint(
            semantic=payload.semantic,
            explicit_model=payload.model,
        )
        return _json_response(to_web_lint(result))

    @_bounded
    async def ingestion(request: Request) -> Response:
        payload = await _read_json(request, WebIngestionRequest)
        result = await application.prepare_ingestion(
            InlineSource(
                source_name=payload.source_name,
                content=payload.content,
            ),
            explicit_model=payload.model,
        )
        return _json_response(to_web_ingestion(result))

    @_bounded
    async def synthesis(request: Request) -> Response:
        payload = await _read_json(request, WebSynthesisRequest)
        result = await application.prepare_synthesis(
            payload.question,
            current_only=payload.current_only,
            explicit_model=payload.model,
        )
        return _json_response(to_web_synthesis(result))

    @_bounded
    async def refresh(request: Request) -> Response:
        payload = await _read_json(request, WebRefreshRequest)
        result = await application.prepare_refresh(
            payload.instruction,
            payload.concept_id,
            current_only=payload.current_only,
            explicit_model=payload.model,
        )
        return _json_response(to_web_refresh(result))

    @_bounded
    async def review(_: Request) -> Response:
        pending = await application.get_pending_review()
        return _json_response(to_web_review(pending) if pending is not None else None)

    @_bounded
    async def apply_review(request: Request) -> Response:
        result = await application.apply_review(request.path_params["review_id"])
        return _json_response(to_web_mutation(result))

    @_bounded
    async def discard_review(request: Request) -> Response:
        result = await application.discard_review(request.path_params["review_id"])
        return _json_response(to_web_mutation(result))

    return (
        *_explorer_routes(application),
        Route("/api/v1/workspace", workspace, methods=["GET"]),
        *_managed_routes(application),
        Route("/api/v1/concepts", concepts, methods=["GET"]),
        Route("/api/v1/concepts/search", search, methods=["GET"]),
        Route("/api/v1/review", review, methods=["GET"]),
        Route(
            "/api/v1/reviews/{review_id}/apply",
            apply_review,
            methods=["POST"],
        ),
        Route(
            "/api/v1/reviews/{review_id}/discard",
            discard_review,
            methods=["POST"],
        ),
        Route("/api/v1/concepts/{concept_id:path}", concept, methods=["GET"]),
        Route(
            "/api/v1/relationships/{concept_id:path}",
            _relationships_handler(application),
            methods=["GET"],
        ),
        Route("/api/v1/evidence", _evidence_handler(application), methods=["POST"]),
        Route("/api/v1/ask", ask, methods=["POST"]),
        Route("/api/v1/lint", lint, methods=["POST"]),
        Route("/api/v1/ingestions", ingestion, methods=["POST"]),
        Route("/api/v1/syntheses", synthesis, methods=["POST"]),
        Route("/api/v1/refreshes", refresh, methods=["POST"]),
    )


def _current(request: Request) -> str:
    current = request.query_params.get("current_only", "false")
    if current not in {"true", "false"}:
        raise ApplicationError(ApplicationErrorCode.INVALID_INPUT, "invalid current_only value")
    return current


def _bounded_integer(
    value: str | None,
    *,
    default: int,
    minimum: int,
    maximum: int,
    label: str,
) -> int:
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError as error:
        raise ApplicationError(
            ApplicationErrorCode.INVALID_INPUT,
            f"{label} must be an integer",
        ) from error
    if not minimum <= parsed <= maximum:
        raise ApplicationError(
            ApplicationErrorCode.INVALID_INPUT,
            f"{label} must be between {minimum} and {maximum}",
        )
    return parsed


def _invalid_concept_id() -> ApplicationError:
    return ApplicationError(
        ApplicationErrorCode.INVALID_INPUT,
        "concept ID must be a normalized relative path",
    )


def _json_response(model: BaseModel | None) -> JSONResponse:
    return JSONResponse(model.model_dump(mode="json") if model is not None else None)


def _application_error(error: ApplicationError) -> JSONResponse:
    status, response = map_application_error(error)
    return JSONResponse(response.model_dump(mode="json"), status_code=status)


def create_manager_routes(
    manager: WorkspaceManager, launch: Callable[[Workspace], Response]
) -> tuple[Route, ...]:
    """Only the manager accepts local paths for adding and creating workspaces."""

    picker = asyncio.Lock()

    @_bounded
    async def preview_copy(request: Request) -> Response:
        p = await _read_json(request, dto.WebFolderRequest)
        return _json_response(await asyncio.to_thread(bundle_copy.preview, Path(p.path)))

    @_bounded
    async def create_copy(request: Request) -> Response:
        p = await _read_json(request, dto.WebCopyRequest)
        item = await asyncio.to_thread(
            bundle_copy.create, manager, Path(p.path), p.digest, Path(p.parent), p.name
        )
        return _json_response(WebCreateWorkspaceResponse(id=item.id))

    @_bounded
    async def search_workspaces(request: Request) -> Response:
        payload = await _read_json(request, dto.WebCrossSearchRequest)
        return _json_response(await exchange.search(manager, payload.ids, payload.query))

    @_bounded
    async def explore_folder(request: Request) -> Response:
        payload = await _read_json(request, dto.WebFolderRequest)
        return _json_response(await asyncio.to_thread(ex.explore, Path(payload.path)))

    @_bounded
    async def pick_directory(request: Request) -> Response:
        await _read_json(request, WebPickDirectoryRequest)
        if picker.locked():
            raise ApplicationError(
                ApplicationErrorCode.WORKSPACE_BUSY,
                "A folder picker is already open. Finish choosing a folder first.",
            )
        async with picker:
            path = await choose_workspace_directory()
        return _json_response(WebPickDirectoryResponse(path=path))

    def snapshot(csrf: str) -> WebBookmarksResponse:
        return WebBookmarksResponse(
            csrf_token=csrf,
            items=tuple(
                WebBookmark(**item.model_dump(), available=item.available)
                for item in manager.entries()
            ),
        )

    @_bounded
    async def listing(request: Request) -> Response:
        return _json_response(
            await asyncio.to_thread(snapshot, request.state.browser_session.csrf_token)
        )

    @_bounded
    async def add(request: Request) -> Response:
        payload = await _read_json(request, WebAddBookmarkRequest)
        await asyncio.to_thread(manager.add, Path(payload.path), payload.name, payload.favorite)
        return await listing(request)

    @_bounded
    async def create(request: Request) -> Response:
        payload = await _read_json(request, WebCreateWorkspaceRequest)
        item = await asyncio.to_thread(
            manager.create,
            Path(payload.parent),
            payload.name,
            conventions_style=payload.conventions_style,
            favorite=payload.favorite,
        )
        return _json_response(WebCreateWorkspaceResponse(id=item.id))

    @_bounded
    async def edit(request: Request) -> Response:
        payload = await _read_json(request, WebEditBookmarkRequest)
        await asyncio.to_thread(manager.update, payload.id, payload.name, payload.favorite)
        return await listing(request)

    @_bounded
    async def remove(request: Request) -> Response:
        payload = await _read_json(request, WebBookmarkRequest)
        await asyncio.to_thread(manager.remove, payload.id)
        return await listing(request)

    @_bounded
    async def open_bookmark(request: Request) -> Response:
        payload = await _read_json(request, WebBookmarkRequest)
        workspace = await asyncio.to_thread(manager.open, payload.id)
        return launch(workspace)

    return (
        Route("/api/v1/bookmarks/copy-preview", preview_copy, methods=["POST"]),
        Route("/api/v1/bookmarks/copy", create_copy, methods=["POST"]),
        Route("/api/v1/bookmarks/search", search_workspaces, methods=["POST"]),
        Route("/api/v1/bookmarks/explore", explore_folder, methods=["POST"]),
        Route("/api/v1/bookmarks", listing, methods=["GET"]),
        Route("/api/v1/bookmarks", add, methods=["POST"]),
        Route("/api/v1/bookmarks/pick-directory", pick_directory, methods=["POST"]),
        Route("/api/v1/bookmarks/create", create, methods=["POST"]),
        Route("/api/v1/bookmarks/edit", edit, methods=["POST"]),
        Route("/api/v1/bookmarks/remove", remove, methods=["POST"]),
        Route("/api/v1/bookmarks/open", open_bookmark, methods=["POST"]),
    )
