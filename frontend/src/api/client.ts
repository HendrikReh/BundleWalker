// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { anyOf, isNull, type Check } from "./check";
import {
  isWebAboutResponse,
  isWebHealthResponse,
  isWebNeighborhoodResponse,
  type WebNeighborhoodRequest,
  type WebLibraryRequest,
  isWebCrossSearchResponse,
  type WebCrossSearchRequest,
  isWebCaptureResponse,
  type WebCaptureRequest,
  isWebCopyResponse,
  type WebCopyRequest,
  isWebBookmarksResponse,
  isWebCreateWorkspaceResponse,
  type WebCreateWorkspaceRequest,
  isWebOpenBookmarkResponse,
  isWebPickDirectoryResponse,
  type WebPickDirectoryRequest,
  type WebAddBookmarkRequest,
  type WebBookmarkRequest,
  type WebEditBookmarkRequest,
  isWebAnswerResponse,
  isWebEvidenceResponse,
  isWebRelationshipResponse,
  isWebConceptPageResponse,
  isWebConceptResponse,
  isWebErrorResponse,
  isWebIngestionResponse,
  isWebLintResponse,
  isWebMutationResponse,
  isWebRefreshResponse,
  isWebReviewResponse,
  isWebSearchResponse,
  isWebSynthesisResponse,
  type WebEditRequest,
  isWebComparisonResponse,
  isWebBundleResponse,
  isWebPassageResponse,
  isWebWorkspaceResponse,
  isWebWorkspaceStartResponse,
  type WebWorkspaceStartResponse,
  type WebPassageRequest,
  type WebFolderRequest,
  type WebAnswerResponse,
  type WebConceptPageResponse,
  type WebConceptResponse,
  type WebErrorDetail,
  type WebIngestionRequest,
  type WebIngestionResponse,
  type WebLintRequest,
  type WebLintResponse,
  type WebMutationResponse,
  type WebRefreshRequest,
  type WebRefreshResponse,
  type WebReviewResponse,
  type WebSearchResponse,
  type WebSynthesisRequest,
  type WebSynthesisResponse,
  type WebWorkspaceResponse,
} from "./contracts";
import { encodeConceptRoute } from "../routing/conceptRoute";

// The page and all of its workspace requests stay on the same immutable mount.
export const cockpitPrefix =
  /^\/w\/[0-9a-f]{32}(?=\/)/.exec(window.location.pathname)?.[0] ?? "";

const MAX_ERROR_BYTES = 65_536;
const MAX_ERROR_MESSAGE_CHARACTERS = 2_000;

export class ApiError extends Error {
  readonly code: string;
  readonly retryable: boolean;
  readonly reviewId: string | null;
  readonly diagnosticId: string | null;

  constructor(detail: WebErrorDetail) {
    super(detail.message);
    this.name = "ApiError";
    this.code = detail.code;
    this.retryable = detail.retryable;
    this.reviewId = detail.review_id;
    this.diagnosticId = detail.diagnostic_id;
  }
}

export class ApiClient {
  #csrfToken: string | null = null;
  #managerToken: string | null = null;

  about() {
    return this.#get("/api/v1/about", isWebAboutResponse);
  }

  prepareEdit(request: WebEditRequest) {
    return this.#post("/api/v1/explorer/edits", request, isWebReviewResponse);
  }

