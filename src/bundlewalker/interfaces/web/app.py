# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Secured Starlette shell for the local BundleWalker web interface."""

import asyncio
import mimetypes
import secrets
from contextlib import suppress
from importlib.resources.abc import Traversable
from typing import Final

from starlette.applications import Starlette
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route, Router
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from bundlewalker.application import (
    ApplicationError,
    WorkspaceApplication,
    about,
    audit,
    capture_usage,
)
from bundlewalker.application.administration import Workspace
from bundlewalker.application.bookmarks import WorkspaceManager
from bundlewalker.interfaces.web.api import (
    create_about_route,
    create_api_routes,
    create_manager_routes,
)
from bundlewalker.interfaces.web.assets import ValidatedWebAssets, validate_web_assets
from bundlewalker.interfaces.web.contracts import MAX_WEB_REQUEST_BYTES, WebOpenBookmarkResponse
from bundlewalker.interfaces.web.errors import unexpected_exception_handler
from bundlewalker.interfaces.web.security import BrowserSession, BrowserSessionStore

COCKPIT_COOKIE_NAME: Final = "bundlewalker_cockpit"
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "base-uri 'none'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)


def _session_cookie(expected_host: str) -> str:
    # Cookies on 127.0.0.1 are shared across ports. Keep independent launches usable.
    return "bundlewalker_session_" + expected_host.rpartition(":")[2]


