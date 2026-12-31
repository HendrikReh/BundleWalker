// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { AppRoutes } from "../../app/routes";
import { jsonResponse } from "../../test/responses";

const reviewId = "a".repeat(32);
const workspace = {
  display_name: "knowledge",
  config_version: 1,
  concept_counts: { Topic: 1 },
  pending_review: null,
  invalid_documents: 0,
  csrf_token: "csrf-token",
};
const synthesis = {
  answer: {
    title: "Agent tools synthesis",
    markdown:
      "# Synthesis\n\nAgents can use tools [1].\n\n# Citations\n\n[1] [Agents](/topics/agents.md)\n",
    citations: [{ number: 1, concept_id: "topics/agents" }],
  },
  review: {
    review_id: reviewId,
    kind: "synthesis",
    status: "pending",
    summary: "Saved synthesis: Agent tools synthesis",
    diff: "--- /dev/null\n+++ wiki/syntheses/agent-tools-synthesis.md\n",
    changed_paths: ["syntheses/agent-tools-synthesis.md"],
    created_at: "2026-07-25T12:00:00Z",
  },
};

function renderAsk(route = "/ask") {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[route]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

test.each([
  ["/ask", "/api/v1/syntheses", "Question", "Ask and draft a page"],
  [
    "/refresh/syntheses/agent-framework",
    "/api/v1/refreshes",
    "What should change?",
    "Prepare proposal",
  ],
])(
  "shows a review that went stale at publication on %s",
  async (route, endpoint, label, action) => {
    let published = false;
    let inspected = false;
    const stale = {
      ...synthesis.review,
      kind: route === "/ask" ? "synthesis" : "refresh",
      status: "stale",
    };
    vi.mocked(fetch).mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/v1/workspace") {
        return jsonResponse({
          ...workspace,
          pending_review: published
            ? {
                review_id: reviewId,
                kind: stale.kind,
                status: stale.status,
                summary: stale.summary,
              }
            : null,
        });
      }
      if (path === "/api/v1/concepts/syntheses/agent-framework") {
        return jsonResponse({
          concept_id: "syntheses/agent-framework",
          type: "Synthesis",
          title: "Agent framework",
          description: "An answer.",
          tags: [],
          markdown: "Original",
          digest: "a".repeat(64),
        });
      }
      if (path === endpoint) {
        published = true;
        return jsonResponse(
          {
            error: {
              code: "review_stale",
              message: "review is stale",
              retryable: false,
              review_id: null,
              diagnostic_id: null,
            },
          },
          409,
        );
      }
      if (path === "/api/v1/review") {
        inspected = published;
        return jsonResponse(stale);
      }
      throw new Error("Unexpected request");
    });
    const user = userEvent.setup();
    renderAsk(route);
    await user.type(
      await screen.findByRole("textbox", { name: label }),
      "Use evidence",
    );
    await user.click(
      screen.getByRole("checkbox", { name: "Use current sources only" }),
    );
    const submit = screen.getByRole("button", { name: action });
    await user.click(submit);
    await screen.findByText("review is stale");
    const link = await screen.findByRole("link", { name: "Open the proposal" });
    expect(link.getAttribute("href")).toBe("/review/" + reviewId);
    expect(inspected).toBe(true);
    expect(submit).toHaveProperty("disabled", true);
    expect(
      screen.queryByRole("heading", { name: synthesis.answer.title }),
    ).toBeNull();
  },
);

