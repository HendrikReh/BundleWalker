# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Explicit, browser-safe contracts for the local web interface."""

import re
import unicodedata
from typing import Annotated, Final, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from bundlewalker.application import (
    MAX_INLINE_SOURCE_CHARACTERS,
    MAX_QUESTION_CHARACTERS,
    MAX_SOURCE_NAME_CHARACTERS,
    AnswerResult,
    ConceptContent,
    ConceptPage,
    ConceptSearchResult,
    ConceptSummaryResult,
    EvidenceItem,
    IngestionResult,
    LintResult,
    MutationResult,
    PendingReviewSummary,
    RefreshResult,
    Relationship,
    ReviewResult,
    SynthesisResult,
    WorkspaceStatus,
    bundle_copy,
    exchange,
    managed,
)
from bundlewalker.application import explorer as ex
from bundlewalker.application.about import About
from bundlewalker.conventions import ConventionsStyle
from bundlewalker.domain import (
    MAX_CONCEPT_ID_CHARACTERS,
    MAX_LINT_CODE_CHARACTERS,
    MAX_LINT_MESSAGE_CHARACTERS,
    MAX_LINT_REMEDIATION_CHARACTERS,
    MAX_TITLE_CHARACTERS,
    FindingOrigin,
    ReviewKind,
    ReviewStatus,
    Severity,
    is_concept_id,
)
from bundlewalker.paths import relative_parts

MAX_WEB_SOURCE_BYTES: Final = 4_000_000
MAX_WEB_REQUEST_BYTES: Final = 4_100_000
MAX_WEB_MODEL_NAME_CHARACTERS: Final = 255
_REVIEW_ID_PATTERN = r"^[0-9a-f]{32}$"
_WINDOWS_DRIVE_PATH = re.compile(r"^[A-Za-z]:")

ModelName = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAX_WEB_MODEL_NAME_CHARACTERS),
]
ConceptId = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAX_CONCEPT_ID_CHARACTERS),
]


class _WebModel(BaseModel):
    """The base of all contracts.

    ``scripts/generate_web_contracts.py`` writes the types and checks of the frontend from their
    JSON Schema, so what holds for a contract should show in it.
    """

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        json_schema_serialization_defaults_required=True,
    )


class WebAboutResponse(About):
    """The running program."""


class WebEditRequest(_WebModel):
    id: ConceptId
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    action: Literal["verify", "lifecycle", "edit", "version"]
    actor: str = Field(default="", max_length=128)
    title: str = Field(default="", max_length=300)
    body: str = Field(default="", max_length=128000)
    status: str = Field(default="", max_length=16)
    deadline: str | None = Field(default=None, max_length=64)
    successor: str = Field(default="", max_length=MAX_CONCEPT_ID_CHARACTERS)
    source_name: str = Field(default="", max_length=MAX_SOURCE_NAME_CHARACTERS)
    content: str = Field(default="", max_length=MAX_INLINE_SOURCE_CHARACTERS)


class WebComparisonResponse(_WebModel):
    diff: str


class WebFolderRequest(_WebModel):
    path: str = Field(min_length=1, max_length=4096, pattern=r"^/")


class WebCopyRequest(WebFolderRequest):
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    parent: str = Field(min_length=1, max_length=4096, pattern=r"^/")
    name: str = Field(min_length=1, max_length=128)


class WebCopyResponse(bundle_copy.Manifest):
    pass


class WebBundleResponse(ex.BundleView):
    """Read-only OKF snapshot."""


class WebPassageRequest(_WebModel):
    id: ConceptId
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    start: int = Field(ge=1)
    end: int | None = Field(ge=1)


class WebPassageResponse(ex.Passage):
    """Integrity-checked original lines."""


class WebExportRequest(_WebModel):
    pass


class WebExportResponse(_WebModel):
    archive: str


class WebCrossSearchRequest(_WebModel):
    ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] = Field(min_length=1, max_length=16)
    query: str = Field(min_length=1, max_length=256)


class WebCrossSearchResponse(exchange.Results):
    pass


class WebCaptureRequest(_WebModel):
    kind: Literal["url", "pdf", "html"]
    data: str = Field(min_length=1, max_length=4_000_000)


class WebCaptureResponse(_WebModel):
    content: str


class WebPendingReviewSummary(_WebModel):
    review_id: str = Field(pattern=_REVIEW_ID_PATTERN)
    kind: ReviewKind
    status: ReviewStatus
    summary: str


