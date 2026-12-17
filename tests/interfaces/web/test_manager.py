# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

import pytest
from starlette.testclient import TestClient

from bundlewalker.application import WorkspaceApplication
from bundlewalker.application.bookmarks import WorkspaceManager
from bundlewalker.conventions import ConventionsStyle, load_conventions
from bundlewalker.interfaces.web.app import create_web_app
from bundlewalker.interfaces.web.security import BrowserSessionStore
from bundlewalker.workspace import discover_workspace, initialize_workspace
from tests.interfaces.web.conftest import AuthenticatedWebClient

ORIGIN = "http://127.0.0.1:41414"
BOOKMARKS = "/api/v1/bookmarks"
CREATE = BOOKMARKS + "/create"


@pytest.mark.parametrize("style", list(ConventionsStyle))
def test_create_saves_an_openable_workspace_with_the_selected_preset(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path, style: ConventionsStyle
) -> None:
    client = authenticated_client
    data = {
        "parent": str(tmp_path),
        "name": "Field notes",
        "conventions_style": style.value,
        "favorite": True,
    }
    assert client.post(CREATE, content=b"{}").status_code == 403
    assert client.get(CREATE).status_code == 405
    result = client.post_json(CREATE, data)
    assert result.status_code == 200
    root = tmp_path / "Field notes"
    assert discover_workspace(root).root == root.resolve()
    assert (root / "conventions.md").read_text(encoding="utf-8") == load_conventions(style)
    bookmark = WorkspaceManager().named("Field notes")
    assert bookmark.saved and bookmark.favorite and bookmark.last_opened is None
    assert result.json() == {"id": bookmark.id}
    opened = client.post_json(BOOKMARKS + "/open", result.json())
    prefix = "/w/" + opened.json()["key"]
    status = client.get(prefix + "/api/v1/workspace").json()
    assert status["display_name"] == "Field notes"
    assert status["pending_review"] is None
    assert client.post_json(CREATE, data).status_code == 422


def test_create_rejects_unsafe_targets_before_writing(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    client = authenticated_client
    original = client.get(BOOKMARKS).json()
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "keep").write_bytes(b"untouched")
    empty = tmp_path / "empty"
    empty.mkdir()
    (tmp_path / "alias").symlink_to(empty, target_is_directory=True)
    data = {"parent": str(tmp_path), "name": "new"}
    for change in (
        {"parent": "relative"},
        {"parent": str(tmp_path / "missing")},
        {"parent": str(tmp_path / "knowledge" / "wiki")},
        {"name": "   "},
        {"name": "."},
        {"name": ".."},
        {"name": "../escape"},
        {"name": "nested/path"},
        {"name": str(empty)},
        {"name": "invalid\nname"},
        {"name": "alias"},
        {"name": "occupied"},
        {"name": "KNOWLEDGE"},
        {"conventions_style": "custom"},
        {"favorite": "true"},
        {"extra": "unexpected"},
    ):
        result = client.post_json(CREATE, {**data, **change})
        assert result.status_code == 422, change
        assert str(tmp_path) not in result.text
    assert client.get(BOOKMARKS).json() == original
    assert list(occupied.iterdir()) == [occupied / "keep"]
    assert (occupied / "keep").read_bytes() == b"untouched"
    assert not list(empty.iterdir())
    assert not (tmp_path / "new").exists()
    assert not (tmp_path / "missing").exists()
    assert not (tmp_path / "knowledge" / "wiki" / "new").exists()


