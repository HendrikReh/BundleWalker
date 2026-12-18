# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from hashlib import sha256
from pathlib import Path
from typing import Any

from tests.interfaces.web.conftest import AuthenticatedWebClient

EDIT = "/api/v1/explorer/edits"
COMPARE = "/api/v1/explorer/compare"


def request(page: Path, action: str, **options: object) -> dict[str, object]:
    return {
        "id": page.parent.name + "/" + page.stem,
        "digest": sha256(page.read_bytes()).hexdigest(),
        "action": action,
        **options,
    }


def resolve(
    client: AuthenticatedWebClient, review: dict[str, Any], decision: str = "apply"
) -> None:
    assert (
        client.post_json(f"/api/v1/reviews/{review['review_id']}/{decision}", {}).status_code == 200
    )


def test_verification_edit_and_lifecycle_are_separate_reviews(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    client = authenticated_client
    page = tmp_path / "knowledge" / "wiki" / "topics" / "agents.md"
    page.write_text(page.read_text().replace("type: Topic", "type: Topic\nx-team: {label: atlas}"))
    before = page.read_bytes()
    payload = request(page, "verify", actor="alice")
    first = client.post_json(EDIT, payload)
    assert first.status_code == 200
    assert "human:alice" in first.json()["diff"]
    assert client.post_json(EDIT, payload).status_code == 409
    assert page.read_bytes() == before
    resolve(client, first.json(), "discard")
    assert page.read_bytes() == before
    resolve(client, client.post_json(EDIT, payload).json())
    assert "human:alice" in page.read_text()
    assert "x-bundlewalker-content-sha256" in page.read_text()

    def current_page() -> dict[str, Any]:
        return next(
            p for p in client.get("/api/v1/explorer").json()["pages"] if p["id"] == "topics/agents"
        )

    assert current_page()["bound"] is True
    verified = page.read_bytes()
    page.write_text(page.read_text() + "\nExternal edit.\n")
    assert current_page()["bound"] is False
    assert current_page()["trust"] == "unverified"
    page.write_bytes(verified)
    assert client.post_json(EDIT, payload).status_code == 422
    edit = client.post_json(
        EDIT,
        request(page, "edit", actor="bob", title="Revised", body="# Revised\n\nBetter notes.\n"),
    )
    assert edit.status_code == 200
    resolve(client, edit.json())
    assert "x-team: {label: atlas}" in page.read_text()
    assert "Better notes." in page.read_text()
    item = next(
        p for p in client.get("/api/v1/explorer").json()["pages"] if p["id"] == "topics/agents"
    )
    assert item["historical"] == 1 and item["trust"] == "unverified"
    life = client.post_json(
        EDIT,
        request(
            page,
            "lifecycle",
            status="deprecated",
            successor="entities/tools",
            deadline="2026-01-02",
        ),
    )
    assert life.status_code == 200
    resolve(client, life.json())
    assert "superseded_by: /entities/tools.md" in page.read_text()
    assert "2026-01-02" in page.read_text()


def test_refuses_unsafe_or_unverifiable_edits(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    page = tmp_path / "knowledge" / "wiki" / "topics" / "agents.md"
    for payload in [
        request(page, "verify", actor=""),
        request(page, "edit", actor="user", title="Text", body="Wrong [1]."),
        request(page, "lifecycle", status="deprecated", successor="topics/agents"),
        request(page, "lifecycle", status="stable", successor="entities/tools"),
        request(page, "lifecycle", status="stable", deadline="yesterday"),
        request(page, "lifecycle", status="deprecated", successor="entities/missing"),
        request(page, "verify", actor="alice", id="../elsewhere"),
    ]:
        assert authenticated_client.post_json(EDIT, payload).status_code == 422
    assert authenticated_client.get("/api/v1/review").json() is None


def test_update_preserves_original_and_redirects_after_apply(
    authenticated_client: AuthenticatedWebClient, tmp_path: Path
) -> None:
    root = tmp_path / "knowledge"
    content = b"original\n"
    digest = sha256(content).hexdigest()
    raw = root / "raw" / "old.txt"
    raw.write_bytes(content)
    old = root / "wiki" / "sources" / "old.md"
    old.write_text(
        f"---\ntype: Source\ntitle: Notes\nsource_sha256: {digest}\n"
        f"resource: urn:bundlewalker:source:sha256:{digest}\n"
        "raw_path: raw/old.txt\n---\nNotes\n"
    )
    client = authenticated_client
    payload = request(old, "version", source_name="next.txt", content="updated\n")
    preview = client.post_json(COMPARE, payload)
    assert preview.status_code == 200 and "+updated" in preview.json()["diff"]
    assert client.get("/api/v1/review").json() is None
    prepared = client.post_json(EDIT, payload)
    assert prepared.status_code == 200
    assert len(prepared.json()["changed_paths"]) == 2
    assert "deprecated" not in old.read_text()
    assert list(raw.parent.iterdir()) == [raw]
    resolve(client, prepared.json())
    assert raw.read_bytes() == content
    assert "status: deprecated" in old.read_text()
    assert "superseded_by: /sources/" in old.read_text()
    second = request(old, "version", source_name="again.txt", content="third")
    assert client.post_json(EDIT, second).status_code == 422
    assert {p.read_bytes() for p in raw.parent.iterdir()} == {content, b"updated\n"}
