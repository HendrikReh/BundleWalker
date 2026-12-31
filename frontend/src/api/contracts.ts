// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

// Written by scripts/generate_web_contracts.py from
// src/bundlewalker/interfaces/web/contracts.py. Do not edit it here.

import {
  anyOf,
  arrayOf,
  isBoolean,
  isNull,
  isNumber,
  isString,
  objectOf,
  oneOf,
  recordOf,
  type Check,
} from "./check";

export type ConventionsStyle =
  | "default"
  | "personal-workbook"
  | "agent-context"
  | "software-agent"
  | "research-agent";

export type Metric =
  | ""
  | "outdated-evidence"
  | "overdue"
  | "past-checks"
  | "draft"
  | "unchecked"
  | "no-sources"
  | "retired";

export type View =
  "connections" | "evidence" | "edit" | "version" | "lifecycle" | "verify";

export interface WebAddBookmarkRequest {
  readonly path: string;
  readonly name?: string | null;
  readonly favorite?: boolean;
}

export interface WebAskRequest {
  readonly current_only?: boolean;
  readonly question: string;
  readonly model?: string | null;
}

export interface WebBookmarkRequest {
  readonly id: string;
}

export interface WebCaptureRequest {
  readonly kind: "url" | "pdf" | "html";
  readonly data: string;
}

export interface WebCopyRequest {
  readonly path: string;
  readonly digest: string;
  readonly parent: string;
  readonly name: string;
}

export interface WebCreateWorkspaceRequest {
  readonly parent: string;
  readonly name: string;
  readonly conventions_style?: ConventionsStyle;
  readonly favorite?: boolean;
}

export interface WebCrossSearchRequest {
  readonly ids: readonly string[];
  readonly query: string;
}

export interface WebEditBookmarkRequest {
  readonly id: string;
  readonly name: string;
  readonly favorite: boolean;
}

export interface WebEditRequest {
  readonly id: string;
  readonly digest: string;
  readonly action: "verify" | "lifecycle" | "edit" | "version";
  readonly actor?: string;
  readonly title?: string;
  readonly body?: string;
  readonly status?: string;
  readonly deadline?: string | null;
  readonly successor?: string;
  readonly source_name?: string;
  readonly content?: string;
}

export interface WebEvidenceRequest {
  readonly concept_ids: readonly string[];
}

export type WebExportRequest = Readonly<Record<string, never>>;

export interface WebFolderRequest {
  readonly path: string;
}

export interface WebIngestionRequest {
  readonly source_name: string;
  readonly content: string;
  readonly model?: string | null;
}

export interface WebLibraryRequest {
  readonly query?: string;
  readonly type?: string;
  readonly current_only?: boolean;
  readonly sort?: "rank" | "title" | "id";
  readonly status?: "" | "stable" | "draft" | "deprecated" | "unknown";
  readonly trust?: "" | "human-reviewed" | "machine-confirmed" | "unverified";
  readonly freshness?: "" | "fresh" | "stale" | "unknown" | "malformed";
  readonly show?: Metric;
}

export interface WebLintRequest {
  readonly semantic?: boolean;
  readonly model?: string | null;
}

export interface WebNeighborhoodRequest {
  readonly id: string;
  readonly digest: string;
  readonly view: View;
}

export interface WebPassageRequest {
  readonly id: string;
  readonly digest: string;
  readonly start: number;
  readonly end: number | null;
}

export type WebPickDirectoryRequest = Readonly<Record<string, never>>;

export interface WebRefreshRequest {
  readonly current_only?: boolean;
  readonly instruction: string;
  readonly concept_id: string;
  readonly model?: string | null;
}

export interface WebSynthesisRequest {
  readonly current_only?: boolean;
  readonly question: string;
  readonly model?: string | null;
}

export interface BundleIssue {
  readonly path: string;
  readonly code: string;
  readonly severity: string;
  readonly message: string;
}

export const isBundleIssue: Check<BundleIssue> = objectOf({
  path: isString,
  code: isString,
  severity: isString,
  message: isString,
});

export interface BundleLink {
  readonly field: string;
  readonly target: string;
  readonly href: string;
  readonly label?: string | null;
  readonly start?: number | null;
  readonly end?: number | null;
}

export const isBundleLink: Check<BundleLink> = objectOf({
  field: isString,
  target: isString,
  href: isString,
  label: anyOf(isString, isNull),
  start: anyOf(isNumber, isNull),
  end: anyOf(isNumber, isNull),
});

