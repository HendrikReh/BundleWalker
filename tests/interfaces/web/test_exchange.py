# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from base64 import b64decode
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest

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


def test_cross_search_puts_exact_matches_before_the_limit(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    topics = tmp_path / "knowledge" / "wiki" / "topics"
    page = "---\ntype: Topic\ntitle: {}\n---\nCommon ground.\n"
    for number in range(60):
        (topics / f"page-{number:02}.md").write_text(page.format(f"Page {number}"))
    (topics / "zeta.md").write_text(page.format("Common"))
    item = WorkspaceManager().add(tmp_path / "knowledge")

    def search(query: str) -> dict[str, Any]:
        payload = {"ids": [item.id], "query": query}
        return authenticated_client.post_json("/api/v1/bookmarks/search", payload).json()

    result = search("common")
    assert result["truncated"] is True and len(result["hits"]) == 50
    assert [hit["id"] for hit in result["hits"][:2]] == ["topics/zeta", "topics/page-00"]
    (hit,) = search("topics/zeta")["hits"]
    assert hit["id"] == "topics/zeta"


@pytest.mark.parametrize("before", ["\u00df" * 400, "\u0130" * 400, "\ufb03" * 400, "a" * 400])
@pytest.mark.parametrize(
    "query,match", [("xyzzy", "Xyzzy"), ("STRASSE", "Stra\u00dfe"), ("stra\u00dfe", "STRASSE")]
)
def test_an_excerpt_shows_the_match_after_letters_that_grow_when_folded(
    authenticated_client: AuthenticatedWebClient,
    tmp_path: Path,
    before: str,
    query: str,
    match: str,
) -> None:
    page = tmp_path / "knowledge" / "wiki" / "topics" / "page.md"
    page.write_text(f"---\ntype: Topic\ntitle: Page\n---\n{before} {match} is here.\n")
    item = WorkspaceManager().add(tmp_path / "knowledge")

    payload = {"ids": [item.id], "query": query}
    result = authenticated_client.post_json("/api/v1/bookmarks/search", payload).json()

    (hit,) = result["hits"]
    assert hit["excerpt"] == f"{before[:69]} {match} is here."


def test_create_checked_copy_is_separate_and_rejects_drift(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    root = tmp_path / "Atlas"
    root.mkdir()
    (root / "index.md").write_text(
        "---\nokf_version: '0.3'\ntitle: Atlas\n---\n# Atlas\n\n- [Rate](rate.md)\n"
    )
    (root / "rate.md").write_text("---\ntype: Metric\ntitle: Rate\n---\n# Rate\n")
    asset = root / "chart.svg"
    asset.write_bytes(b"<svg/>")
    (root / ".secret").write_bytes(b"private")
    preview = "/api/v1/bookmarks/copy-preview"
    copy = "/api/v1/bookmarks/copy"
    client = authenticated_client
    view = client.post_json(preview, {"path": str(root)})
    assert view.status_code == 200
    assert view.json()["files"] == ["chart.svg", "index.md", "rate.md"]
    payload = {
        "path": str(root),
        "digest": view.json()["digest"],
        "parent": str(tmp_path),
        "name": "Atlas copy",
    }
    assert client.post_json(copy, {**payload, "parent": str(root)}).status_code == 422
    asset.write_bytes(b"<svg>changed</svg>")
    assert client.post_json(copy, payload).status_code == 422
    assert not (tmp_path / "Atlas copy").exists()
    asset.write_bytes(b"<svg/>")
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    response = client.post_json(copy, payload)
    assert response.status_code == 200
    assert {p.name: p.read_bytes() for p in root.iterdir()} == before
    workspace = WorkspaceManager().open(response.json()["id"])
    wiki = workspace.wiki_dir
    assert workspace.root == tmp_path / "Atlas copy"
    assert not (wiki / ".secret").exists()
    for name in view.json()["files"]:
        assert (wiki / name).read_bytes() == before[name]
    assert client.post_json(copy, payload).status_code == 422