class WebBookmarkRequest(_WebModel):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")


class WebPickDirectoryRequest(_WebModel):
    """The desktop chooser receives no client-supplied parameters."""


class WebPickDirectoryResponse(_WebModel):
    path: str | None = Field(max_length=4096, pattern=r"^/")


class WebAddBookmarkRequest(_WebModel):
    path: str = Field(min_length=1, max_length=4096, pattern=r"^/")
    name: str | None = Field(default=None, min_length=1, max_length=128)
    favorite: bool = False


class WebCreateWorkspaceRequest(_WebModel):
    parent: str = Field(min_length=1, max_length=4096, pattern=r"^/")
    name: str = Field(min_length=1, max_length=128)
    conventions_style: ConventionsStyle = Field(default=ConventionsStyle.DEFAULT, strict=False)
    favorite: bool = False


class WebCreateWorkspaceResponse(_WebModel):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")


class WebEditBookmarkRequest(WebBookmarkRequest):
    name: str = Field(min_length=1, max_length=128)
    favorite: bool


class WebBookmark(_WebModel):
    id: str
    name: str
    path: str
    favorite: bool
    saved: bool
    last_opened: AwareDatetime | None
    available: bool


class WebBookmarksResponse(_WebModel):
    items: tuple[WebBookmark, ...]
    csrf_token: str


class WebOpenBookmarkResponse(_WebModel):
    key: str = Field(pattern=r"^[0-9a-f]{32}$")


class WebWorkspaceStartResponse(_WebModel):
    """First visit only. Counts and invalid-file notices follow in full status."""

    display_name: str
    config_version: int
    inventory: Literal["deferred"] = "deferred"
    pending_review: WebPendingReviewSummary | None
    csrf_token: str = Field(min_length=1)


class WebWorkspaceResponse(_WebModel):
    display_name: str
    config_version: int
    concept_counts: dict[str, int]
    pending_review: WebPendingReviewSummary | None
    invalid_documents: int = Field(ge=0)
    csrf_token: str = Field(min_length=1)


class WebConceptSummary(_WebModel):
    concept_id: ConceptId
    type: str
    title: str
    description: str
    tags: tuple[str, ...]


class WebConceptPageResponse(_WebModel):
    items: tuple[WebConceptSummary, ...]
    next_cursor: str | None


class WebLibraryRequest(managed.Selection):
    """The fields of a managed Library query, before URL encoding."""


class WebNeighborhoodRequest(_WebModel):
    id: ConceptId
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    view: managed.View


class WebNeighborhoodResponse(_WebModel):
    pages: tuple[ex.BundlePage, ...]
    issues: tuple[ex.BundleIssue, ...]
    truncated: bool


class WebConceptResponse(WebConceptSummary):
    markdown: str
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class WebSearchResponse(_WebModel):
    items: tuple[WebConceptSummary, ...]


class WebRelationshipResponse(_WebModel):
    digest: str
    items: tuple[Relationship, ...]


class WebEvidenceRequest(_WebModel):
    concept_ids: list[ConceptId] = Field(min_length=1, max_length=100)


class WebEvidenceResponse(_WebModel):
    items: tuple[EvidenceItem, ...]


class WebAskRequest(_WebModel):
    current_only: bool = False
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARACTERS)
    model: ModelName | None = None


class WebCitation(_WebModel):
    number: int = Field(ge=1)
    concept_id: ConceptId


class WebAnswerResponse(_WebModel):
    title: str = Field(min_length=1, max_length=MAX_TITLE_CHARACTERS)
    markdown: str
    citations: tuple[WebCitation, ...]


class WebLintRequest(_WebModel):
    semantic: bool = False
    model: ModelName | None = None


