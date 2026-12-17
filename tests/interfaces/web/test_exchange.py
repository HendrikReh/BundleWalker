# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from base64 import b64decode
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from bundlewalker.application.bookmarks import WorkspaceManager
from tests.interfaces.web.conftest import AuthenticatedWebClient


def test_portable_export_includes_exact_visible_wiki_only(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    root = tmp_path / "knowledge"
    wiki = root / "wiki"
    (root / "raw" / "private.txt").write_text("private")
    (wiki / ".hidden").write_text("private")
    (wiki / "photo.jpg").write_bytes(b"\xff\xd8")
    endpoint = "/api/v1/explorer/export"
    result = authenticated_client.post_json(endpoint, {})
    assert result.status_code == 200
    with ZipFile(BytesIO(b64decode(result.json()["archive"]))) as archive:
        assert {k: archive.read(k) for k in archive.namelist()} == {
            str(p.relative_to(wiki)): p.read_bytes()
            for p in wiki.rglob("*")
            if p.is_file() and not p.name.startswith(".")
        }
    (wiki / "unsafe").symlink_to(root / "raw" / "private.txt")
    assert authenticated_client.post_json(endpoint, {}).status_code == 422


def test_cross_search_only_uses_selected_bookmarks(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    manager = WorkspaceManager()
    item = manager.add(tmp_path / "knowledge")
    before = manager.entries()
    endpoint = "/api/v1/bookmarks/search"
    for ids in ([], [str(tmp_path / "knowledge")], [item.id, item.id]):
        assert (
            authenticated_client.post_json(endpoint, {"ids": ids, "query": "Agents"}).status_code
            == 422
        )
    missing = "0" * 32
    result = authenticated_client.post_json(
        endpoint, {"ids": [missing, item.id], "query": "CAN USE"}
    )
    assert result.status_code == 200
    assert result.json()["unavailable"] == [missing]
    (hit,) = result.json()["hits"]
    assert hit["bookmark"] == item.id and hit["id"] == "topics/agents"
    assert "can use" in hit["excerpt"] and str(tmp_path) not in result.text
    assert manager.entries() == before
    assert (
        authenticated_client.post_json(endpoint, {"ids": [missing], "query": "Agents"}).json()[
            "hits"
        ]
        == []
    )
