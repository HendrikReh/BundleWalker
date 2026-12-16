# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What the web API answers when the selected model cannot be set up."""

from typing import Protocol

import pytest
from httpx2 import Response

from bundlewalker.application import ApplicationDependencies, WorkspaceApplication
from bundlewalker.domain import OkfMetadata
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document

SYNTHESIS_ID = "syntheses/current-agent-framework"
MISSING_KEY = "the agent model needs the OPENAI_API_KEY environment variable"
UNKNOWN_MODEL = "the agent model name is not known; check --model or BUNDLEWALKER_MODEL"


class AuthenticatedWebClient(Protocol):
    def post_json(self, path: str, body: object) -> Response: ...


@pytest.fixture(autouse=True)
def no_provider_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        pytest.param("/api/v1/ask", {"question": "What do agents use?"}, id="ask"),
        pytest.param("/api/v1/lint", {"semantic": True}, id="lint"),
        pytest.param(
            "/api/v1/ingestions",
            {"source_name": "notes.md", "content": "Agents can use tools.\n"},
            id="ingestion",
        ),
        pytest.param("/api/v1/syntheses", {"question": "What do agents use?"}, id="synthesis"),
        pytest.param(
            "/api/v1/refreshes",
            {"instruction": "Refresh this.", "concept_id": SYNTHESIS_ID},
            id="refresh",
        ),
    ],
)
@pytest.mark.parametrize(
    ("model", "message"),
    [
        pytest.param("openai:gpt-4o", MISSING_KEY, id="missing-key"),
        pytest.param("gpt-4o", UNKNOWN_MODEL, id="no-provider"),
        pytest.param("nonsense:model", UNKNOWN_MODEL, id="unknown-provider"),
    ],
)
async def test_a_model_that_cannot_be_set_up_is_a_bounded_configuration_error(
    application: WorkspaceApplication,
    browser_client: AuthenticatedWebClient,
    path: str,
    body: dict[str, object],
    model: str,
    message: str,
) -> None:
    synthesis = application.workspace.wiki_dir / f"{SYNTHESIS_ID}.md"
    synthesis.parent.mkdir(parents=True, exist_ok=True)
    synthesis.write_text(
        render_document(
            OkfMetadata(
                type="Synthesis",
                title="Current Agent Framework",
                description="A maintained decision framework.",
            ),
            "# Current answer\n\nAgents can use tools [1].\n\n"
            "# Citations\n\n[1] [Agents](/topics/agents.md)\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(application.workspace.wiki_dir)
    application.dependencies = ApplicationDependencies(environment={})

    response = browser_client.post_json(path, {**body, "model": model})

    assert response.status_code == 400, response.text
    assert response.json()["error"] == {
        "code": "configuration_error",
        "message": message,
        "retryable": False,
        "review_id": None,
        "diagnostic_id": None,
    }
    assert await application.get_pending_review() is None
