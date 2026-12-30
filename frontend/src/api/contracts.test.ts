// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { describe, expect, it } from "vitest";

import examples from "../test/fixtures/contracts.json";
import type { Check } from "./check";
import * as contracts from "./contracts";

const checks: Readonly<Record<keyof typeof examples, Check<unknown>>> = {
  about: contracts.isWebAboutResponse,
  answer: contracts.isWebAnswerResponse,
  bookmarks: contracts.isWebBookmarksResponse,
  create_workspace: contracts.isWebCreateWorkspaceResponse,
  open_bookmark: contracts.isWebOpenBookmarkResponse,
  pick_directory: contracts.isWebPickDirectoryResponse,
  pick_directory_cancel: contracts.isWebPickDirectoryResponse,
  concept: contracts.isWebConceptResponse,
  concept_page: contracts.isWebConceptPageResponse,
  error: contracts.isWebErrorResponse,
  ingestion_duplicate: contracts.isWebIngestionResponse,
  ingestion_pending: contracts.isWebIngestionResponse,
  health: contracts.isWebHealthResponse,
  neighborhood: contracts.isWebNeighborhoodResponse,
  lint: contracts.isWebLintResponse,
  mutation: contracts.isWebMutationResponse,
  refresh_current: contracts.isWebRefreshResponse,
  refresh_pending: contracts.isWebRefreshResponse,
  review: contracts.isWebReviewResponse,
  search: contracts.isWebSearchResponse,
  synthesis: contracts.isWebSynthesisResponse,
  workspace_start: contracts.isWebWorkspaceStartResponse,
  workspace: contracts.isWebWorkspaceResponse,
  workspace_pending: contracts.isWebWorkspaceResponse,
};

const cases = Object.entries(examples).map(
  ([name, example]) =>
    [name, example as unknown, checks[name as keyof typeof examples]] as const,
);

/** Yields copies of a value that each have one part replaced or, in an object, left out. */
function* damaged(value: unknown): Generator<unknown> {
  yield Array.isArray(value) ? {} : [value];
  if (Array.isArray(value)) {
    for (const [index, item] of value.entries()) {
      for (const part of damaged(item)) {
        yield value.map((other: unknown, at) => (at === index ? part : other));
      }
    }
  } else if (typeof value === "object" && value !== null) {
    for (const [name, field] of Object.entries(value)) {
      const others = Object.entries(value).filter(([other]) => other !== name);
      yield Object.fromEntries(others);
      for (const part of damaged(field)) yield { ...value, [name]: part };
    }
  }
}

function hasCounts(value: unknown): value is object {
  return (
    typeof value === "object" && value !== null && "concept_counts" in value
  );
}

describe("checks of what the server sends", () => {
  it.each(cases)("accept the example of %s", (_, example, check) => {
    expect(check(example)).toBe(true);
  });

  it.each(cases)("refuse %s with any part wrong", (_, example, check) => {
    const accepted = [...damaged(example)].filter((value) => check(value));

    // Any types may be counted, so that of one type may be missing.
    const stillRight = hasCounts(example)
      ? [{ ...example, concept_counts: {} }]
      : example === examples.health
        ? [{ ...examples.health, counts: {} }]
        : [];
    expect(accepted).toEqual(stillRight);
  });

  it("refuse a result that has the review of the other kind", () => {
    const { ingestion_duplicate, ingestion_pending } = examples;
    const { refresh_current, refresh_pending } = examples;

    expect(
      contracts.isWebIngestionResponse({ ...ingestion_pending, review: null }),
    ).toBe(false);
    expect(
      contracts.isWebIngestionResponse({
        ...ingestion_duplicate,
        review: ingestion_pending.review,
      }),
    ).toBe(false);
    expect(
      contracts.isWebRefreshResponse({ ...refresh_pending, review: null }),
    ).toBe(false);
    expect(
      contracts.isWebRefreshResponse({
        ...refresh_current,
        review: refresh_pending.review,
      }),
    ).toBe(false);
  });

  it("refuse a text that is none of those that the contract names", () => {
    expect(contracts.isSeverity("error")).toBe(true);
    expect(contracts.isSeverity("fatal")).toBe(false);
    expect(
      contracts.isWebReviewResponse({ ...examples.review, status: "applied" }),
    ).toBe(false);
  });

  it("refuse a number that is none", () => {
    expect(contracts.isWebCitation({ number: 1, concept_id: "a" })).toBe(true);
    expect(contracts.isWebCitation({ number: NaN, concept_id: "a" })).toBe(
      false,
    );
  });
});