test("drafting a page is a request of its own and does not ask twice", async () => {
  let workspaceCalls = 0;
  let reviewCalls = 0;
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      workspaceCalls += 1;
      return Promise.resolve(
        jsonResponse(
          workspaceCalls === 1
            ? workspace
            : {
                ...workspace,
                pending_review: {
                  review_id: reviewId,
                  kind: "synthesis",
                  status: "pending",
                  summary: synthesis.review.summary,
                },
              },
        ),
      );
    }
    if (path === "/api/v1/review") {
      reviewCalls += 1;
      return Promise.resolve(jsonResponse(synthesis.review));
    }
    if (path === "/api/v1/syntheses") {
      return Promise.resolve(jsonResponse(synthesis));
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderAsk();

  const question = await screen.findByRole("textbox", { name: "Question" });
  const model = screen.getByRole("textbox", { name: "Model (optional)" });
  await user.type(question, "What do agents use?");
  await user.type(model, "test:model");
  expect(screen.getByRole("button", { name: "Ask" })).toBeTruthy();
  await user.click(
    screen.getByRole("button", { name: "Ask and draft a page" }),
  );

  expect(
    await screen.findByRole("heading", {
      name: "Agent tools synthesis",
      level: 2,
    }),
  ).toBeTruthy();
  const reviewLink = await screen.findByRole("link", {
    name: "Review the drafted page",
  });
  expect(reviewLink.getAttribute("href")).toBe(`/review/${reviewId}`);
  const synthesisCalls = vi
    .mocked(fetch)
    .mock.calls.filter(([url]) => url === "/api/v1/syntheses");
  expect(synthesisCalls).toHaveLength(1);
  expect(JSON.parse(String(synthesisCalls[0]?.[1]?.body))).toEqual({
    question: "What do agents use?",
    model: "test:model",
  });
  expect(
    vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/v1/ask"),
  ).toHaveLength(0);
  await waitFor(() => {
    expect(workspaceCalls).toBe(2);
    expect(reviewCalls).toBe(1);
  });
});

test("preserves the question and model after a bounded synthesis failure", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(
      jsonResponse(
        {
          error: {
            code: "configuration_error",
            message: "an agent model is required",
            retryable: false,
            review_id: null,
            diagnostic_id: null,
          },
        },
        400,
      ),
    );
  const user = userEvent.setup();
  renderAsk();

  const question = await screen.findByRole("textbox", { name: "Question" });
  const model = screen.getByRole("textbox", { name: "Model (optional)" });
  await user.type(question, "What do agents use?");
  await user.type(model, "missing:model");
  await user.click(
    screen.getByRole("button", { name: "Ask and draft a page" }),
  );

  await screen.findByText("an agent model is required");
  expect((question as HTMLTextAreaElement).value).toBe("What do agents use?");
  expect((model as HTMLInputElement).value).toBe("missing:model");
  expect(screen.getByRole("status").textContent).toContain("Drafting failed");
});

test("retains a successful synthesis without a review link when workspace reconciliation fails", async () => {
  let workspaceCalls = 0;
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      workspaceCalls += 1;
      return workspaceCalls === 1
        ? Promise.resolve(jsonResponse(workspace))
        : Promise.reject(new Error("workspace reload failed"));
    }
    if (path === "/api/v1/syntheses") {
      return Promise.resolve(jsonResponse(synthesis));
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderAsk();

  await user.type(
    await screen.findByRole("textbox", { name: "Question" }),
    "What do agents use?",
  );
  await user.click(
    screen.getByRole("button", { name: "Ask and draft a page" }),
  );

  expect(
    await screen.findByRole("heading", {
      name: "Agent tools synthesis",
      level: 2,
    }),
  ).toBeTruthy();
  expect(
    screen.queryByRole("link", { name: "Review the drafted page" }),
  ).toBeNull();
  expect(
    (
      await screen.findByRole("status", {
        name: "Draft status warning",
      })
    ).textContent,
  ).toContain("The draft was prepared, but its review could not be confirmed");
  expect(screen.queryByText("Drafting failed")).toBeNull();
  expect(
    vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/v1/syntheses"),
  ).toHaveLength(1);
  expect(
    screen.getByRole("button", { name: "Ask and draft a page" }),
  ).toHaveProperty("disabled", true);
  await user.click(
    screen.getByRole("button", { name: "Ask and draft a page" }),
  );
  expect(
    vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/v1/syntheses"),
  ).toHaveLength(1);
});