export interface BundlePage {
  readonly current_id?: string | null;
  readonly id: string;
  readonly type: string;
  readonly title: string;
  readonly body: string;
  readonly metadata: string;
  readonly digest: string;
  readonly links: readonly BundleLink[];
  readonly status: string;
  readonly trust: string;
  readonly bound: boolean;
  readonly freshness: string;
  readonly deadline: string;
  readonly verifications: readonly string[];
  readonly current: number;
  readonly historical: number;
  readonly sources: readonly string[];
}

export const isBundlePage: Check<BundlePage> = objectOf({
  current_id: anyOf(isString, isNull),
  id: isString,
  type: isString,
  title: isString,
  body: isString,
  metadata: isString,
  digest: isString,
  links: arrayOf(isBundleLink),
  status: isString,
  trust: isString,
  bound: isBoolean,
  freshness: isString,
  deadline: isString,
  verifications: arrayOf(isString),
  current: isNumber,
  historical: isNumber,
  sources: arrayOf(isString),
});

export interface EvidenceItem {
  readonly support?: string;
  readonly current_reason?: string | null;
  readonly trusted_reason?: string | null;
  readonly failure_path?: readonly string[];
  readonly warnings?: readonly string[];
  readonly expires?: string | null;
  readonly concept_id: string;
  readonly digest: string;
  readonly trust: string;
  readonly current: number;
  readonly historical: number;
  readonly status: string;
  readonly raw_status: string | null;
  readonly freshness: string;
  readonly computation: string;
  readonly successor: string | null;
  readonly as_of: string;
}

export const isEvidenceItem: Check<EvidenceItem> = objectOf({
  support: isString,
  current_reason: anyOf(isString, isNull),
  trusted_reason: anyOf(isString, isNull),
  failure_path: arrayOf(isString),
  warnings: arrayOf(isString),
  expires: anyOf(isString, isNull),
  concept_id: isString,
  digest: isString,
  trust: isString,
  current: isNumber,
  historical: isNumber,
  status: isString,
  raw_status: anyOf(isString, isNull),
  freshness: isString,
  computation: isString,
  successor: anyOf(isString, isNull),
  as_of: isString,
});

export type FindingOrigin = "deterministic" | "semantic";

export const isFindingOrigin: Check<FindingOrigin> = oneOf(
  "deterministic",
  "semantic",
);

export interface Hit {
  readonly bookmark: string;
  readonly id: string;
  readonly title: string;
  readonly type: string;
  readonly excerpt: string;
}

export const isHit: Check<Hit> = objectOf({
  bookmark: isString,
  id: isString,
  title: isString,
  type: isString,
  excerpt: isString,
});

export interface Relationship {
  readonly target: string;
  readonly title: string;
  readonly field: string;
  readonly href: string | null;
  readonly fragment: string;
  readonly label: string | null;
  readonly start: number | null;
  readonly end: number | null;
}

export const isRelationship: Check<Relationship> = objectOf({
  target: isString,
  title: isString,
  field: isString,
  href: anyOf(isString, isNull),
  fragment: isString,
  label: anyOf(isString, isNull),
  start: anyOf(isNumber, isNull),
  end: anyOf(isNumber, isNull),
});

export type ReviewKind =
  | "ingestion"
  | "synthesis"
  | "refresh"
  | "edit"
  | "verify"
  | "lifecycle"
  | "source_replacement";

export const isReviewKind: Check<ReviewKind> = oneOf(
  "ingestion",
  "synthesis",
  "refresh",
  "edit",
  "verify",
  "lifecycle",
  "source_replacement",
);

export type ReviewStatus = "pending" | "stale";

export const isReviewStatus: Check<ReviewStatus> = oneOf("pending", "stale");

export type Severity = "error" | "warning" | "info";

export const isSeverity: Check<Severity> = oneOf("error", "warning", "info");

export interface WebAboutResponse {
  readonly version: string | null;
  readonly commit: string | null;
  readonly modified: boolean;
  readonly python_version: string;
  readonly platform: string;
  readonly okf_version: string;
  readonly workspace_format: number;
}

export const isWebAboutResponse: Check<WebAboutResponse> = objectOf({
  version: anyOf(isString, isNull),
  commit: anyOf(isString, isNull),
  modified: isBoolean,
  python_version: isString,
  platform: isString,
  okf_version: isString,
  workspace_format: isNumber,
});

