# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path
from urllib.parse import urlencode

import pytest

from tests.interfaces.web.conftest import AuthenticatedWebClient


def test_library_ranked_continuation(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    root = tmp_path / "knowledge/wiki/topics"
    for i in range(117):
        (root / f"p{i:03d}.md").write_text("---\ntype: Topic\ntitle: Same\n---\nNeedle.\n")
    params = {"query": "needle", "type": "Topic", "status": "stable", "current_only": "true"}

    def get(**changes: str):
        return authenticated_client.get("/api/v1/library?" + urlencode(params | changes))

    first = get(limit="10")
    assert first.status_code == 200
    token = first.json()["next_cursor"]
    assert [r["concept_id"] for r in first.json()["items"]] == [
        f"topics/p{i:03d}" for i in range(10)
    ]
    assert get(limit="101").status_code == 422
    assert get(cursor="!").status_code == 422
    for changes in (
        {"query": "same"},
        {"status": "draft"},
        {"current_only": "false"},
        {"type": "Entity"},
        {"sort": "title"},
    ):
        assert get(cursor=token, **changes).status_code == 409
    second = get(cursor=token)
    assert len(second.json()["items"]) == 100
    assert second.json()["items"][0]["concept_id"] == "topics/p010"
    assert len(get(cursor=second.json()["next_cursor"]).json()["items"]) == 7
    (root / "p010.md").unlink()
    assert get(cursor=token).status_code == 409
    error = get(cursor=token).json()["error"]
    assert error["code"] == "cursor_expired"
    assert not error["retryable"]


def test_health_pages_once_and_matches_library(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.okf import lint
    from bundlewalker.okf.tree import BundleTree

    calls = 0
    original = lint.parse_documents

    def counted(tree: BundleTree, *, exact: bool = False):
        nonlocal calls
        calls += 1
        return original(tree, exact=exact)

    monkeypatch.setattr(lint, "parse_documents", counted)
    wiki = tmp_path / "knowledge/wiki"
    for i in range(102):
        (wiki / f"bad-{i}.md").write_text("---\ntype: [\n---\n")
    (wiki / "old.md").write_text("---\ntype: Topic\nstale_after: 2020-01-01\n---\nOld.")
    first = authenticated_client.get("/api/v1/health")
    assert first.status_code == 200
    data = first.json()
    assert (
        data["counts"]["overdue"]
        == len(authenticated_client.get("/api/v1/library?show=overdue").json()["items"])
        == 1
    )
    assert len(data["findings"]) == 100 and data["deterministic_has_errors"]
    url = "/api/v1/health?cursor=" + data["next_cursor"]
    assert authenticated_client.get(url).json()["findings"]
    assert calls == 1
    (wiki / "old.md").unlink()
    assert authenticated_client.get(url).status_code == 409


def test_detail_bound_to_digest(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    key = "topics/agents"
    digest = authenticated_client.get("/api/v1/concepts/" + key).json()["digest"]
    url = "/api/v1/neighborhood"
    body = {"id": key, "digest": digest, "view": "connections"}
    (tmp_path / "knowledge/wiki/unrelated.md").write_text("---\ntype: Topic\n---\nNOT IN THE GRAPH")
    response = authenticated_client.post_json(url, body)
    assert response.status_code == 200
    assert "NOT IN THE GRAPH" not in response.text
    assert response.json()["pages"][0]["digest"] == digest
    assert authenticated_client.post_json(url, body | {"digest": "0" * 64}).status_code == 409


def test_managed_archive_over_folder_limit(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    from io import BytesIO
    from zipfile import ZipFile

    root = tmp_path / "knowledge/wiki"
    size = 65 * 1024 * 1024
    with (root / "photo.jpg").open("wb") as file:
        file.truncate(size)
    response = authenticated_client.post_json("/api/v1/export", {})
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    with ZipFile(BytesIO(response.content)) as archive:
        assert archive.getinfo("photo.jpg").file_size == size
        assert all(not name.startswith(("raw/", ".")) for name in archive.namelist())
    (root / "unsafe").symlink_to(tmp_path / "knowledge/raw")
    assert authenticated_client.post_json("/api/v1/export", {}).status_code == 422


async def test_cursor_expires_on_earliest_deadline_and_other_workspace(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    from bundlewalker.application import ApplicationDependencies, WorkspaceApplication
    from bundlewalker.application.managed import ExpiredCursor, Selection
    from bundlewalker.workspace import initialize_workspace

    instant = datetime(2026, 1, 1, 23, 59, 59, tzinfo=UTC)
    first, second = [initialize_workspace(tmp_path / k) for k in ("one", "two")]
    for ws in (first, second):
        for key in ("a", "b"):
            (ws.wiki_dir / (key + ".md")).write_text(
                "---\ntype: Topic\nstale_after: 2026-01-02\n---\nContent."
            )
    deps = ApplicationDependencies(clock=lambda: instant)
    app = WorkspaceApplication(first, deps)
    selection = Selection(freshness="fresh")
    token = (await app.library(selection, 1, None)).next_cursor
    assert token
    with pytest.raises(ExpiredCursor):
        await WorkspaceApplication(second, deps).library(selection, 1, token)
    instant += timedelta(seconds=1)
    with pytest.raises(ExpiredCursor):
        await app.library(selection, 1, token)
    assert not (await app.library(selection, 1, None)).items


async def test_archive_disconnect_closes_private_spool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import os
    from typing import BinaryIO, cast

    from starlette.types import Message, Scope

    from bundlewalker.application import WorkspaceApplication
    from bundlewalker.interfaces.web.api import ArchiveResponse
    from bundlewalker.workspace import initialize_workspace

    ready = asyncio.Event()
    streams: list[BinaryIO] = []

    async def writing(self: WorkspaceApplication, stream: BinaryIO) -> None:
        streams.append(stream)
        assert not os.fstat(stream.fileno()).st_mode & 0o077
        stream.write(b"partial")
        ready.set()
        await asyncio.Event().wait()

    async def disconnected() -> Message:
        await ready.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        pytest.fail("A partial archive must never be sent")

    monkeypatch.setattr(WorkspaceApplication, "export_archive", writing)
    app = WorkspaceApplication(initialize_workspace(tmp_path / "ws"))
    await asyncio.wait_for(ArchiveResponse(app)(cast(Scope, {}), disconnected, send), 3)
    assert streams[0].closed


def test_standalone_limit_and_managed_incremental_search(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    from bundlewalker.application.bookmarks import WorkspaceManager

    root = tmp_path / "knowledge"
    for index in range(3):
        with (root / "wiki" / f"big-{index}.md").open("wb") as file:
            file.write(b"ordinary markdown")
            file.truncate(22 * 1024 * 1024)
    assert (
        authenticated_client.post_json(
            "/api/v1/bookmarks/explore", {"path": str(root / "wiki")}
        ).status_code
        == 422
    )
    item = WorkspaceManager().add(root)
    result = authenticated_client.post_json(
        "/api/v1/bookmarks/search", {"ids": [item.id, "0" * 32], "query": "can use"}
    ).json()
    assert result["unavailable"] == ["0" * 32]
    assert [hit["id"] for hit in result["hits"]] == ["topics/agents"]


async def test_first_library_page_reads_only_a_bounded_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.application import WorkspaceApplication
    from bundlewalker.application.managed import Selection
    from bundlewalker.workspace import initialize_workspace

    ws = initialize_workspace(tmp_path / "ws")
    for n in range(120):
        (ws.wiki_dir / f"p{n:03}.md").write_text("---\ntype: Topic\n---\nContent.")
    opened: set[Path] = set()
    read = Path.read_bytes

    def track(path: Path) -> bytes:
        if path.parent == ws.wiki_dir and path.name.startswith("p"):
            opened.add(path)
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", track)
    result = await WorkspaceApplication(ws).library(Selection(), 100, None)
    assert len(result.items) == 100 and result.next_cursor
    assert len(opened) == 101


def test_health_reports_invalid_index(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    (tmp_path / "knowledge/wiki/index.md").write_text("---\ntitle: [\n---\n")
    response = authenticated_client.get("/api/v1/health")
    assert response.status_code == 200
    assert any(item["path"] == "index.md" for item in response.json()["findings"])


@pytest.mark.parametrize("filename", ["image?.png", "CON.txt", "folder\\item", "name."])
def test_managed_archive_requires_portable_names(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path, filename: str
) -> None:
    (tmp_path / "knowledge/wiki" / filename).write_bytes(b"asset")
    assert authenticated_client.post_json("/api/v1/export", {}).status_code == 422


def test_exchange_limits_the_initial_inventory(tmp_path: Path) -> None:
    from bundlewalker.errors import OkfError
    from bundlewalker.okf.snapshot import consistent_tree

    (tmp_path / "a").touch()
    (tmp_path / "b").touch()
    with pytest.raises(OkfError), consistent_tree(tmp_path, max_entries=1):
        pytest.fail("Oversized inventory was retained")


def test_dense_neighborhood_marks_omitted_pages(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    wiki = tmp_path / "knowledge/wiki"
    for i in range(110):
        (wiki / f"p{i}.md").write_text("---\ntype: Topic\n---\n[Agents](/topics/agents.md)")
    key = "topics/agents"
    digest = authenticated_client.get("/api/v1/concepts/" + key).json()["digest"]
    result = authenticated_client.post_json(
        "/api/v1/neighborhood", {"id": key, "digest": digest, "view": "connections"}
    ).json()
    assert result["truncated"]
    assert len(result["pages"]) == 100
    assert all(not p["body"] and not p["metadata"] for p in result["pages"][1:])


def test_health_avoids_expanding_plain_navigation_links(
    authenticated_client: AuthenticatedWebClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.application import managed

    def unexpected(*args: object) -> None:
        pytest.fail("no evidence bindings or outdated pages need resolution")

    monkeypatch.setattr(managed, "page_links", unexpected)
    result = authenticated_client.get("/api/v1/health")
    assert result.status_code == 200
    assert result.json()["counts"]["no-sources"] == 2


@pytest.mark.parametrize("stop", ["disconnect", "cancel", "send", "open", "close"])
async def test_archive_joins_writer_before_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    import asyncio
    import threading
    from typing import BinaryIO, cast

    from starlette.types import Message, Scope

    from bundlewalker.application import WorkspaceApplication, exchange
    from bundlewalker.cancellation import stop_requested
    from bundlewalker.interfaces.web import api
    from bundlewalker.workspace import Workspace, initialize_workspace

    started = threading.Event()
    finished = threading.Event()
    release = threading.Event()
    streams: list[BinaryIO] = []
    early: list[bool] = []
    closed: list[int] = []
    loop_thread = threading.get_ident()
    original = api.TemporaryFile

    def private_file(*args: object, **kwargs: object):
        stream = original(mode="w+b")
        streams.append(stream)
        close = stream.close

        def track() -> None:
            if stop == "close":
                started.set()
                assert release.wait(10)
            closed.append(threading.get_ident())
            early.append(not finished.is_set())
            close()

        stream.close = track
        if stop == "open":
            finished.set()
            started.set()
            assert release.wait(10)
        return stream

    monkeypatch.setattr(api, "TemporaryFile", private_file)

    def write(ws: Workspace, output: BinaryIO) -> None:
        assert stop != "open"
        if stop != "close":
            started.set()
        try:
            if stop in ("disconnect", "cancel"):
                cancelled = stop_requested.get()
                assert cancelled and cancelled.wait(10)
                # The writer can still be flushing a ZIP directory after cancellation.
                threading.Event().wait(0.05)
            output.write(b"synthetic")
            output.seek(0)
        finally:
            finished.set()

    monkeypatch.setattr(exchange, "write_archive", write)

    async def receive() -> Message:
        if stop == "disconnect":
            assert await asyncio.to_thread(started.wait, 10)
            return {"type": "http.disconnect"}
        await asyncio.Event().wait()
        raise AssertionError

    async def send(message: Message) -> None:
        assert stop in ("send", "close")
        if stop == "send" and message["type"] == "http.response.body":
            raise RuntimeError("send failed")

    app = WorkspaceApplication(initialize_workspace(tmp_path / "ws"))
    response = api.ArchiveResponse(app)
    task = asyncio.create_task(
        response(cast(Scope, {"type": "http", "asgi": {"spec_version": "2.4"}}), receive, send)
    )
    assert await asyncio.to_thread(started.wait, 10)
    if stop in ("cancel", "open", "close"):
        task.cancel()
        if stop in ("open", "close"):
            try:
                await asyncio.sleep(0)
                assert not task.done()
                task.cancel()
            finally:
                release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    elif stop == "send":
        with pytest.raises(RuntimeError, match="send failed"):
            await task
    else:
        await asyncio.wait_for(task, 5)
    assert await asyncio.to_thread(finished.wait, 10)
    assert streams[0].closed
    assert early == [False]
    assert loop_thread not in closed


@pytest.mark.parametrize("ignored", [False, True])
def test_cancel_archive_during_flat_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ignored: bool
) -> None:
    import asyncio
    import io
    import threading
    from typing import Any

    from bundlewalker.application import exchange
    from bundlewalker.cancellation import stop_requested
    from bundlewalker.workspace import initialize_workspace

    ws = initialize_workspace(tmp_path / "knowledge")
    for i in range(150):
        name = f"item-{i}.txt"
        (ws.wiki_dir / ("._" + name if ignored else name)).write_text("ok")
    calls = 0
    event = threading.Event()
    real = exchange.os.stat

    def inspect(name: Any, *args: Any, **kwargs: Any):
        nonlocal calls
        if (
            isinstance(name, str)
            and name.startswith("item-")
            and kwargs.get("dir_fd") is not None
            and not kwargs.get("follow_symlinks", True)
        ):
            calls += 1
            event.set()
        return real(name, *args, **kwargs)

    if ignored:
        skip = exchange.belongs_to_another_program

        def filter_name(name: str) -> bool:
            nonlocal calls
            if name.startswith("._item-"):
                calls += 1
                event.set()
            return skip(name)

        monkeypatch.setattr(exchange, "belongs_to_another_program", filter_name)
    else:
        monkeypatch.setattr(exchange.os, "stat", inspect)
    token = stop_requested.set(event)
    try:
        with pytest.raises(asyncio.CancelledError):
            exchange.write_archive(ws, io.BytesIO())
    finally:
        stop_requested.reset(token)
    assert 0 < calls <= 64
