# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

from tests.interfaces.web.conftest import AuthenticatedWebClient

OPEN = "/api/v1/bookmarks/explore"
EXPLORE = "/api/v1/explorer"


def sample(directory: Path) -> None:
    directory.mkdir()
    (directory / "index.md").write_text(
        "---\nokf_version: '0.3'\ntitle: Atlas\nlicense: CC0-1.0\n---\n# Atlas\n"
    )
    (directory / "old.md").write_text(
        "---\ntype: Metric\nstatus: deprecated\nsuperseded_by: /live.md\n---\nOld method\n"
    )
    (directory / "live.md").write_text(
        "---\ntype: Metric\ntitle: Margin\n"
        "verified: {by: 'human:editor', at: '2026-03-01'}\nstale_after: '2020-06-01'\n"
        "sources: [{resource: /old.md}]\n---\n"
        "[Old](old.md) and [Lost](missing.md)\n"
    )
    (directory / "broken.md").write_text("---\ntype: [\n---\n")
    (directory / "README.md").write_text("plain prose")
    (directory / ".private.md").write_text("---\ntype: Secret\n---\nprivate content")


def test_read_only_folder_preserves_custom_types_and_reports_broken_references(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    root = tmp_path / "atlas"
    sample(root)
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    assert authenticated_client.post(OPEN, content=b"{}").status_code == 403
    response = authenticated_client.post_json(OPEN, {"path": str(root)})
    assert response.status_code == 200
    view = response.json()
    assert (view["title"], view["version"], view["license"]) == ("Atlas", "0.3", "CC0-1.0")
    pages = {p["id"]: p for p in view["pages"]}
    assert set(pages) == {"live", "old"}
    assert pages["live"]["trust"] == "human-reviewed"
    assert pages["live"]["freshness"] == "stale"
    assert pages["live"]["type"] == "Metric"
    assert {e["field"] for e in pages["live"]["links"]} == {"sources.resource", "body"}
    assert pages["old"]["links"][0]["target"] == "live"
    assert any(i["code"] == "LINK001" for i in view["issues"])
    assert any(i["severity"] == "error" for i in view["issues"])
    assert "private content" not in response.text and str(root) not in response.text
    assert {p.name: p.read_bytes() for p in root.iterdir()} == before


def test_rejects_unsafe_folder_without_disclosing_files(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    root = tmp_path / "atlas"
    sample(root)
    (root / "escape.md").symlink_to(tmp_path / "knowledge" / "wiki" / "topics" / "agents.md")
    for path in (str(root), str(root / ".."), "relative", str(tmp_path / "missing")):
        response = authenticated_client.post_json(OPEN, {"path": path})
        assert response.status_code == 422
        assert str(tmp_path) not in response.text


def test_cockpit_only_explores_its_bound_wiki(authenticated_client: AuthenticatedWebClient) -> None:
    response = authenticated_client.get(EXPLORE + "?path=/")
    assert response.status_code == 200
    assert {p["id"] for p in response.json()["pages"]} == {"topics/agents", "entities/tools"}
    assert authenticated_client.get("/explore").status_code == 200


def test_original_is_bound_to_source_and_digest(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    from hashlib import sha256

    root = tmp_path / "knowledge"
    content = b"one\nimportant\nthree\n"
    digest = sha256(content).hexdigest()
    raw = root / "raw" / "notes.md"
    raw.write_bytes(content)
    source = root / "wiki" / "sources" / "notes.md"
    source.write_text(
        f"---\ntype: Source\nsource_sha256: {digest}\n"
        f"resource: urn:bundlewalker:source:sha256:{digest}\n"
        "raw_path: raw/notes.md\n---\nNotes"
    )
    payload = {
        "id": "sources/notes",
        "digest": sha256(source.read_bytes()).hexdigest(),
        "start": 2,
        "end": 2,
    }
    endpoint = EXPLORE + "/passage"
    response = authenticated_client.post_json(endpoint, payload)
    assert response.status_code == 200
    assert response.json()["lines"] == ["one", "important", "three"]
    assert (
        authenticated_client.post_json(endpoint, {**payload, "id": "../private"}).status_code == 422
    )
    complete = authenticated_client.post_json(endpoint, {**payload, "start": 1, "end": None})
    assert complete.json()["lines"] == ["one", "important", "three"]
    raw.write_text("changed")
    result = authenticated_client.post_json(endpoint, payload)
    assert result.status_code == 422 and "changed" not in result.text