export interface WebCitation {
  readonly number: number;
  readonly concept_id: string;
}

export const isWebCitation: Check<WebCitation> = objectOf({
  number: isNumber,
  concept_id: isString,
});

export interface WebAnswerResponse {
  readonly title: string;
  readonly markdown: string;
  readonly citations: readonly WebCitation[];
}

export const isWebAnswerResponse: Check<WebAnswerResponse> = objectOf({
  title: isString,
  markdown: isString,
  citations: arrayOf(isWebCitation),
});

export interface WebBookmark {
  readonly id: string;
  readonly name: string;
  readonly path: string;
  readonly favorite: boolean;
  readonly saved: boolean;
  readonly last_opened: string | null;
  readonly available: boolean;
}

export const isWebBookmark: Check<WebBookmark> = objectOf({
  id: isString,
  name: isString,
  path: isString,
  favorite: isBoolean,
  saved: isBoolean,
  last_opened: anyOf(isString, isNull),
  available: isBoolean,
});

export interface WebBookmarksResponse {
  readonly items: readonly WebBookmark[];
  readonly csrf_token: string;
}

export const isWebBookmarksResponse: Check<WebBookmarksResponse> = objectOf({
  items: arrayOf(isWebBookmark),
  csrf_token: isString,
});

export interface WebBundleResponse {
  readonly title: string;
  readonly version: string | null;
  readonly description: string | null;
  readonly license: string | null;
  readonly pages: readonly BundlePage[];
  readonly issues: readonly BundleIssue[];
}

export const isWebBundleResponse: Check<WebBundleResponse> = objectOf({
  title: isString,
  version: anyOf(isString, isNull),
  description: anyOf(isString, isNull),
  license: anyOf(isString, isNull),
  pages: arrayOf(isBundlePage),
  issues: arrayOf(isBundleIssue),
});

export interface WebCaptureResponse {
  readonly content: string;
}

export const isWebCaptureResponse: Check<WebCaptureResponse> = objectOf({
  content: isString,
});

export interface WebComparisonResponse {
  readonly diff: string;
}

export const isWebComparisonResponse: Check<WebComparisonResponse> = objectOf({
  diff: isString,
});

export interface WebConceptSummary {
  readonly concept_id: string;
  readonly type: string;
  readonly title: string;
  readonly description: string;
  readonly tags: readonly string[];
}

export const isWebConceptSummary: Check<WebConceptSummary> = objectOf({
  concept_id: isString,
  type: isString,
  title: isString,
  description: isString,
  tags: arrayOf(isString),
});

export interface WebConceptPageResponse {
  readonly items: readonly WebConceptSummary[];
  readonly next_cursor: string | null;
}

export const isWebConceptPageResponse: Check<WebConceptPageResponse> = objectOf(
  { items: arrayOf(isWebConceptSummary), next_cursor: anyOf(isString, isNull) },
);

export interface WebConceptResponse {
  readonly concept_id: string;
  readonly type: string;
  readonly title: string;
  readonly description: string;
  readonly tags: readonly string[];
  readonly markdown: string;
  readonly digest: string;
}

export const isWebConceptResponse: Check<WebConceptResponse> = objectOf({
  concept_id: isString,
  type: isString,
  title: isString,
  description: isString,
  tags: arrayOf(isString),
  markdown: isString,
  digest: isString,
});

export interface WebCopyResponse {
  readonly files: readonly string[];
  readonly digest: string;
  readonly size: number;
}

export const isWebCopyResponse: Check<WebCopyResponse> = objectOf({
  files: arrayOf(isString),
  digest: isString,
  size: isNumber,
});

export interface WebCreateWorkspaceResponse {
  readonly id: string;
}

export const isWebCreateWorkspaceResponse: Check<WebCreateWorkspaceResponse> =
  objectOf({ id: isString });

export interface WebCrossSearchResponse {
  readonly hits: readonly Hit[];
  readonly unavailable: readonly string[];
  readonly truncated: boolean;
}

export const isWebCrossSearchResponse: Check<WebCrossSearchResponse> = objectOf(
  {
    hits: arrayOf(isHit),
    unavailable: arrayOf(isString),
    truncated: isBoolean,
  },
);

export interface WebCurrentRefreshResponse {
  readonly status: "current";
  readonly concept_id: string;
  readonly answer: WebAnswerResponse;
  readonly review: null;
}

