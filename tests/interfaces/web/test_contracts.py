# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Contract tests for the local web interface DTO boundary."""

from datetime import UTC, datetime
from typing import Literal

import pytest
from pydantic import ValidationError

from bundlewalker.application import (
    MAX_INLINE_SOURCE_CHARACTERS,
    MAX_QUESTION_CHARACTERS,
    AnswerResult,
    ConceptContent,
    ConceptPage,
    ConceptSearchResult,
    ConceptSummaryResult,
    IngestionResult,
    LintResult,
    MutationResult,
    PendingReviewSummary,
    RefreshResult,
    ReviewResult,
    SynthesisResult,
    WorkspaceStatus,
)
from bundlewalker.domain import (
    Citation,
    CitedAnswer,
    FindingOrigin,
    LintFinding,
    ReviewKind,
    ReviewStatus,
    Severity,
)
from bundlewalker.interfaces.mcp_schemas import MAX_MODEL_NAME_CHARACTERS
from bundlewalker.interfaces.web.contracts import (
    MAX_WEB_MODEL_NAME_CHARACTERS,
    MAX_WEB_REQUEST_BYTES,
    MAX_WEB_SOURCE_BYTES,
    WebAskRequest,
    WebIngestionRequest,
    WebLintRequest,
    WebRefreshRequest,
    WebSynthesisRequest,
    to_web_answer,
    to_web_concept,
    to_web_concept_page,
    to_web_ingestion,
    to_web_lint,
    to_web_mutation,
    to_web_refresh,
    to_web_review,
    to_web_search,
    to_web_synthesis,
    to_web_workspace,
)

REVIEW_ID = "a" * 32
CREATED_AT = datetime(2026, 7, 25, 12, 0, tzinfo=UTC)


def _review() -> ReviewResult:
    return ReviewResult(
        review_id=REVIEW_ID,
        kind=ReviewKind.INGESTION,
        status=ReviewStatus.PENDING,
        summary="Add agent notes",
        diff="diff --git a/topics/agents.md b/topics/agents.md\n",
        changed_paths=("topics/agents.md",),
        created_at=CREATED_AT,
        resource_uri="bundlewalker://review/pending",
    )


def _answer() -> AnswerResult:
    return AnswerResult(
        answer=CitedAnswer(
            title="Agent tools",
            body="Agents can use tools.",
            citations=[Citation(number=1, concept_id="topics/agents")],
        ),
        markdown="# Agent tools\n\nAgents can use tools. [1]\n",
    )


def _summary() -> ConceptSummaryResult:
    return ConceptSummaryResult(
        concept_id="topics/agents",
        type="Topic",
        title="Agents",
        description="How agents work.",
        tags=("agents",),
        resource_uri="bundlewalker://concept/topics/agents",
    )


def test_workspace_response_contains_safe_status_and_csrf() -> None:
    status = WorkspaceStatus(
        display_name="knowledge",
        config_version=3,
        concept_counts={"Topic": 1},
        pending_review=None,
    )

    response = to_web_workspace(status, csrf_token="csrf")

    assert response.csrf_token == "csrf"
    assert response.pending_review is None
    assert response.model_dump(mode="json") == {
        "display_name": "knowledge",
        "config_version": 3,
        "concept_counts": {"Topic": 1},
        "pending_review": None,
        "invalid_documents": 0,
        "csrf_token": "csrf",
    }
    assert "workspace_path" not in response.model_dump()
    assert "session_id" not in response.model_dump()


def test_workspace_response_carries_the_number_of_invalid_documents() -> None:
    status = WorkspaceStatus(
        display_name="knowledge",
        config_version=3,
        concept_counts={"Topic": 1},
        pending_review=None,
        invalid_documents=2,
    )

    response = to_web_workspace(status, csrf_token="csrf")

    assert response.invalid_documents == 2


def test_the_number_of_invalid_documents_cannot_be_negative() -> None:
    with pytest.raises(ValidationError):
        WorkspaceStatus(
            display_name="knowledge",
            config_version=3,
            concept_counts={},
            pending_review=None,
            invalid_documents=-1,
        )


