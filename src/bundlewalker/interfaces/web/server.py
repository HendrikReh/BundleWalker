# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Loopback-only Uvicorn lifecycle and command entry point."""

import argparse
import asyncio
import logging
import os
import secrets
import socket
import sys
import webbrowser
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol, TextIO, cast

import uvicorn
from starlette.applications import Starlette

from bundlewalker import __version__
from bundlewalker.application import ApplicationError, WorkspaceApplication, translate_error
from bundlewalker.coordination import prompt_thread_switches
from bundlewalker.errors import BundleWalkerError, WorkspaceError
from bundlewalker.interfaces.web.app import create_web_app
from bundlewalker.interfaces.web.assets import validate_web_assets
from bundlewalker.interfaces.web.security import BrowserSessionStore
from bundlewalker.logs import debug_requested, enable_debug_log
from bundlewalker.workspace import Workspace, discover_workspace

_LOGGER = logging.getLogger(__name__)

LOOPBACK_HOST = "127.0.0.1"


class WebServer(Protocol):
    """The Uvicorn surface needed by the process lifecycle."""

    async def serve(self, sockets: list[socket.socket]) -> None: ...


BrowserOpener = Callable[[str], bool]
ServerFactory = Callable[[Starlette], WebServer]


def bind_loopback_socket() -> socket.socket:
    """Pre-bind an operating-system-selected IPv4 loopback port."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.bind((LOOPBACK_HOST, 0))
        listener.listen(socket.SOMAXCONN)
        listener.setblocking(False)
        return listener
    except BaseException:
        listener.close()
        raise


async def serve_web(
    workspace_path: Path | Workspace | None = None,
    *,
    browser_opener: BrowserOpener | None = None,
    error_output: TextIO | None = None,
    server_factory: ServerFactory | None = None,
) -> None:
    """Launch the manager only when implicit discovery finds no workspace."""
    try:
        workspace = (
            workspace_path
            if isinstance(workspace_path, Workspace)
            else discover_workspace(workspace_path)
        )
    except WorkspaceError:
        if workspace_path is not None:
            raise
        application = None
    else:
        application = WorkspaceApplication(workspace)
    web_assets = validate_web_assets()
    listener = bind_loopback_socket()
    sessions: BrowserSessionStore | None = None
    try:
        bootstrap_secret = secrets.token_urlsafe(32)
        sessions = BrowserSessionStore(bootstrap_secret)
        host, port = cast(tuple[str, int], listener.getsockname())
        expected_host = f"{host}:{port}"
        app = create_web_app(
            application,
            expected_host=expected_host,
            sessions=sessions,
            web_assets=web_assets,
        )
        server = (server_factory or _create_uvicorn_server)(app)
        bootstrap_url = f"http://{expected_host}/bootstrap?token={bootstrap_secret}"
        open_browser = browser_opener or webbrowser.open
        stderr = error_output if error_output is not None else sys.stderr
        try:
            opened = open_browser(bootstrap_url)
        except Exception:  # noqa: BLE001 - whatever is wrong there, the address helps
            opened = False
        if not opened:
            print(f"Open this URL in your browser: {bootstrap_url}", file=stderr)
        await server.serve(sockets=[listener])
    finally:
        if sessions is not None:
            sessions.clear()
        listener.close()


def main(argv: Sequence[str] | None = None) -> None:
    """Run the local manager or launch a workspace directly."""
    parser = argparse.ArgumentParser(
        prog="bundlewalker-web",
        description="Open the current workspace, or the workspace manager outside a workspace.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--workspace", type=Path, help="open a specific workspace directly")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="print the URL of the cockpit instead of opening a browser",
    )
    arguments = parser.parse_args(argv)
    run_web(arguments.workspace, no_browser=arguments.no_browser)


def run_web(workspace: Path | Workspace | None, *, no_browser: bool) -> None:
    """Run the foreground launcher from either console entry point."""
    browser_opener = _open_nothing if no_browser else None
    if debug_requested(os.environ):
        enable_debug_log()
    try:
        with prompt_thread_switches():
            asyncio.run(serve_web(workspace, browser_opener=browser_opener))
    except BundleWalkerError as error:
        print(f"Error: {translate_error(error).safe_message}", file=sys.stderr)
        raise SystemExit(error.exit_code) from None
    except ApplicationError as error:
        _LOGGER.debug("local web server could not start", exc_info=error)
        print(f"Error: {error.safe_message}", file=sys.stderr)
        raise SystemExit(1) from None
    except Exception as error:
        _LOGGER.debug("local web server failed", exc_info=error)
        print("Error: local web server failed", file=sys.stderr)
        raise SystemExit(1) from None


def _open_nothing(_url: str) -> bool:
    return False


def _create_uvicorn_server(app: Starlette) -> WebServer:
    config = uvicorn.Config(
        app,
        host=LOOPBACK_HOST,
        port=0,
        access_log=False,
    )
    return uvicorn.Server(config)