def create_web_app(
    application: WorkspaceApplication | None,
    *,
    expected_host: str,
    sessions: BrowserSessionStore,
    static_dir: Traversable | None = None,
    web_assets: ValidatedWebAssets | None = None,
) -> Starlette:
    """Create one authenticated local web application."""
    if static_dir is not None and web_assets is not None:
        raise ValueError("static_dir and web_assets are mutually exclusive")
    packaged_assets = web_assets if web_assets is not None else validate_web_assets(static_dir)

    manager = WorkspaceManager()
    cockpits: dict[Workspace, BrowserSession] = {}
    about_route = create_about_route(about.current())

    async def bootstrap(request: Request) -> Response:
        session = sessions.exchange(request.query_params.get("token", ""))
        if session is None:
            return PlainTextResponse("Forbidden", status_code=403)
        if application is not None:
            # A damaged or read-only list must not prevent a direct launch.
            with suppress(ApplicationError):
                await asyncio.to_thread(manager.remember, application.workspace.root)
        response = RedirectResponse("/" if application else "/workspaces", status_code=303)
        response.set_cookie(
            _session_cookie(expected_host),
            session.session_id,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    async def asset(request: Request) -> Response:
        asset_path = request.path_params["asset_path"]
        if not isinstance(asset_path, str):
            return PlainTextResponse("Not Found", status_code=404)
        content = packaged_assets.files.get(asset_path)
        if content is None:
            return PlainTextResponse("Not Found", status_code=404)
        media_type, _ = mimetypes.guess_type(asset_path)
        return Response(
            content,
            media_type=media_type or "application/octet-stream",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )

    async def spa_shell(_: Request) -> Response:
        return Response(packaged_assets.index_html, media_type="text/html")

    async def internal_error(request: Request, error: Exception) -> Response:
        response = await unexpected_exception_handler(request, error)
        _apply_security_headers(response.headers)
        return response

    cockpit_pages = [
        Route("/", spa_shell, methods=["GET"]),
        # The browser leads /explore and /lint, which earlier releases had, to their new pages.
        Route("/explore", spa_shell, methods=["GET"]),
        Route("/browse", spa_shell, methods=["GET"]),
        Route("/browse/{concept_id:path}", spa_shell, methods=["GET"]),
        Route("/ask", spa_shell, methods=["GET"]),
        Route("/lint", spa_shell, methods=["GET"]),
        Route("/health", spa_shell, methods=["GET"]),
        Route("/ingest", spa_shell, methods=["GET"]),
        Route("/review/{review_id}", spa_shell, methods=["GET"]),
        Route("/refresh/{concept_id:path}", spa_shell, methods=["GET"]),
    ]

    def launch(workspace: Workspace) -> Response:
        session = cockpits.get(workspace)
        if session is None:
            key = secrets.token_hex(16)
            session = sessions.cockpit(f"/w/{key}")
            cockpit = WorkspaceApplication(workspace)
            app.mount(
                session.prefix,
                Router(routes=[about_route, *create_api_routes(cockpit, manager), *cockpit_pages]),
            )
            cockpits[workspace] = session
        payload = WebOpenBookmarkResponse(key=session.prefix.removeprefix("/w/"))
        response = JSONResponse(payload.model_dump())
        response.set_cookie(
            COCKPIT_COOKIE_NAME,
            session.session_id,
            httponly=True,
            samesite="strict",
            path=session.prefix,
        )
        return response

    app = Starlette(
        routes=[
            Route("/bootstrap", bootstrap, methods=["GET"]),
            Route("/assets/{asset_path:path}", asset, methods=["GET"]),
            Route("/workspaces", spa_shell, methods=["GET"]),
            about_route,
            *create_manager_routes(manager, launch),
            *(create_api_routes(application, manager) if application else ()),
            *(cockpit_pages if application else ()),
        ],
        exception_handlers={Exception: internal_error},
    )
    app.state.application = application
    app.state.sessions = sessions
    app.add_middleware(
        WebSecurityMiddleware,
        expected_host=expected_host,
        sessions=sessions,
    )
    return app


class WebSecurityMiddleware:
    """Enforce local browser authentication before routing requests."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        expected_host: str,
        sessions: BrowserSessionStore,
    ) -> None:
        self._app = app
        self._expected_host = expected_host
        self._expected_origin = f"http://{expected_host}"
        self._sessions = sessions

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        send_hardened = self._hardened_send(send)
        if headers.get("host") != self._expected_host:
            await _error_response(403, scope, receive, send_hardened)
            return

        session = None
        if scope["path"] != "/bootstrap":
            request = Request(scope)
            scoped = scope["path"].startswith("/w/")
            cookie = COCKPIT_COOKIE_NAME if scoped else _session_cookie(self._expected_host)
            session = self._sessions.get(request.cookies.get(cookie, ""))
            if (
                session is None
                or bool(session.prefix) != scoped
                or not scope["path"].startswith(session.prefix + "/")
            ):
                await _error_response(403, scope, receive, send_hardened)
                return

            request.state.browser_session = session

        replay_receive = receive
        if scope["path"] != "/bootstrap" and scope["method"].upper() in _MUTATING_METHODS:
            assert session is not None
            csrf_token = headers.get("x-bundlewalker-csrf", "")
            # As bytes: two strings can only be compared if both are ASCII.
            if headers.get("origin") != self._expected_origin or not secrets.compare_digest(
                csrf_token.encode(), session.csrf_token.encode()
            ):
                await _error_response(403, scope, receive, send_hardened)
                return
            content_type = headers.get("content-type", "").partition(";")[0].strip().lower()
            if content_type != "application/json":
                await _error_response(415, scope, receive, send_hardened)
                return
            content_length = headers.get("content-length")
            if content_length is not None:
                try:
                    if int(content_length) > MAX_WEB_REQUEST_BYTES:
                        await _error_response(413, scope, receive, send_hardened)
                        return
                except ValueError:
                    await _error_response(400, scope, receive, send_hardened)
                    return
            try:
                body = await _read_bounded_body(receive)
            except ClientDisconnect:
                return
            if body is None:
                await _error_response(413, scope, receive, send_hardened)
                return
            replay_receive = _replay_body(body, receive)

        with audit.via("web"), capture_usage() as usage:

            async def with_usage(message: Message) -> None:
                if message["type"] == "http.response.start" and usage:
                    headers = MutableHeaders(scope=message)
                    headers["X-BundleWalker-Usage"] = ", ".join(
                        f"{key}={value}" for key, value in usage.items()
                    )
                await send_hardened(message)

            await self._app(scope, replay_receive, with_usage)

    def _hardened_send(self, send: Send) -> Send:
        async def send_hardened(message: Message) -> None:
            if message["type"] == "http.response.start":
                _apply_security_headers(MutableHeaders(scope=message))
            await send(message)

        return send_hardened


def _apply_security_headers(headers: MutableHeaders) -> None:
    headers["Content-Security-Policy"] = _CONTENT_SECURITY_POLICY
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Referrer-Policy"] = "no-referrer"
    if "cache-control" not in headers:
        headers["Cache-Control"] = "no-store"


async def _error_response(
    status_code: int,
    scope: Scope,
    receive: Receive,
    send: Send,
) -> None:
    response = PlainTextResponse(
        {
            400: "Bad Request",
            403: "Forbidden",
            413: "Content Too Large",
            415: "Unsupported Media Type",
        }[status_code],
        status_code=status_code,
    )
    await response(scope, receive, send)


async def _read_bounded_body(receive: Receive) -> bytes | None:
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            raise ClientDisconnect
        body = message.get("body", b"")
        size += len(body)
        if size > MAX_WEB_REQUEST_BYTES:
            return None
        chunks.append(body)
        if not message.get("more_body", False):
            return b"".join(chunks)


def _replay_body(body: bytes, upstream: Receive) -> Receive:
    consumed = False

    async def receive() -> Message:
        nonlocal consumed
        if consumed:
            return await upstream()
        consumed = True
        return {"type": "http.request", "body": body, "more_body": False}

    return receive