class WebLintFinding(_WebModel):
    origin: FindingOrigin
    severity: Severity
    code: str = Field(min_length=1, max_length=MAX_LINT_CODE_CHARACTERS)
    message: str = Field(min_length=1, max_length=MAX_LINT_MESSAGE_CHARACTERS)
    path: str | None = None
    evidence_paths: tuple[str, ...]
    remediation: str | None = Field(
        default=None,
        max_length=MAX_LINT_REMEDIATION_CHARACTERS,
    )

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str | None) -> str | None:
        if value is not None:
            _require_relative_path(value)
        return value

    @field_validator("evidence_paths")
    @classmethod
    def validate_evidence_paths(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            _require_relative_path(value)
        return values


class WebLintResponse(_WebModel):
    findings: tuple[WebLintFinding, ...]
    deterministic_has_errors: bool


class WebHealthResponse(WebLintResponse):
    total: int
    checked: int
    counts: dict[str, int]
    severities: dict[str, int]
    titles: dict[str, str]
    next_cursor: str | None


class WebIngestionRequest(_WebModel):
    source_name: str = Field(min_length=1, max_length=MAX_SOURCE_NAME_CHARACTERS)
    content: str = Field(max_length=MAX_INLINE_SOURCE_CHARACTERS)
    model: ModelName | None = None

    @field_validator("source_name")
    @classmethod
    def validate_source_name(cls, value: str) -> str:
        if (
            value in {".", ".."}
            or "/" in value
            or "\\" in value
            or ":" in value
            or any(unicodedata.category(character) == "Cc" for character in value)
        ):
            raise ValueError("source_name must be one safe filename")
        suffix = next(
            (candidate for candidate in (".md", ".txt") if value.endswith(candidate)),
            None,
        )
        if suffix is None:
            raise ValueError("source_name must end in .md or .txt")
        if not value[: -len(suffix)].strip():
            raise ValueError("source_name must contain a usable filename stem")
        return value

    @field_validator("content")
    @classmethod
    def validate_content_bytes(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be blank")
        if len(value.encode("utf-8")) > MAX_WEB_SOURCE_BYTES:
            raise ValueError("source content exceeds the UTF-8 byte limit")
        return value


class WebReviewResponse(_WebModel):
    """A review as the browser shows it.

    ``summary`` and ``diff`` are text that the model and the user's own documents supply. They
    are passed through unchanged: a knowledge base about software names files, endpoints and
    URIs all the time. The browser renders the summary and the diff as plain text. It also
    shows what the diff makes of a page with the Markdown formatted, but then without raw HTML
    and with nothing in it that can be followed or loaded. The server contributes only the
    diff's file headers, which are built from wiki-relative paths, and ``changed_paths``, which
    is validated below.
    """

    review_id: str = Field(pattern=_REVIEW_ID_PATTERN)
    kind: ReviewKind
    status: ReviewStatus
    summary: str
    diff: str
    changed_paths: tuple[str, ...]
    created_at: AwareDatetime

    @field_validator("changed_paths")
    @classmethod
    def validate_changed_paths(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        for value in values:
            _require_safe_relative_path(value)
        return values


class WebDuplicateIngestionResponse(_WebModel):
    status: Literal["duplicate"]
    review: None


class WebPendingIngestionResponse(_WebModel):
    status: Literal["pending"]
    review: WebReviewResponse


type WebIngestionResponse = WebDuplicateIngestionResponse | WebPendingIngestionResponse


class WebSynthesisRequest(WebAskRequest):
    pass


class WebSynthesisResponse(_WebModel):
    answer: WebAnswerResponse
    review: WebReviewResponse


class WebRefreshRequest(_WebModel):
    current_only: bool = False
    instruction: str = Field(min_length=1, max_length=MAX_QUESTION_CHARACTERS)
    concept_id: ConceptId
    model: ModelName | None = None


class WebCurrentRefreshResponse(_WebModel):
    status: Literal["current"]
    concept_id: ConceptId
    answer: WebAnswerResponse
    review: None


class WebPendingRefreshResponse(_WebModel):
    status: Literal["pending"]
    concept_id: ConceptId
    answer: WebAnswerResponse
    review: WebReviewResponse


type WebRefreshResponse = WebCurrentRefreshResponse | WebPendingRefreshResponse


class WebMutationResponse(_WebModel):
    review_id: str = Field(pattern=_REVIEW_ID_PATTERN)
    status: Literal["applied", "discarded"]


class WebErrorDetail(_WebModel):
    code: str
    message: str
    retryable: bool
    review_id: str | None = Field(default=None, pattern=_REVIEW_ID_PATTERN)
    diagnostic_id: str | None = Field(default=None, pattern=_REVIEW_ID_PATTERN)


class WebErrorResponse(_WebModel):
    error: WebErrorDetail


def to_web_pending(pending: PendingReviewSummary | None) -> WebPendingReviewSummary | None:
    if pending is None:
        return None
    return WebPendingReviewSummary(
        review_id=pending.review_id,
        kind=pending.kind,
        status=pending.status,
        summary=pending.summary,
    )


def to_web_workspace(
    status: WorkspaceStatus,
    csrf_token: str,
    *,
    display_name: str | None = None,
) -> WebWorkspaceResponse:
    """Map workspace status without exposing server or session identity."""
    pending = status.pending_review
    return WebWorkspaceResponse(
        display_name=display_name or status.display_name,
        config_version=status.config_version,
        concept_counts=dict(status.concept_counts),
        pending_review=to_web_pending(pending),
        invalid_documents=status.invalid_documents,
        csrf_token=csrf_token,
    )


def to_web_concept_page(page: ConceptPage) -> WebConceptPageResponse:
    return WebConceptPageResponse(
        items=tuple(_to_web_concept_summary(item) for item in page.items),
        next_cursor=page.next_cursor,
    )


def to_web_concept(concept: ConceptContent) -> WebConceptResponse:
    summary = _to_web_concept_summary(concept)
    return WebConceptResponse(
        **summary.model_dump(),
        markdown=concept.markdown,
        digest=concept.digest,
    )


def to_web_search(result: ConceptSearchResult) -> WebSearchResponse:
    return WebSearchResponse(items=tuple(_to_web_concept_summary(item) for item in result.items))


def to_web_answer(result: AnswerResult) -> WebAnswerResponse:
    return WebAnswerResponse(
        title=result.answer.title,
        markdown=result.markdown,
        citations=tuple(
            WebCitation(number=citation.number, concept_id=citation.concept_id)
            for citation in result.answer.citations
        ),
    )


def to_web_lint(result: LintResult) -> WebLintResponse:
    return WebLintResponse(
        findings=tuple(
            WebLintFinding(
                origin=finding.origin,
                severity=finding.severity,
                code=finding.code,
                message=finding.message,
                path=finding.path,
                evidence_paths=tuple(finding.evidence_paths),
                remediation=finding.remediation,
            )
            for finding in result.findings
        ),
        deterministic_has_errors=result.deterministic_has_errors,
    )


def to_web_review(review: ReviewResult) -> WebReviewResponse:
    """Map only review fields required to inspect and resolve the proposal."""
    return WebReviewResponse(
        review_id=review.review_id,
        kind=review.kind,
        status=review.status,
        summary=review.summary,
        diff=review.diff,
        changed_paths=review.changed_paths,
        created_at=review.created_at,
    )


def to_web_ingestion(result: IngestionResult) -> WebIngestionResponse:
    if result.review is None:
        return WebDuplicateIngestionResponse(status="duplicate", review=None)
    return WebPendingIngestionResponse(status="pending", review=to_web_review(result.review))


def to_web_synthesis(result: SynthesisResult) -> WebSynthesisResponse:
    return WebSynthesisResponse(
        answer=to_web_answer(result.answer),
        review=to_web_review(result.review),
    )


def to_web_refresh(result: RefreshResult) -> WebRefreshResponse:
    answer = to_web_answer(result.answer)
    if result.review is None:
        return WebCurrentRefreshResponse(
            status="current",
            concept_id=result.concept_id,
            answer=answer,
            review=None,
        )
    return WebPendingRefreshResponse(
        status="pending",
        concept_id=result.concept_id,
        answer=answer,
        review=to_web_review(result.review),
    )


def to_web_mutation(result: MutationResult) -> WebMutationResponse:
    return WebMutationResponse(review_id=result.review_id, status=result.status)


def _to_web_concept_summary(result: ConceptSummaryResult) -> WebConceptSummary:
    return WebConceptSummary(
        concept_id=result.concept_id,
        type=result.type,
        title=result.title,
        description=result.description,
        tags=result.tags,
    )


def _require_relative_path(value: str) -> None:
    """Require a path that stays inside the wiki, whatever its file names look like.

    Lint describes files that already exist, and a file system allows names with backslashes,
    control characters or a drive-like prefix. Such a file must stay reportable, so only what
    would leave the wiki is rejected: an absolute path or an empty, ``.`` or ``..`` segment.
    """
    if relative_parts(value) is None:
        raise ValueError("web paths must be relative paths inside the wiki")


def _require_safe_relative_path(value: str) -> None:
    """Require a path of the kind BundleWalker itself writes: a concept ID, and no drive."""
    if not is_concept_id(value) or _WINDOWS_DRIVE_PATH.match(value) is not None:
        raise ValueError("web paths must be safe relative paths")