export const isWebCurrentRefreshResponse: Check<WebCurrentRefreshResponse> =
  objectOf({
    status: oneOf("current"),
    concept_id: isString,
    answer: isWebAnswerResponse,
    review: isNull,
  });

export interface WebDuplicateIngestionResponse {
  readonly status: "duplicate";
  readonly review: null;
}

export const isWebDuplicateIngestionResponse: Check<WebDuplicateIngestionResponse> =
  objectOf({ status: oneOf("duplicate"), review: isNull });

export interface WebErrorDetail {
  readonly code: string;
  readonly message: string;
  readonly retryable: boolean;
  readonly review_id: string | null;
  readonly diagnostic_id: string | null;
}

export const isWebErrorDetail: Check<WebErrorDetail> = objectOf({
  code: isString,
  message: isString,
  retryable: isBoolean,
  review_id: anyOf(isString, isNull),
  diagnostic_id: anyOf(isString, isNull),
});

export interface WebErrorResponse {
  readonly error: WebErrorDetail;
}

export const isWebErrorResponse: Check<WebErrorResponse> = objectOf({
  error: isWebErrorDetail,
});

export interface WebEvidenceResponse {
  readonly items: readonly EvidenceItem[];
}

export const isWebEvidenceResponse: Check<WebEvidenceResponse> = objectOf({
  items: arrayOf(isEvidenceItem),
});

export interface WebExportResponse {
  readonly archive: string;
}

export const isWebExportResponse: Check<WebExportResponse> = objectOf({
  archive: isString,
});

export interface WebLintFinding {
  readonly origin: FindingOrigin;
  readonly severity: Severity;
  readonly code: string;
  readonly message: string;
  readonly path: string | null;
  readonly evidence_paths: readonly string[];
  readonly remediation: string | null;
}

export const isWebLintFinding: Check<WebLintFinding> = objectOf({
  origin: isFindingOrigin,
  severity: isSeverity,
  code: isString,
  message: isString,
  path: anyOf(isString, isNull),
  evidence_paths: arrayOf(isString),
  remediation: anyOf(isString, isNull),
});

export interface WebHealthResponse {
  readonly findings: readonly WebLintFinding[];
  readonly deterministic_has_errors: boolean;
  readonly total: number;
  readonly checked: number;
  readonly counts: Readonly<Record<string, number>>;
  readonly severities: Readonly<Record<string, number>>;
  readonly titles: Readonly<Record<string, string>>;
  readonly next_cursor: string | null;
}

export const isWebHealthResponse: Check<WebHealthResponse> = objectOf({
  findings: arrayOf(isWebLintFinding),
  deterministic_has_errors: isBoolean,
  total: isNumber,
  checked: isNumber,
  counts: recordOf(isNumber),
  severities: recordOf(isNumber),
  titles: recordOf(isString),
  next_cursor: anyOf(isString, isNull),
});

export interface WebReviewResponse {
  readonly review_id: string;
  readonly kind: ReviewKind;
  readonly status: ReviewStatus;
  readonly summary: string;
  readonly diff: string;
  readonly changed_paths: readonly string[];
  readonly created_at: string;
}

export const isWebReviewResponse: Check<WebReviewResponse> = objectOf({
  review_id: isString,
  kind: isReviewKind,
  status: isReviewStatus,
  summary: isString,
  diff: isString,
  changed_paths: arrayOf(isString),
  created_at: isString,
});

export interface WebPendingIngestionResponse {
  readonly status: "pending";
  readonly review: WebReviewResponse;
}

export const isWebPendingIngestionResponse: Check<WebPendingIngestionResponse> =
  objectOf({ status: oneOf("pending"), review: isWebReviewResponse });

export type WebIngestionResponse =
  WebDuplicateIngestionResponse | WebPendingIngestionResponse;

export const isWebIngestionResponse: Check<WebIngestionResponse> = anyOf(
  isWebDuplicateIngestionResponse,
  isWebPendingIngestionResponse,
);

export interface WebLintResponse {
  readonly findings: readonly WebLintFinding[];
  readonly deterministic_has_errors: boolean;
}

export const isWebLintResponse: Check<WebLintResponse> = objectOf({
  findings: arrayOf(isWebLintFinding),
  deterministic_has_errors: isBoolean,
});

export interface WebMutationResponse {
  readonly review_id: string;
  readonly status: "applied" | "discarded";
}

