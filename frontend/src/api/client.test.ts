// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import examples from "../test/fixtures/contracts.json";
import { ApiClient } from "./client";

const REVIEW_ID = examples.mutation.review_id;

function answerWith(body: unknown, status = 200) {
  vi.mocked(fetch).mockResolvedValueOnce(
    new Response(JSON.stringify(body), { status }),
  );
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ApiClient", () => {
  it("gives back an answer that fits its contract", async () => {
    answerWith(examples.concept);

    const concept = new ApiClient().concept(examples.concept.concept_id);

    await expect(concept).resolves.toEqual(examples.concept);
  });

  it("refuses an answer that does not", async () => {
    answerWith({ ...examples.concept, markdown: null });

    const concept = new ApiClient().concept(examples.concept.concept_id);

    await expect(concept).rejects.toThrow("Invalid API response");
  });

  it("takes the absence of a review for an answer", async () => {
    answerWith(null);

    await expect(new ApiClient().review()).resolves.toBeNull();
  });

  it("refuses the result of another action than the one asked for", async () => {
    const client = new ApiClient();
    answerWith(examples.workspace);
    await client.workspace();

    answerWith({ review_id: REVIEW_ID, status: "discarded" });
    await expect(client.applyReview(REVIEW_ID)).rejects.toThrow(
      "Invalid API response",
    );

    answerWith({ review_id: REVIEW_ID, status: "discarded" });
    await expect(client.discardReview(REVIEW_ID)).resolves.toEqual({
      review_id: REVIEW_ID,
      status: "discarded",
    });
  });

  it("shows the error that the server describes", async () => {
    answerWith(examples.error, 409);

    await expect(new ApiClient().workspace()).rejects.toMatchObject({
      name: "ApiError",
      code: examples.error.error.code,
      message: examples.error.error.message,
      retryable: examples.error.error.retryable,
    });
  });

  it.each([
    ["no error", { detail: "Bad Gateway" }],
    ["an incomplete error", { error: { code: "busy", message: "Busy" } }],
    [
      "an endless message",
      { error: { ...examples.error.error, message: "x".repeat(2_001) } },
    ],
  ])("shows a plain message for a failure with %s", async (_, body) => {
    answerWith(body, 502);

    await expect(new ApiClient().workspace()).rejects.toMatchObject({
      code: "request_failed",
      message: "Request failed",
    });
  });
});
