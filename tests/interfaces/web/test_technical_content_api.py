# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Ordinary technical text must travel through the web API unchanged.

A wiki about software names files, endpoints and URIs. None of that is a server path. A
review that contains such text has to stay visible and resolvable in the cockpit, in the
model's summary as much as in the proposed documents.
"""

from __future__ import annotations

import re
from typing import Protocol

import pytest
from httpx2 import Response

from bundlewalker.agents.common import AgentDependencies
from bundlewalker.agents.ingest import AgentModel
from bundlewalker.application import ApplicationDependencies, WorkspaceApplication
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    ConceptType,
    DraftConcept,
)
from bundlewalker.workspace import RawSource


class AuthenticatedWebClient(Protocol):
    def get(self, path: str) -> Response: ...

    def post_json(self, path: str, body: object) -> Response: ...


TECHNICAL_TEXT = [
    pytest.param("Edit /etc/hosts and restart the resolver.", id="unix-path"),
    pytest.param(r"Open C:\Windows\System32\drivers\etc\hosts as administrator.", id="windows"),
    pytest.param(r"Mount \\fileserver\share before the backup.", id="unc-path"),
    pytest.param("Call GET /api/v1/users to list the accounts.", id="http-endpoint"),
    pytest.param("Objects live under s3://bucket/reports/2026.", id="s3-uri"),
    pytest.param("Browsers open file:///etc/passwd as plain text.", id="file-uri"),
    pytest.param("A bookmarklet starts with javascript:alert(1).", id="javascript-uri"),
    pytest.param("Write <b>bold</b>, never <script>alert(1)</script>.", id="html"),
    pytest.param("Clone ssh://git@example.com/team%2Frepo.git first.", id="encoded-scheme"),
    pytest.param("The socket is http://localhost:8080/../admin on that host.", id="odd-url"),
]


def _runner(*, summary: str, claim: str):
    async def run(
        model: AgentModel,
        _dependencies: AgentDependencies,
        source: RawSource,
    ) -> tuple[ChangeSet, frozenset[str]]:
        assert model == "test:model"
        return (
            ChangeSet(
                summary=summary,
                source_sha256=source.sha256,
                drafts=[
                    DraftConcept(
                        operation=ChangeOperation.CREATE,
                        path=source.concept_id,
                        type=ConceptType.SOURCE,
                        title="Operations notes",
                        description="Notes submitted through the local web interface.",
                        tags=["notes"],
                        body=f"# Operations notes\n\n{claim} [1]\n",
                        citations=[
                            Citation(
                                number=1,
                                concept_id=source.concept_id,
                                start_line=1,
                                end_line=1,
                            )
                        ],
                    )
                ],
            ),
            frozenset(),
        )

    return run


def _prepare(client: AuthenticatedWebClient, content: str) -> Response:
    return client.post_json(
        "/api/v1/ingestions",
        {"source_name": "notes.md", "content": content, "model": "test:model"},
    )


@pytest.mark.parametrize("text", TECHNICAL_TEXT)
def test_technical_text_in_a_proposed_document_stays_reviewable(
    text: str,
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    application.dependencies = ApplicationDependencies(
        environment={},
        ingestion_runner=_runner(summary="Integrated operations notes.", claim=text),
    )

    prepared = _prepare(authenticated_client, f"{text}\n")

    assert prepared.status_code == 200, prepared.text
    review = prepared.json()["review"]
    claim = re.search(rf"^\+{re.escape(text)} \[\^(bw-[0-9a-f]{{16}})\]$", review["diff"], re.M)
    assert claim is not None, review["diff"]
    assert f"\n+[^{claim[1]}]: " in review["diff"]

    workspace = authenticated_client.get("/api/v1/workspace")
    assert workspace.status_code == 200, workspace.text
    assert workspace.json()["pending_review"]["review_id"] == review["review_id"]

    shown = authenticated_client.get("/api/v1/review")
    assert shown.status_code == 200, shown.text
    assert shown.json()["diff"] == review["diff"]

    discarded = authenticated_client.post_json(
        f"/api/v1/reviews/{review['review_id']}/discard",
        {},
    )
    assert discarded.status_code == 200, discarded.text
    assert authenticated_client.get("/api/v1/review").json() is None


@pytest.mark.parametrize("text", TECHNICAL_TEXT)
def test_technical_text_in_the_model_summary_stays_reviewable(
    text: str,
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    application.dependencies = ApplicationDependencies(
        environment={},
        ingestion_runner=_runner(summary=text, claim="The source contains evidence"),
    )

    prepared = _prepare(authenticated_client, "Evidence.\n")

    assert prepared.status_code == 200, prepared.text
    review = prepared.json()["review"]
    assert review["summary"] == text

    workspace = authenticated_client.get("/api/v1/workspace")
    assert workspace.status_code == 200, workspace.text
    assert workspace.json()["pending_review"]["summary"] == text

    shown = authenticated_client.get("/api/v1/review")
    assert shown.status_code == 200, shown.text
    assert shown.json()["summary"] == text

    applied = authenticated_client.post_json(
        f"/api/v1/reviews/{review['review_id']}/apply",
        {},
    )
    assert applied.status_code == 200, applied.text


def test_a_review_never_carries_the_workspace_location(
    application: WorkspaceApplication,
    authenticated_client: AuthenticatedWebClient,
) -> None:
    application.dependencies = ApplicationDependencies(
        environment={},
        ingestion_runner=_runner(
            summary="Integrated operations notes.",
            claim="The source contains evidence",
        ),
    )

    prepared = _prepare(authenticated_client, "Evidence.\n")

    assert prepared.status_code == 200, prepared.text
    root = str(application.workspace.root)
    for response in (
        prepared,
        authenticated_client.get("/api/v1/review"),
        authenticated_client.get("/api/v1/workspace"),
    ):
        assert root not in response.text
        assert ".bundlewalker" not in response.text
    headers = [
        line
        for line in prepared.json()["review"]["diff"].splitlines()
        if line.startswith(("--- ", "+++ "))
    ]
    assert headers
    assert all(line[4:] == "/dev/null" or line[4:].startswith("wiki/") for line in headers)