def test_create_in_an_empty_folder_defaults_to_unstarred_and_default_preset(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    response = authenticated_client.post_json(CREATE, {"parent": str(tmp_path), "name": "empty"})
    assert response.status_code == 200
    assert (root / "conventions.md").read_text().startswith("# BundleWalker Conventions")
    assert not WorkspaceManager().named("empty").favorite


def test_launcher_creates_independent_bound_cockpits(tmp_path: Path) -> None:
    app = create_web_app(
        None, expected_host="127.0.0.1:41414", sessions=BrowserSessionStore("secret")
    )
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get(BOOKMARKS).status_code == 403
        landing = client.get("/bootstrap?token=secret", follow_redirects=False)
        assert landing.headers["location"] == "/workspaces"
        assert client.get("/workspaces").status_code == 200
        assert client.get("/api/v1/workspace").status_code == 404
        listing = client.get(BOOKMARKS).json()
        assert listing["items"] == []
        headers = {"origin": ORIGIN, "x-bundlewalker-csrf": listing["csrf_token"]}
        assert client.post(BOOKMARKS, json={}).status_code == 403
        prefixes: list[str] = []
        for name in ("first", "second"):
            root = initialize_workspace(tmp_path / name).root
            saved = client.post(BOOKMARKS, headers=headers, json={"path": str(root)})
            assert saved.status_code == 200
            item = next(i for i in saved.json()["items"] if i["name"] == name)
            opened = client.post(BOOKMARKS + "/open", headers=headers, json={"id": item["id"]})
            assert opened.status_code == 200
            prefix = "/w/" + opened.json()["key"]
            assert "HttpOnly" in opened.headers["set-cookie"]
            assert f"Path={prefix}" in opened.headers["set-cookie"]
            assert client.get(prefix + "/").status_code == 200
            prefixes.append(prefix)

        first, second = prefixes
        assert first != second
        a = client.get(first + "/api/v1/workspace").json()
        b = client.get(second + "/api/v1/workspace").json()
        assert a["display_name"] == "first"
        assert b["display_name"] == "second"
        assert len({a["csrf_token"], b["csrf_token"], listing["csrf_token"]}) == 3
        headers["x-bundlewalker-csrf"] = a["csrf_token"]
        assert client.post(first + "/api/v1/lint", headers=headers, json={}).status_code == 200
        assert client.post(second + "/api/v1/lint", headers=headers, json={}).status_code == 403
        assert client.post(BOOKMARKS + "/open", headers=headers, json={}).status_code == 403
        assert client.get(BOOKMARKS).json()["items"][0]["name"] == "second"


def test_separate_launches_do_not_replace_a_browsers_root_cookie() -> None:
    def session_cookie(port: int) -> str:
        host = f"127.0.0.1:{port}"
        app = create_web_app(None, expected_host=host, sessions=BrowserSessionStore("secret"))
        with TestClient(app, base_url=f"http://{host}") as client:
            response = client.get("/bootstrap?token=secret", follow_redirects=False)
            return response.headers["set-cookie"].partition("=")[0]

    assert session_cookie(41414) != session_cookie(41415)


def test_catalog_edits_validate_the_exact_root_and_do_not_change_live_files(tmp_path: Path) -> None:
    parent = initialize_workspace(tmp_path / "parent").root
    nested = initialize_workspace(parent / "notes").root
    app = create_web_app(
        None, expected_host="127.0.0.1:41414", sessions=BrowserSessionStore("secret")
    )
    with TestClient(app, base_url=ORIGIN) as client:
        client.get("/bootstrap?token=secret")
        token = client.get(BOOKMARKS).json()["csrf_token"]
        headers = {"origin": ORIGIN, "x-bundlewalker-csrf": token}
        for path in ("relative", str(parent / "wiki"), str(tmp_path / "private")):
            invalid = client.post(BOOKMARKS, headers=headers, json={"path": path})
            assert invalid.status_code == 422 and path not in invalid.text
        added = client.post(BOOKMARKS, headers=headers, json={"path": str(nested)})
        ident = added.json()["items"][0]["id"]
        update = {"id": ident, "name": "New label", "favorite": True}
        edited = client.post(BOOKMARKS + "/edit", headers=headers, json=update)
        assert edited.json()["items"][0]["favorite"]
        assert edited.json()["items"][0]["name"] == "New label"
        nested.rename(parent / "moved")
        assert client.get(BOOKMARKS).json()["items"][0]["available"] is False
        assert (
            client.post(BOOKMARKS + "/open", headers=headers, json={"id": ident}).status_code == 422
        )
        nested.symlink_to(parent / "moved", target_is_directory=True)
        assert (
            client.post(BOOKMARKS + "/open", headers=headers, json={"id": ident}).status_code == 422
        )
        assert (
            client.post(
                BOOKMARKS + "/open", headers=headers, json={"id": ident, "path": str(parent)}
            ).status_code
            == 422
        )
        removed = client.post(BOOKMARKS + "/remove", headers=headers, json={"id": ident})
        assert removed.json()["items"] == []
        assert (
            client.post(BOOKMARKS + "/open", headers=headers, json={"id": ident}).status_code == 422
        )
        assert (nested / "bundlewalker.toml").is_file()


def test_custom_name_distinguishes_the_cockpit_and_corrupt_history_does_not_block_it(
    tmp_path: Path,
) -> None:
    root = initialize_workspace(tmp_path / "notes")
    manager = WorkspaceManager()
    manager.add(root.root, "Field work")
    app = create_web_app(
        WorkspaceApplication(root),
        expected_host="127.0.0.1:41414",
        sessions=BrowserSessionStore("secret"),
    )
    with TestClient(app, base_url=ORIGIN) as client:
        client.get("/bootstrap?token=secret")
        assert client.get("/api/v1/workspace").json()["display_name"] == "Field work"
        manager.path.write_text("invalid", encoding="utf-8")
        assert client.get("/api/v1/workspace").json()["display_name"] == "notes"
        assert client.get(BOOKMARKS).status_code == 400
        assert manager.path.read_text(encoding="utf-8") == "invalid"
