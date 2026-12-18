# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

import pytest
from mcp import types
from mcp.client.session import ClientSession
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import AnyUrl, BaseModel

from bundlewalker.application import WorkspaceApplication
from bundlewalker.domain import Citation, CitedAnswer, OkfMetadata
from bundlewalker.interfaces.mcp import create_mcp_server
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis
from bundlewalker.workspace import Workspace, initialize_workspace

NOW = datetime(2026, 7, 17, 12, tzinfo=UTC)


class _RawReadResourceParams(BaseModel):
    uri: str


class _RawReadResourceRequest(BaseModel):
    method: Literal["resources/read"] = "resources/read"
    params: _RawReadResourceParams


async def _read_raw_resource(session: ClientSession, uri: str) -> types.ReadResourceResult:
    request = _RawReadResourceRequest(params=_RawReadResourceParams(uri=uri))
    return await session.send_request(
        cast(types.ClientRequest, request),
        types.ReadResourceResult,
    )


def _workspace(tmp_path: Path, *, concept_count: int = 2) -> Workspace:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    for index in range(concept_count):
        concept_id = "topics/agents" if index == 0 else f"topics/concept-{index:03}"
        title = "Agents" if index == 0 else f"Concept {index:03}"
        path = workspace.wiki_dir / f"{concept_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            render_document(
                OkfMetadata(
                    type="Topic",
                    title=title,
                    description=f"Knowledge for {title}.",
                    tags=["test"],
                    timestamp=NOW,
                ),
                f"# {title}\n\nTest knowledge.\n",
            ),
            encoding="utf-8",
        )
    regenerate_indexes(workspace.wiki_dir)
    return workspace


@pytest.fixture
def application(tmp_path: Path) -> WorkspaceApplication:
    return WorkspaceApplication(_workspace(tmp_path))


@pytest.fixture
def application_with_pending_review(tmp_path: Path) -> WorkspaceApplication:
    workspace = _workspace(tmp_path, concept_count=101)
    prepare_synthesis(
        workspace,
        AnsweredQuestion(
            answer=CitedAnswer(
                title="Agent tools",
                body="# Answer\n\nAgents can use tools [1].\n",
                citations=[Citation(number=1, concept_id="topics/agents")],
            ),
            read_ids=frozenset({"topics/agents"}),
        ),
        occurred_at=NOW,
    )
    return WorkspaceApplication(workspace)


