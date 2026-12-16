// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";

import { AppRoutes } from "./routes";

afterEach(() => {
  vi.unstubAllGlobals();
});

test("renders the authenticated local review cockpit shell", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            display_name: "knowledge",
            config_version: 1,
            concept_counts: {},
            pending_review: null,
            invalid_documents: 0,
            csrf_token: "csrf-token",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], next_cursor: null }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
  );
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/browse"]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  await screen.findByRole("heading", { name: "Browse concepts" });
  expect(
    screen.getByRole("banner", { name: "Workspace" }).textContent,
  ).toContain("knowledge");
});

function renderShell(invalidDocuments: number) {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            display_name: "knowledge",
            config_version: 1,
            concept_counts: {},
            pending_review: null,
            invalid_documents: invalidDocuments,
            csrf_token: "csrf-token",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], next_cursor: null }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
  );
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/browse"]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test("says nothing about invalid documents when every wiki file is valid", async () => {
  renderShell(0);

  await screen.findByRole("heading", { name: "Browse concepts" });
  expect(screen.queryByText(/not a valid OKF document/)).toBeNull();
  expect(screen.queryByText(/not valid OKF documents/)).toBeNull();
});

test.each([
  [1, "1 wiki file is not a valid OKF document and is left out.", "it"],
  [3, "3 wiki files are not valid OKF documents and are left out.", "them"],
])(
  "points to lint when %i wiki files are left out",
  async (count, sentence, pronoun) => {
    renderShell(count);

    await screen.findByRole("heading", { name: "Browse concepts" });
    const workspace = screen.getByRole("banner", { name: "Workspace" });
    expect(workspace.textContent).toContain(sentence);
    const link = screen.getByRole("link", {
      name: `Run lint to find ${pronoun}.`,
    });
    expect(link.getAttribute("href")).toBe("/lint");
  },
);

test("rejects a workspace response without the invalid document count", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          display_name: "knowledge",
          config_version: 1,
          concept_counts: {},
          pending_review: null,
          csrf_token: "csrf-token",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    ),
  );
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/browse"]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  await screen.findByRole("heading", { name: "Workspace unavailable" });
});

function renderWithPendingReview(route: string) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation((input: unknown) => {
      const body =
        input === "/api/v1/workspace"
          ? {
              display_name: "knowledge",
              config_version: 1,
              concept_counts: {},
              pending_review: {
                review_id: "a".repeat(32),
                kind: "ingestion",
                status: "pending",
                summary: "Prepared notes",
              },
              invalid_documents: 0,
              csrf_token: "csrf-token",
            }
          : { items: [], next_cursor: null };
      return Promise.resolve(
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    }),
  );
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter initialEntries={[route]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

test("says on every page that a proposal waits", async () => {
  renderWithPendingReview("/browse");

  const review = await screen.findByRole("link", { name: "Review 1 waiting" });
  expect(review.getAttribute("href")).toBe(`/review/${"a".repeat(32)}`);
  expect(screen.queryByText(/before preparing another change/)).toBeNull();
});

test.each(["/ask", "/ingest"])(
  "says on %s that the waiting proposal comes first",
  async (route) => {
    renderWithPendingReview(route);

    await screen.findByText(/before preparing another change/);
    expect(
      screen.getByRole("link", { name: "Open the proposal" }),
    ).toBeTruthy();
  },
);
