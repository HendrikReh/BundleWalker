# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bundlewalker.application import ApplicationError
from bundlewalker.interfaces.web import api, folder_picker
from tests.interfaces.web.conftest import AuthenticatedWebClient

PICK = "/api/v1/bookmarks/pick-directory"


def test_picker_requires_manager_authorization_and_never_saves(
    authenticated_client: AuthenticatedWebClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client = authenticated_client
    original = client.get("/api/v1/bookmarks").json()
    path = str(tmp_path / "Field notes")
    pick = AsyncMock(side_effect=[path, None])
    monkeypatch.setattr(api, "choose_workspace_directory", pick)

    assert client.post(PICK, content=b"{}").status_code == 403
    assert client.get(PICK).status_code == 405
    assert client.post_json(PICK, {"path": "/private"}).status_code == 422
    pick.assert_not_called()
    selected = client.post_json(PICK, {})
    assert selected.json() == {"path": path}
    assert selected.headers["cache-control"] == "no-store"
    assert client.post_json(PICK, {}).json() == {"path": None}
    assert client.get("/api/v1/bookmarks").json() == original
    assert pick.await_count == 2


def test_second_tab_cannot_queue_another_dialog(
    authenticated_client: AuthenticatedWebClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = Event()
    release = Event()

    async def choose() -> None:
        started.set()
        await asyncio.to_thread(release.wait, 5)

    monkeypatch.setattr(api, "choose_workspace_directory", choose)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(authenticated_client.post_json, PICK, {})
        try:
            assert started.wait(5)
            response = authenticated_client.post_json(PICK, {})
            assert response.status_code == 503
            assert "already open" in response.json()["error"]["message"]
        finally:
            release.set()
        assert first.result().json() == {"path": None}
    assert authenticated_client.post_json(PICK, {}).status_code == 200


@pytest.mark.parametrize(
    ("platform", "chooser", "code", "output", "expected"),
    [
        ("darwin", "osascript", 0, "/Volumes/Drive/Field notes/\n", "/Volumes/Drive/Field notes"),
        ("darwin", "osascript", 0, "\n", None),
        ("linux", "zenity", 0, "/home/Notes & ideas \n", "/home/Notes & ideas "),
        ("linux", "kdialog", 0, "/home/Résumé\n", "/home/Résumé"),
        ("linux", "zenity", 1, "", None),
        ("linux", "kdialog", 1, "", None),
    ],
)
async def test_desktop_folder_chooser(
    platform: str,
    chooser: str,
    code: int,
    output: str,
    expected: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(folder_picker, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    binary = f"/usr/bin/{chooser}"
    which = Mock(side_effect=[None, binary] if chooser == "kdialog" else [binary])
    monkeypatch.setattr(folder_picker.shutil, "which", which)
    process = Mock(returncode=code, communicate=AsyncMock(return_value=(output.encode(), None)))
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    assert await folder_picker.choose_workspace_directory() == expected
    assert spawn.call_args.args[0] == binary
    assert {"osascript": "-e", "zenity": "--directory", "kdialog": "--getexistingdirectory"}[
        chooser
    ] in spawn.call_args.args
    assert spawn.call_args.kwargs["stderr"] == asyncio.subprocess.DEVNULL


def test_headless_picker_allows_manual_entry(
    authenticated_client: AuthenticatedWebClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(folder_picker, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    response = authenticated_client.post_json(PICK, {})
    assert response.status_code == 400
    assert "Enter the full workspace path" in response.json()["error"]["message"]


@pytest.mark.parametrize(
    "output", [b"relative", b"/private\n/another\n", b"/private/\xff", b"/" * 4097]
)
async def test_unusable_selection_never_returns_a_partial_path(
    output: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(folder_picker, "sys", SimpleNamespace(platform="darwin"))
    process = Mock(returncode=0, communicate=AsyncMock(return_value=(output, None)))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
    with pytest.raises(ApplicationError, match="Enter the full workspace path") as error:
        await folder_picker.choose_workspace_directory()
    assert "private" not in error.value.safe_message


async def test_timed_out_picker_is_stopped_and_reaped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(folder_picker, "sys", SimpleNamespace(platform="darwin"))
    process = Mock(
        returncode=None, communicate=AsyncMock(side_effect=TimeoutError), wait=AsyncMock()
    )
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
    with pytest.raises(ApplicationError, match="Enter the full workspace path"):
        await folder_picker.choose_workspace_directory()
    process.kill.assert_called_once()
    process.wait.assert_awaited_once()