export const isWebMutationResponse: Check<WebMutationResponse> = objectOf({
  review_id: isString,
  status: oneOf("applied", "discarded"),
});

export interface WebNeighborhoodResponse {
  readonly pages: readonly BundlePage[];
  readonly issues: readonly BundleIssue[];
  readonly truncated: boolean;
}

export const isWebNeighborhoodResponse: Check<WebNeighborhoodResponse> =
  objectOf({
    pages: arrayOf(isBundlePage),
    issues: arrayOf(isBundleIssue),
    truncated: isBoolean,
  });

export interface WebOpenBookmarkResponse {
  readonly key: string;
}

export const isWebOpenBookmarkResponse: Check<WebOpenBookmarkResponse> =
  objectOf({ key: isString });

export interface WebPassageResponse {
  readonly first: number;
  readonly lines: readonly string[];
  readonly total: number;
  readonly sha256: string;
}

export const isWebPassageResponse: Check<WebPassageResponse> = objectOf({
  first: isNumber,
  lines: arrayOf(isString),
  total: isNumber,
  sha256: isString,
});

export interface WebPendingRefreshResponse {
  readonly status: "pending";
  readonly concept_id: string;
  readonly answer: WebAnswerResponse;
  readonly review: WebReviewResponse;
}

export const isWebPendingRefreshResponse: Check<WebPendingRefreshResponse> =
  objectOf({
    status: oneOf("pending"),
    concept_id: isString,
    answer: isWebAnswerResponse,
    review: isWebReviewResponse,
  });

export interface WebPendingReviewSummary {
  readonly review_id: string;
  readonly kind: ReviewKind;
  readonly status: ReviewStatus;
  readonly summary: string;
}

export const isWebPendingReviewSummary: Check<WebPendingReviewSummary> =
  objectOf({
    review_id: isString,
    kind: isReviewKind,
    status: isReviewStatus,
    summary: isString,
  });

export interface WebPickDirectoryResponse {
  readonly path: string | null;
}

export const isWebPickDirectoryResponse: Check<WebPickDirectoryResponse> =
  objectOf({ path: anyOf(isString, isNull) });

export type WebRefreshResponse =
  WebCurrentRefreshResponse | WebPendingRefreshResponse;

export const isWebRefreshResponse: Check<WebRefreshResponse> = anyOf(
  isWebCurrentRefreshResponse,
  isWebPendingRefreshResponse,
);

export interface WebRelationshipResponse {
  readonly digest: string;
  readonly items: readonly Relationship[];
}

export const isWebRelationshipResponse: Check<WebRelationshipResponse> =
  objectOf({ digest: isString, items: arrayOf(isRelationship) });

export interface WebSearchResponse {
  readonly items: readonly WebConceptSummary[];
}

export const isWebSearchResponse: Check<WebSearchResponse> = objectOf({
  items: arrayOf(isWebConceptSummary),
});

export interface WebSynthesisResponse {
  readonly answer: WebAnswerResponse;
  readonly review: WebReviewResponse;
}

export const isWebSynthesisResponse: Check<WebSynthesisResponse> = objectOf({
  answer: isWebAnswerResponse,
  review: isWebReviewResponse,
});

export interface WebWorkspaceResponse {
  readonly display_name: string;
  readonly config_version: number;
  readonly concept_counts: Readonly<Record<string, number>>;
  readonly pending_review: WebPendingReviewSummary | null;
  readonly invalid_documents: number;
  readonly csrf_token: string;
}

export const isWebWorkspaceResponse: Check<WebWorkspaceResponse> = objectOf({
  display_name: isString,
  config_version: isNumber,
  concept_counts: recordOf(isNumber),
  pending_review: anyOf(isWebPendingReviewSummary, isNull),
  invalid_documents: isNumber,
  csrf_token: isString,
});

export interface WebWorkspaceStartResponse {
  readonly display_name: string;
  readonly config_version: number;
  readonly inventory: "deferred";
  readonly pending_review: WebPendingReviewSummary | null;
  readonly csrf_token: string;
}

export const isWebWorkspaceStartResponse: Check<WebWorkspaceStartResponse> =
  objectOf({
    display_name: isString,
    config_version: isNumber,
    inventory: oneOf("deferred"),
    pending_review: anyOf(isWebPendingReviewSummary, isNull),
    csrf_token: isString,
  });
