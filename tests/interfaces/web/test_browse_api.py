# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Authenticated workspace and concept browser API coverage."""

from typing import Protocol
from urllib.parse import quote

import pytest
from httpx2 import Response

from bundlewalker.application import WorkspaceApplication
from bundlewalker.domain import Citation, CitedAnswer
from bundlewalker.transactions import discard_pending_review
from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis
from tests.locks import workspace_held_elsewhere


class AuthenticatedWebClient(Protocol):
    csrf_token: str

    def get(self, path: str) -> Response: ...


def test_workspace_endpoint_returns_status_and_csrf(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    response = authenticated_client.get("/api/v1/workspace")

    assert response.status_code == 200
    assert response.json() == {
        "display_name": "knowledge",
        "config_version": 1,
        "concept_counts": {"Entity": 1, "Topic": 1},
        "pending_review": None,
        "invalid_documents": 0,
        "csrf_token": authenticated_client.csrf_token,
    }


@pytest.mark.usefixtures("impatient_for_the_workspace")
def test_a_workspace_another_process_keeps_busy_is_a_retryable_503(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    # A workspace that has had a review coordinates every later read with other processes.
    prepared = prepare_synthesis(
        application.workspace,
        AnsweredQuestion(
            answer=CitedAnswer(
                title="Existing proposal",
                body="Agents can use tools [1].",
                citations=[Citation(number=1, concept_id="topics/agents")],
            ),
            read_ids=frozenset({"topics/agents"}),
        ),
    )
    discard_pending_review(prepared.workspace, prepared.transaction_id)

    with workspace_held_elsewhere(application.workspace.root):
        response = authenticated_client.get("/api/v1/workspace")
    afterwards = authenticated_client.get("/api/v1/workspace")

    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "workspace_busy",
            "message": "workspace is busy; try again",
            "retryable": True,
            "review_id": None,
            "diagnostic_id": None,
        }
    }
    assert afterwards.status_code == 200


def test_one_invalid_wiki_file_does_not_take_the_cockpit_down(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    broken = application.workspace.wiki_dir / "topics" / "broken.md"
    broken.write_text("not front matter, but it mentions agents\n", encoding="utf-8")

    workspace = authenticated_client.get("/api/v1/workspace")
    page = authenticated_client.get("/api/v1/concepts")
    search = authenticated_client.get("/api/v1/concepts/search?query=agents")
    concept = authenticated_client.get("/api/v1/concepts/topics/agents")

    assert workspace.status_code == 200
    assert workspace.json()["invalid_documents"] == 1
    assert workspace.json()["concept_counts"] == {"Entity": 1, "Topic": 1}
    assert page.status_code == 200
    assert [item["concept_id"] for item in page.json()["items"]] == [
        "entities/tools",
        "topics/agents",
    ]
    assert search.status_code == 200
    assert search.json()["items"][0]["concept_id"] == "topics/agents"
    assert concept.status_code == 200


def test_reading_an_invalid_wiki_file_says_what_is_wrong_without_its_location(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    broken = application.workspace.wiki_dir / "topics" / "broken.md"
    broken.write_text("not front matter\n", encoding="utf-8")

    response = authenticated_client.get("/api/v1/concepts/topics/broken")

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "okf_error",
            "message": "concept is not a valid OKF document; run lint for the reason",
            "retryable": False,
            "review_id": None,
            "diagnostic_id": None,
        }
    }
    assert str(application.workspace.root) not in response.text


def test_hierarchical_concept_id_uses_path_converter(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    response = authenticated_client.get("/api/v1/concepts/topics/agents")

    assert response.status_code == 200
    assert response.json()["concept_id"] == "topics/agents"
    assert response.json()["title"] == "Agents"


def test_concept_page_is_bounded_and_passes_through_opaque_cursor(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    first = authenticated_client.get("/api/v1/concepts?limit=1")
    cursor = first.json()["next_cursor"]
    second = authenticated_client.get(f"/api/v1/concepts?limit=1&cursor={quote(cursor, safe='')}")

    assert first.status_code == 200
    assert cursor is not None
    assert second.status_code == 200
    assert first.json()["items"][0]["concept_id"] != second.json()["items"][0]["concept_id"]
    assert second.json()["next_cursor"] is None


def test_search_passes_query_type_and_limit(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    response = authenticated_client.get("/api/v1/concepts/search?query=tools&type=Entity&limit=1")

    assert response.status_code == 200
    assert [item["concept_id"] for item in response.json()["items"]] == ["entities/tools"]


def test_search_route_precedes_hierarchical_concept_route(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    response = authenticated_client.get("/api/v1/concepts/search?query=agents")

    assert response.status_code == 200
    assert response.json()["items"][0]["concept_id"] == "topics/agents"


def test_invalid_page_and_search_parameters_are_bounded_json_errors(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    responses = (
        authenticated_client.get("/api/v1/concepts?limit=not-a-number"),
        authenticated_client.get("/api/v1/concepts?limit=101"),
        authenticated_client.get("/api/v1/concepts/search?query=&limit=1"),
        authenticated_client.get("/api/v1/concepts/search?query=agents&limit=11"),
    )

    for response in responses:
        assert response.status_code == 422
        body = response.json()
        assert body["error"]["code"] == "invalid_input"
        assert body["error"]["retryable"] is False
        assert len(body["error"]["message"]) <= 200


def test_dot_segments_are_rejected_before_concept_lookup(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    response = authenticated_client.get("/api/v1/concepts/topics/%2E%2E/agents")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_hierarchical_concept_id_is_not_double_decoded(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    # TestClient performs URL parsing before Starlette receives the already-decoded ASGI path.
    # Three encoded layers therefore leave one literal encoded layer at the route handler.
    response = authenticated_client.get("/api/v1/concepts/topics/%25252E%25252E/agents")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "concept_not_found"


def test_missing_concept_returns_safe_not_found_without_absolute_paths(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    response = authenticated_client.get("/api/v1/concepts/topics/missing")

    assert response.status_code == 404
    serialized = response.text
    assert response.json()["error"]["code"] == "concept_not_found"
    assert "/tmp/" not in serialized
    assert "/private/" not in serialized
    assert "resource_uri" not in serialized


def test_concept_responses_do_not_expose_server_paths(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    response = authenticated_client.get("/api/v1/concepts/topics/agents")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "concept_id",
        "type",
        "title",
        "description",
        "tags",
        "markdown",
        "digest",
    }
    assert "resource_uri" not in response.text