TECHNICAL_TEXT = [
    "Review /Users/private/workspace/wiki/topics/agents.md",
    "Edit /etc/hosts, then call GET /api/v1/users.",
    r"Review C:\Users\private\workspace\wiki\topics\agents.md",
    r"Review \\server\share\workspace\wiki\topics\agents.md",
    "Review path:%25%32%66etc/passwd and path:relative%ZZ",
    "Objects live under s3://bucket/reports and ftp://example.com/etc/passwd.",
    "Open file:///etc/passwd, data:text/plain,x or javascript:alert('/etc/passwd').",
    "Write <b>bold</b>, never <script>alert(1)</script>.",
    "[Source](/sources/../private.md) and [Agents](/topics/%252e%252e/agents.md)",
    "[/etc/passwd](https://user:secret@example.com/guides/../private)",
]


@pytest.mark.parametrize("summary", TECHNICAL_TEXT)
def test_workspace_response_passes_the_pending_review_summary_through_unchanged(
    summary: str,
) -> None:
    status = WorkspaceStatus(
        display_name="knowledge",
        config_version=3,
        concept_counts={"Topic": 1},
        pending_review=PendingReviewSummary(
            review_id=REVIEW_ID,
            kind=ReviewKind.INGESTION,
            status=ReviewStatus.PENDING,
            summary=summary,
        ),
    )

    response = to_web_workspace(status, csrf_token="csrf")

    assert response.pending_review is not None
    assert response.pending_review.summary == summary


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (WebAskRequest, {"question": "Why?", "unexpected": True}),
        (WebLintRequest, {"semantic": False, "unexpected": True}),
        (
            WebIngestionRequest,
            {"source_name": "notes.md", "content": "Notes", "unexpected": True},
        ),
        (WebSynthesisRequest, {"question": "Why?", "unexpected": True}),
        (
            WebRefreshRequest,
            {
                "instruction": "Refresh this",
                "concept_id": "syntheses/agents",
                "unexpected": True,
            },
        ),
    ],
)
def test_request_contracts_reject_unknown_fields(
    model: type[WebAskRequest]
    | type[WebLintRequest]
    | type[WebIngestionRequest]
    | type[WebSynthesisRequest]
    | type[WebRefreshRequest],
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(payload)


@pytest.mark.parametrize(
    ("model", "field", "valid", "invalid"),
    [
        (
            WebAskRequest,
            "question",
            "q" * MAX_QUESTION_CHARACTERS,
            "q" * (MAX_QUESTION_CHARACTERS + 1),
        ),
        (
            WebSynthesisRequest,
            "question",
            "q" * MAX_QUESTION_CHARACTERS,
            "q" * (MAX_QUESTION_CHARACTERS + 1),
        ),
        (
            WebRefreshRequest,
            "instruction",
            "i" * MAX_QUESTION_CHARACTERS,
            "i" * (MAX_QUESTION_CHARACTERS + 1),
        ),
        (
            WebAskRequest,
            "model",
            "m" * MAX_MODEL_NAME_CHARACTERS,
            "m" * (MAX_MODEL_NAME_CHARACTERS + 1),
        ),
    ],
)
def test_request_limits_match_application_boundaries(
    model: type[WebAskRequest] | type[WebSynthesisRequest] | type[WebRefreshRequest],
    field: str,
    valid: str,
    invalid: str,
) -> None:
    base = (
        {"question": "Why?"}
        if model is not WebRefreshRequest
        else {"instruction": "Refresh", "concept_id": "syntheses/agents"}
    )
    assert model.model_validate({**base, field: valid})
    with pytest.raises(ValidationError):
        model.model_validate({**base, field: invalid})


def test_ingestion_rejects_source_over_character_or_utf8_byte_limit() -> None:
    assert MAX_WEB_SOURCE_BYTES == 4_000_000
    assert MAX_WEB_REQUEST_BYTES == 4_100_000
    assert WebIngestionRequest(
        source_name="notes.md",
        content="a" * MAX_INLINE_SOURCE_CHARACTERS,
    )

    with pytest.raises(ValidationError):
        WebIngestionRequest(
            source_name="notes.md",
            content="a" * (MAX_INLINE_SOURCE_CHARACTERS + 1),
        )

    byte_boundary = WebIngestionRequest(
        source_name="notes.md",
        content="😀" * MAX_INLINE_SOURCE_CHARACTERS,
    )
    assert len(byte_boundary.content.encode("utf-8")) == MAX_WEB_SOURCE_BYTES


@pytest.mark.parametrize("content", ["", " ", "\t\r\n"])
def test_ingestion_rejects_empty_or_whitespace_only_content(content: str) -> None:
    with pytest.raises(ValidationError, match="content"):
        WebIngestionRequest(source_name="notes.md", content=content)


@pytest.mark.parametrize(
    "source_name",
    [
        "notes",
        "notes.markdown",
        "notes.pdf",
        "notes.MD",
        ".md",
        ".txt",
        "folder/notes.md",
        r"folder\notes.md",
        "/tmp/notes.md",
        r"C:\temp\notes.md",
        "C:notes.md",
        ".",
        "..",
        "../notes.md",
        "..\\notes.md",
        "notes\nprivate.md",
        "notes\x00.md",
    ],
)
def test_ingestion_rejects_unsafe_or_unsupported_source_names(
    source_name: str,
) -> None:
    with pytest.raises(ValidationError, match="source_name"):
        WebIngestionRequest(source_name=source_name, content="Evidence.")


@pytest.mark.parametrize(
    "source_name",
    ["notes.md", "meeting notes.txt", "2026-07-26_agents.md", ".notes.md"],
)
def test_ingestion_accepts_safe_supported_source_names(source_name: str) -> None:
    request = WebIngestionRequest(source_name=source_name, content="Evidence.")

    assert request.source_name == source_name


def test_web_model_limit_matches_the_existing_adapter_contract() -> None:
    assert MAX_WEB_MODEL_NAME_CHARACTERS == MAX_MODEL_NAME_CHARACTERS


def test_review_mapper_omits_resource_uri_and_rejects_absolute_changed_paths() -> None:
    response = to_web_review(_review())

    assert response.model_dump(mode="json") == {
        "review_id": REVIEW_ID,
        "kind": "ingestion",
        "status": "pending",
        "summary": "Add agent notes",
        "diff": "diff --git a/topics/agents.md b/topics/agents.md\n",
        "changed_paths": ["topics/agents.md"],
        "created_at": "2026-07-25T12:00:00Z",
    }
    assert "resource_uri" not in response.model_dump()

    unsafe = _review().model_copy(update={"changed_paths": ("/Users/private/notes.md",)})
    with pytest.raises(ValueError, match="relative"):
        to_web_review(unsafe)


def test_review_mapper_preserves_valid_exact_diff_text() -> None:
    review = _review()

    response = to_web_review(review)

    assert response.diff == review.diff


@pytest.mark.parametrize("text", TECHNICAL_TEXT)
@pytest.mark.parametrize("field", ["summary", "diff"])
def test_review_mapper_passes_summary_and_diff_text_through_unchanged(
    field: str,
    text: str,
) -> None:
    value = (
        text
        if field == "summary"
        else (f"--- wiki/topics/agents.md\n+++ wiki/topics/agents.md\n@@ -1 +1,2 @@\n+{text}\n")
    )
    review = _review().model_copy(update={field: value})

    response = to_web_review(review)

    assert getattr(response, field) == value


def test_review_mapper_preserves_okf_provenance_frontmatter_in_exact_diff() -> None:
    diff = (
        "diff --git a/topics/agents.md b/topics/agents.md\n"
        "--- a/topics/agents.md\n"
        "+++ b/topics/agents.md\n"
        "@@ -5,3 +5,17 @@\n"
        " timestamp: 2026-07-15 12:00:00+00:00\n"
        "+generated:\n"
        "+  by: bundlewalker/0.5.0\n"
        "+  at: '2026-07-15T12:00:00Z'\n"
        "+sources:\n"
        "+- id: '1'\n"
        "+  resource: /sources/source-evidence.md\n"
        "+  title: Source evidence\n"
        "+  x-bundlewalker-raw-lines:\n"
        "+    start: 1\n"
        "+    end: 2\n"
        "+- id: '2'\n"
        "+  resource: urn:bundlewalker:source:sha256:" + "a" * 64 + "\n"
        "+  title: Raw evidence\n"
        " ---\n"
        "+Claim supported by source [1].\n"
    )
    review = _review().model_copy(update={"diff": diff})

    response = to_web_review(review)

    assert response.diff == diff


@pytest.mark.parametrize(
    "changed_path",
    [
        r"topics\agents.md",
        "C:topics/agents.md",
        "C:/topics/agents.md",
        "/topics/agents.md",
        r"\topics\agents.md",
        r"\\server\share\agents.md",
        "topics/../agents.md",
        "topics/./agents.md",
        "topics//agents.md",
        "topics/agents.md\nprivate",
        "topics/\x00agents.md",
    ],
)
def test_review_mapper_rejects_noncanonical_relative_changed_paths(
    changed_path: str,
) -> None:
    review = _review().model_copy(update={"changed_paths": (changed_path,)})

    with pytest.raises(ValueError, match="relative"):
        to_web_review(review)


@pytest.mark.parametrize(
    "changed_path",
    [
        "topics/agents.md",
        "topics/agent notes.md",
        "nested/topics/agents-v2.md",
    ],
)
def test_review_mapper_preserves_safe_forward_slash_changed_paths(
    changed_path: str,
) -> None:
    review = _review().model_copy(update={"changed_paths": (changed_path,)})

    response = to_web_review(review)

    assert response.changed_paths == (changed_path,)


def test_explicit_result_mappers_publish_only_web_fields() -> None:
    summary = _summary()
    content = ConceptContent(
        **summary.model_dump(exclude={"resource_uri"}),
        resource_uri=summary.resource_uri,
        markdown="# Agents\n",
        digest="b" * 64,
    )
    finding = LintFinding(
        origin=FindingOrigin.DETERMINISTIC,
        severity=Severity.WARNING,
        code="missing-description",
        message="Description is missing.",
        path="topics/agents.md",
        evidence_paths=["topics/agents.md"],
        remediation="Add a description.",
    )
    web_results = (
        to_web_concept_page(ConceptPage(items=(summary,), next_cursor="next")),
        to_web_concept(content),
        to_web_search(ConceptSearchResult(items=(summary,))),
        to_web_answer(_answer()),
        to_web_lint(LintResult(findings=(finding,), deterministic_has_errors=False)),
        to_web_ingestion(IngestionResult(status="duplicate", review=None)),
        to_web_synthesis(SynthesisResult(answer=_answer(), review=_review())),
        to_web_mutation(MutationResult(review_id=REVIEW_ID, status="applied")),
    )

    payload = [result.model_dump(mode="json") for result in web_results]

    assert all("resource_uri" not in str(item) for item in payload)
    assert payload[0]["items"][0]["concept_id"] == "topics/agents"
    assert payload[1]["markdown"] == "# Agents\n"
    assert payload[3]["markdown"].startswith("# Agent tools")
    assert payload[4]["findings"][0]["origin"] == "deterministic"
    assert payload[5] == {"status": "duplicate", "review": None}
    assert payload[6]["review"]["review_id"] == REVIEW_ID
    assert payload[7] == {"review_id": REVIEW_ID, "status": "applied"}


@pytest.mark.parametrize("status", ["current", "pending"])
def test_refresh_mapper_preserves_discriminated_states(
    status: Literal["current", "pending"],
) -> None:
    application_result = RefreshResult(
        status=status,
        concept_id="syntheses/agents",
        answer=_answer(),
        review=_review() if status == "pending" else None,
    )

    payload = to_web_refresh(application_result).model_dump(mode="json")

    assert payload["status"] == status
    if status == "current":
        assert payload["review"] is None
    else:
        assert payload["review"]["review_id"] == REVIEW_ID