  compareSource(request: WebEditRequest) {
    return this.#post(
      "/api/v1/explorer/compare",
      request,
      isWebComparisonResponse,
    );
  }

  async exportBundle() {
    const response = await this.#send(
      "/api/v1/export",
      true,
      {},
      "application/zip",
    );
    if (response.headers.get("content-type") !== "application/zip")
      throw new Error("Invalid ZIP response");
    return response.blob();
  }

  library(selection: WebLibraryRequest, cursor: string | null) {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(selection))
      if (value) params.set(key, String(value));
    if (cursor) params.set("cursor", cursor);
    return this.#get(
      "/api/v1/library" + (params.size ? "?" + params.toString() : ""),
      isWebConceptPageResponse,
    );
  }

  health(cursor: string | null) {
    return this.#get(
      "/api/v1/health" +
        (cursor ? "?cursor=" + encodeURIComponent(cursor) : ""),
      isWebHealthResponse,
    );
  }

  neighborhood(request: WebNeighborhoodRequest) {
    return this.#post(
      "/api/v1/neighborhood",
      request,
      isWebNeighborhoodResponse,
    );
  }

  searchWorkspaces(request: WebCrossSearchRequest) {
    return this.#post(
      "/api/v1/bookmarks/search",
      request,
      isWebCrossSearchResponse,
    );
  }

  capture(request: WebCaptureRequest) {
    return this.#post("/api/v1/capture", request, isWebCaptureResponse);
  }

  previewCopy(path: string) {
    return this.#post(
      "/api/v1/bookmarks/copy-preview",
      { path },
      isWebCopyResponse,
    );
  }

  copyBundle(request: WebCopyRequest) {
    return this.#post(
      "/api/v1/bookmarks/copy",
      request,
      isWebCreateWorkspaceResponse,
    );
  }

  explore(path: string) {
    return this.#post(
      "/api/v1/bookmarks/explore",
      { path } satisfies WebFolderRequest,
      isWebBundleResponse,
    );
  }

  passage(data: WebPassageRequest) {
    return this.#post("/api/v1/explorer/passage", data, isWebPassageResponse);
  }

  async bookmarks() {
    const list = await this.#get("/api/v1/bookmarks", isWebBookmarksResponse);
    this.#managerToken = list.csrf_token;
    return list;
  }

  pickDirectory() {
    return this.#post(
      "/api/v1/bookmarks/pick-directory",
      {} satisfies WebPickDirectoryRequest,
      isWebPickDirectoryResponse,
    );
  }

  addBookmark(item: WebAddBookmarkRequest) {
    return this.#post("/api/v1/bookmarks", item, isWebBookmarksResponse);
  }

  createWorkspace(item: WebCreateWorkspaceRequest) {
    return this.#post(
      "/api/v1/bookmarks/create",
      item,
      isWebCreateWorkspaceResponse,
    );
  }

  editBookmark(item: WebEditBookmarkRequest) {
    return this.#post("/api/v1/bookmarks/edit", item, isWebBookmarksResponse);
  }

  removeBookmark(item: WebBookmarkRequest) {
    return this.#post("/api/v1/bookmarks/remove", item, isWebBookmarksResponse);
  }

  async openBookmark(item: WebBookmarkRequest) {
    const { key } = await this.#post(
      "/api/v1/bookmarks/open",
      item,
      isWebOpenBookmarkResponse,
    );
    if (!/^[0-9a-f]{32}$/.test(key)) throw new Error("Invalid cockpit key");
    return `/w/${key}/`;
  }

  async workspace(
    minimal = false,
  ): Promise<WebWorkspaceResponse | WebWorkspaceStartResponse> {
    const path = "/api/v1/workspace";
    const workspace = minimal
      ? await this.#request(
          path,
          anyOf(isWebWorkspaceStartResponse, isWebWorkspaceResponse),
          false,
          undefined,
          true,
        )
      : await this.#get(path, isWebWorkspaceResponse);
    this.#csrfToken = workspace.csrf_token;
    return workspace;
  }

  async concepts(options: {
    readonly cursor?: string | null;
    readonly limit?: number;
  }): Promise<WebConceptPageResponse> {
    const query = new URLSearchParams();
    if (options.cursor) query.set("cursor", options.cursor);
    if (options.limit !== undefined) query.set("limit", String(options.limit));
    const suffix = query.size > 0 ? `?${query.toString()}` : "";
    return this.#get(`/api/v1/concepts${suffix}`, isWebConceptPageResponse);
  }

  async searchConcepts(options: {
    readonly query: string;
    readonly currentOnly?: boolean;
    readonly conceptType?: string;
    readonly limit?: number;
  }): Promise<WebSearchResponse> {
    const query = new URLSearchParams({ query: options.query });
    if (options.currentOnly) query.set("current_only", "true");
    if (options.conceptType) query.set("type", options.conceptType);
    if (options.limit !== undefined) query.set("limit", String(options.limit));
    return this.#get(
      `/api/v1/concepts/search?${query.toString()}`,
      isWebSearchResponse,
    );
  }

  async concept(conceptId: string): Promise<WebConceptResponse> {
    const encodedId = encodeConceptRoute(conceptId);
    return this.#get(`/api/v1/concepts/${encodedId}`, isWebConceptResponse);
  }

  async relationships(id: string) {
    return this.#get(
      "/api/v1/relationships/" + encodeConceptRoute(id),
      isWebRelationshipResponse,
    );
  }
  async evidence(ids: readonly string[]) {
    return this.#post(
      "/api/v1/evidence",
      { concept_ids: ids },
      isWebEvidenceResponse,
    );
  }
  async ask(options: {
    readonly question: string;
    readonly current_only?: boolean;
    readonly model?: string | null;
  }): Promise<WebAnswerResponse> {
    return this.#post("/api/v1/ask", options, isWebAnswerResponse);
  }

  async lint(options: WebLintRequest): Promise<WebLintResponse> {
    return this.#post("/api/v1/lint", options, isWebLintResponse);
  }

  async prepareIngestion(
    options: WebIngestionRequest,
  ): Promise<WebIngestionResponse> {
    return this.#post("/api/v1/ingestions", options, isWebIngestionResponse);
  }

  async prepareSynthesis(
    options: WebSynthesisRequest,
  ): Promise<WebSynthesisResponse> {
    return this.#post("/api/v1/syntheses", options, isWebSynthesisResponse);
  }

  async prepareRefresh(
    options: WebRefreshRequest,
  ): Promise<WebRefreshResponse> {
    return this.#post("/api/v1/refreshes", options, isWebRefreshResponse);
  }

  async review(): Promise<WebReviewResponse | null> {
    return this.#get("/api/v1/review", anyOf(isWebReviewResponse, isNull));
  }

  async applyReview(reviewId: string): Promise<WebMutationResponse> {
    return this.#resolveReview(reviewId, "apply", "applied");
  }

  async discardReview(reviewId: string): Promise<WebMutationResponse> {
    return this.#resolveReview(reviewId, "discard", "discarded");
  }

  async #resolveReview(
    reviewId: string,
    action: "apply" | "discard",
    expected: WebMutationResponse["status"],
  ): Promise<WebMutationResponse> {
    const path = `/api/v1/reviews/${encodeURIComponent(reviewId)}/${action}`;
    const result = await this.#post(path, {}, isWebMutationResponse);
    if (result.status !== expected) throw new Error("Invalid API response");
    return result;
  }

  async #get<T>(path: string, check: Check<T>): Promise<T> {
    return this.#request(path, check, false);
  }

  async #post<T>(path: string, body: unknown, check: Check<T>): Promise<T> {
    return this.#request(path, check, true, body);
  }

  async #request<T>(
    path: string,
    check: Check<T>,
    stateChanging: boolean,
    body?: unknown,
    minimal = false,
  ): Promise<T> {
    const response = await this.#send(
      path,
      stateChanging,
      body,
      "application/json",
      minimal,
    );
    const value: unknown = await response.json();
    if (!check(value)) throw new Error("Invalid API response");
    return value;
  }

  async #send(
    path: string,
    stateChanging: boolean,
    body: unknown,
    accept: string,
    minimal = false,
  ) {
    if (!path.startsWith("/") || path.startsWith("//")) {
      throw new Error("API paths must be same-origin relative paths");
    }
    const headers = new Headers({ Accept: accept });
    if (minimal) headers.set("Prefer", "return=minimal");
    const init: RequestInit = { credentials: "same-origin", headers };
    const manager =
      path === "/api/v1/bookmarks" || path.startsWith("/api/v1/bookmarks/");
    if (stateChanging) {
      const token = manager ? this.#managerToken : this.#csrfToken;
      if (token === null) {
        throw new Error("Workspace bootstrap is required before mutations");
      }
      headers.set("Content-Type", "application/json");
      headers.set("X-BundleWalker-CSRF", token);
      init.method = "POST";
      init.body = JSON.stringify(body);
    }

    const response = await fetch(manager ? path : cockpitPrefix + path, init);
    if (!response.ok) {
      const detail = await readBoundedError(response);
      throw new ApiError(
        detail ?? {
          code: "request_failed",
          message: "Request failed",
          retryable: false,
          review_id: null,
          diagnostic_id: null,
        },
      );
    }
    return response;
  }
}

async function readBoundedError(
  response: Response,
): Promise<WebErrorDetail | null> {
  const reader = response.body?.getReader();
  if (reader === undefined) return null;
  const chunks: Uint8Array[] = [];
  let size = 0;
  while (true) {
    const result = await reader.read();
    if (result.done) break;
    size += result.value.byteLength;
    if (size > MAX_ERROR_BYTES) {
      await reader.cancel();
      return null;
    }
    chunks.push(result.value);
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  try {
    const value: unknown = JSON.parse(new TextDecoder().decode(bytes));
    const isShown =
      isWebErrorResponse(value) &&
      value.error.message.length <= MAX_ERROR_MESSAGE_CHARACTERS;
    return isShown ? value.error : null;
  } catch {
    return null;
  }
}