test("retains a successful synthesis without a review link when review reconciliation fails", async () => {
  let workspaceCalls = 0;
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      workspaceCalls += 1;
      return Promise.resolve(
        workspaceCalls === 1
          ? jsonResponse(workspace)
          : jsonResponse({
              ...workspace,
              pending_review: {
                review_id: reviewId,
                kind: "synthesis",
                status: "pending",
                summary: synthesis.review.summary,
              },
            }),
      );
    }
    if (path === "/api/v1/syntheses") {
      return Promise.resolve(jsonResponse(synthesis));
    }
    if (path === "/api/v1/review") {
      return Promise.reject(new Error("review reload failed"));
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderAsk();

  await user.type(
    await screen.findByRole("textbox", { name: "Question" }),
    "What do agents use?",
  );
  await user.click(
    screen.getByRole("button", { name: "Ask and draft a page" }),
  );

  expect(
    await screen.findByRole("heading", {
      name: "Agent tools synthesis",
      level: 2,
    }),
  ).toBeTruthy();
  expect(
    screen.queryByRole("link", { name: "Review the drafted page" }),
  ).toBeNull();
  expect(
    (
      await screen.findByRole("status", {
        name: "Draft status warning",
      })
    ).textContent,
  ).toContain("The draft was prepared, but its review could not be confirmed");
  expect(screen.queryByText("Drafting failed")).toBeNull();
  expect(
    screen.getByRole("button", { name: "Ask and draft a page" }),
  ).toHaveProperty("disabled", true);
});

test.each(["workspace", "review"] as const)(
  "blocks an unreconciled synthesis when the authoritative %s review ID mismatches",
  async (mismatchSource) => {
    const wrongReviewId = "b".repeat(32);
    let workspaceCalls = 0;
    vi.mocked(fetch).mockImplementation((input) => {
      const path = String(input);
      if (path === "/api/v1/workspace") {
        workspaceCalls += 1;
        return Promise.resolve(
          workspaceCalls === 1
            ? jsonResponse(workspace)
            : jsonResponse({
                ...workspace,
                pending_review: {
                  review_id:
                    mismatchSource === "workspace" ? wrongReviewId : reviewId,
                  kind: "synthesis",
                  status: "pending",
                  summary: synthesis.review.summary,
                },
              }),
        );
      }
      if (path === "/api/v1/syntheses") {
        return Promise.resolve(jsonResponse(synthesis));
      }
      if (path === "/api/v1/review") {
        return Promise.resolve(
          jsonResponse({
            ...synthesis.review,
            review_id: mismatchSource === "review" ? wrongReviewId : reviewId,
          }),
        );
      }
      throw new Error(`Unexpected request: ${path}`);
    });
    const user = userEvent.setup();
    renderAsk();

    await user.type(
      await screen.findByRole("textbox", { name: "Question" }),
      "What do agents use?",
    );
    await user.click(
      screen.getByRole("button", { name: "Ask and draft a page" }),
    );

    expect(
      await screen.findByRole("heading", {
        name: "Agent tools synthesis",
        level: 2,
      }),
    ).toBeTruthy();
    expect(
      screen.queryByRole("link", { name: "Review the drafted page" }),
    ).toBeNull();
    await screen.findByRole("status", {
      name: "Draft status warning",
    });
    expect(screen.queryByText("Drafting failed")).toBeNull();
    expect(
      screen.getByRole("button", { name: "Ask and draft a page" }),
    ).toHaveProperty("disabled", true);
    await user.click(
      screen.getByRole("button", { name: "Ask and draft a page" }),
    );
    expect(
      vi
        .mocked(fetch)
        .mock.calls.filter(([url]) => url === "/api/v1/syntheses"),
    ).toHaveLength(1);
  },
);