async def test_mcp_lists_and_reads_concept_resources(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        listed = await session.list_resources()
        uri = next(
            resource.uri for resource in listed.resources if "topics/agents" in str(resource.uri)
        )
        read = await session.read_resource(uri)

    content = read.contents[0]
    assert isinstance(content, types.TextResourceContents)
    assert content.mimeType == "text/markdown"
    assert "# Agents" in content.text


async def test_mcp_resource_listing_paginates_without_duplicates(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application_with_pending_review)

    async with create_connected_server_and_client_session(server) as session:
        first = await session.list_resources()
        assert first.nextCursor is not None
        second = await session.list_resources(
            params=types.PaginatedRequestParams(cursor=first.nextCursor)
        )

    first_concepts = {
        str(resource.uri)
        for resource in first.resources
        if str(resource.uri).startswith("bundlewalker://concept/")
    }
    second_concepts = {
        str(resource.uri)
        for resource in second.resources
        if str(resource.uri).startswith("bundlewalker://concept/")
    }
    assert len(first_concepts) == 100
    assert len(second_concepts) == 1
    assert first_concepts.isdisjoint(second_concepts)
    assert second.nextCursor is None


async def test_pending_review_resource_is_listed_only_on_first_page(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application_with_pending_review)

    async with create_connected_server_and_client_session(server) as session:
        first = await session.list_resources()
        assert first.nextCursor is not None
        second = await session.list_resources(
            params=types.PaginatedRequestParams(cursor=first.nextCursor)
        )

    pending_uri = "bundlewalker://review/pending"
    assert pending_uri in {str(resource.uri) for resource in first.resources}
    assert pending_uri not in {str(resource.uri) for resource in second.resources}


async def test_pending_review_resource_contains_exact_persisted_diff(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    expected = await application_with_pending_review.get_pending_review()
    assert expected is not None
    server = create_mcp_server(application_with_pending_review)

    async with create_connected_server_and_client_session(server) as session:
        read = await session.read_resource(AnyUrl("bundlewalker://review/pending"))

    content = read.contents[0]
    assert isinstance(content, types.TextResourceContents)
    assert content.mimeType == "text/markdown"
    assert expected.diff in content.text


async def test_mcp_lists_the_exact_concept_resource_template(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        listed = await session.list_resource_templates()

    assert listed.resourceTemplates == [
        types.ResourceTemplate(
            name="bundlewalker-concept",
            title="BundleWalker concept",
            uriTemplate="bundlewalker://concept/{+concept_id}",
            description="Read one OKF concept from the bound BundleWalker workspace.",
            mimeType="text/markdown",
        )
    ]


@pytest.mark.parametrize(
    "uri",
    [
        "https://concept/topics/agents",
        "bundlewalker://unknown/topics/agents",
        "bundlewalker://concept/topics/agents?view=full",
        "bundlewalker://concept/topics/agents#section",
        "bundlewalker://concept/topics//agents",
        "bundlewalker://concept/%2Fabsolute",
        "bundlewalker://concept/topics/%5Cagents",
        "bundlewalker://concept/topics/%00agents",
        "bundlewalker://concept/topics/%FFagents",
        "bundlewalker://review/other",
        "bundlewalker://review/pending?view=full",
        "bundlewalker://review/pending#diff",
    ],
)
async def test_mcp_rejects_invalid_resource_uris(
    application: WorkspaceApplication,
    uri: str,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        with pytest.raises(McpError, match="invalid resource URI"):
            await session.read_resource(AnyUrl(uri))


@pytest.mark.parametrize(
    "uri",
    [
        "bundlewalker://concept/topics/./agents",
        "bundlewalker://concept/junk/../topics/agents",
        "bundlewalker://concept/topics/%2E/agents",
        "bundlewalker://concept/junk/%2E%2E/topics/agents",
        "bundlewalker://review/./pending",
        "bundlewalker://review/other/../pending",
        "bundlewalker://review/%2E/pending",
        "bundlewalker://review/other/%2E%2E/pending",
    ],
)
async def test_mcp_rejects_raw_dot_segments_before_uri_normalization(
    application_with_pending_review: WorkspaceApplication,
    uri: str,
) -> None:
    server = create_mcp_server(application_with_pending_review)

    async with create_connected_server_and_client_session(server) as session:
        with pytest.raises(McpError, match="invalid resource URI"):
            await _read_raw_resource(session, uri)


@pytest.mark.parametrize(
    "uri",
    [
        "bundlewalker://concept/topics/agents?",
        "bundlewalker://concept/topics/agents#",
        "bundlewalker://review/pending?",
        "bundlewalker://review/pending#",
    ],
)
async def test_mcp_rejects_empty_query_and_fragment_delimiters(
    application_with_pending_review: WorkspaceApplication,
    uri: str,
) -> None:
    server = create_mcp_server(application_with_pending_review)

    async with create_connected_server_and_client_session(server) as session:
        with pytest.raises(McpError, match="invalid resource URI"):
            await _read_raw_resource(session, uri)


async def test_mcp_reports_a_bounded_error_for_a_missing_concept(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        with pytest.raises(McpError) as raised:
            await session.read_resource(AnyUrl("bundlewalker://concept/topics/missing"))

    message = str(raised.value)
    assert message == (
        "BundleWalker resource error: concept_not_found: concept does not exist: topics/missing"
    )
    assert str(application.workspace.root) not in message


async def test_a_resource_error_stays_short_for_a_very_long_concept_id(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)
    concept_id = "topics/" + "a" * 2_000

    async with create_connected_server_and_client_session(server) as session:
        with pytest.raises(McpError) as raised:
            await session.read_resource(AnyUrl(f"bundlewalker://concept/{concept_id}"))

    message = str(raised.value)
    assert message.startswith(
        "BundleWalker resource error: concept_not_found: concept does not exist: topics/aaa"
    )
    assert len(message) < 256


async def test_one_invalid_wiki_file_does_not_hide_the_other_resources(
    application: WorkspaceApplication,
) -> None:
    broken = application.workspace.wiki_dir / "topics" / "broken.md"
    broken.write_text("---\ntype: [\n---\n", encoding="utf-8")
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        listed = await session.list_resources()
        read = await session.read_resource(AnyUrl("bundlewalker://concept/topics/agents"))
        with pytest.raises(McpError) as raised:
            await session.read_resource(AnyUrl("bundlewalker://concept/topics/broken"))

    uris = {str(resource.uri) for resource in listed.resources}
    assert "bundlewalker://concept/topics/agents" in uris
    assert "bundlewalker://concept/topics/broken" not in uris
    content = read.contents[0]
    assert isinstance(content, types.TextResourceContents)
    assert "# Agents" in content.text
    message = str(raised.value)
    assert message == (
        "BundleWalker resource error: okf_error: "
        "concept is not a valid OKF document; run lint for the reason"
    )
    assert str(application.workspace.root) not in message


async def test_mcp_reports_an_error_when_no_review_is_pending(
    application: WorkspaceApplication,
) -> None:
    server = create_mcp_server(application)

    async with create_connected_server_and_client_session(server) as session:
        with pytest.raises(McpError, match="pending review was not found"):
            await session.read_resource(AnyUrl("bundlewalker://review/pending"))


async def test_reader_hides_pending_review_and_refuses_direct_resolution(
    application_with_pending_review: WorkspaceApplication,
) -> None:
    app = application_with_pending_review
    pending = await app.get_pending_review()
    assert pending is not None
    async with create_connected_server_and_client_session(
        create_mcp_server(app, read_only=True)
    ) as client:
        first = await client.list_resources()
        assert len(first.resources) == 100 and first.nextCursor
        second = await client.list_resources(
            params=types.PaginatedRequestParams(cursor=first.nextCursor)
        )
        assert len(second.resources) == 1 and second.nextCursor is None
        with pytest.raises(McpError):
            await client.read_resource(AnyUrl("bundlewalker://review/pending"))
        for tool in ("apply_review", "discard_review"):
            result = await client.call_tool(tool, {"review_id": pending.review_id})
            assert result.isError and pending.diff not in str(result.content)
    assert await app.get_pending_review() == pending
