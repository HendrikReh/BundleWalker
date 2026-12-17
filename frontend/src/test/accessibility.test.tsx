// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { AppRoutes } from "../app/routes";

const workspace = {
  display_name: "knowledge",
  config_version: 1,
  concept_counts: { Topic: 1 },
  pending_review: null,
  invalid_documents: 0,
  csrf_token: "csrf-token",
};

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function renderRoutes(initialEntry = "/browse") {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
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
  document.title = "";
});

test("offers a skip link and focuses the single page heading after navigation", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(jsonResponse({ items: [], next_cursor: null }));
  const user = userEvent.setup();
  renderRoutes();

  const browseHeading = await screen.findByRole("heading", {
    name: "Browse concepts",
    level: 1,
  });
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  const skipLink = screen.getByRole("link", { name: "Skip to main content" });
  expect(skipLink.getAttribute("href")).toBe("#main-content");
  const main = screen.getByRole("main");
  expect(main.id).toBe("main-content");
  await waitFor(() => expect(document.activeElement).toBe(browseHeading));

  await user.click(skipLink);
  expect(document.activeElement).toBe(main);

  await user.click(screen.getByRole("link", { name: "Ask" }));
  const askHeading = await screen.findByRole("heading", {
    name: "Ask",
    level: 1,
  });
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  await waitFor(() => {
    expect(document.activeElement).toBe(askHeading);
    expect(document.title).toBe("Ask · BundleWalker");
  });
});

test("focuses and titles a route-level concept error", async () => {
  vi.mocked(fetch).mockImplementation((input) => {
    if (input === "/api/v1/workspace")
      return Promise.resolve(jsonResponse(workspace));
    if (input === "/api/v1/concepts")
      return Promise.resolve(jsonResponse({ items: [], next_cursor: null }));
    return Promise.resolve(
      new Response(
        JSON.stringify({
          error: {
            code: "concept_not_found",
            message: "concept does not exist",
            retryable: false,
            review_id: null,
            diagnostic_id: null,
          },
        }),
        { status: 404, headers: { "Content-Type": "application/json" } },
      ),
    );
  });
  renderRoutes("/browse/topics/missing");

  const heading = await screen.findByRole("heading", {
    name: "Concept unavailable",
    level: 1,
  });
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  await waitFor(() => {
    expect(document.activeElement).toBe(heading);
    expect(document.title).toBe("Concept unavailable · BundleWalker");
  });
  expect(screen.getByRole("alert").textContent).toContain(
    "concept does not exist",
  );
});

test("moves focus to an announced validation error", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(jsonResponse(workspace));
  const user = userEvent.setup();
  renderRoutes("/ingest");

  const sourceName = await screen.findByRole("textbox", {
    name: "Source filename",
  });
  await user.clear(sourceName);
  await user.type(sourceName, "../notes.md");
  await user.type(
    screen.getByRole("textbox", { name: "Content" }),
    "Evidence.",
  );
  await user.click(screen.getByRole("button", { name: "Prepare ingestion" }));

  const error = await screen.findByRole("alert");
  expect(error.textContent).toContain("safe source filename");
  expect(document.activeElement).toBe(error);
});

test("announces completed operations and exposes non-color lint state", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(
      jsonResponse({
        findings: [
          {
            origin: "deterministic",
            severity: "warning",
            code: "missing-description",
            message: "Description is missing.",
            path: "topics/agents.md",
            evidence_paths: ["topics/agents.md"],
            remediation: "Add a description.",
          },
        ],
        deterministic_has_errors: false,
      }),
    );
  const user = userEvent.setup();
  renderRoutes("/lint");

  await user.click(
    await screen.findByRole("button", {
      name: "Run lint",
    }),
  );

  expect((await screen.findByRole("status")).textContent).toContain(
    "Lint complete",
  );
  expect(screen.getByText("Severity: warning")).toBeTruthy();
  expect(screen.getByText("Suggested action: Add a description.")).toBeTruthy();
});

test("has no serious or critical automated accessibility violations", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(jsonResponse({ items: [], next_cursor: null }));
  const { container } = renderRoutes();
  await screen.findByRole("heading", { name: "Browse concepts" });

  expect(await blockingViolations(container)).toEqual([]);
});

test("opens the metadata of a concept without accessibility violations", async () => {
  const agents = {
    concept_id: "topics/agents",
    type: "Topic",
    title: "Agents",
    description: "What agents do.",
    tags: ["agents"],
  };
  vi.mocked(fetch).mockImplementation((input) => {
    if (input === "/api/v1/workspace")
      return Promise.resolve(jsonResponse(workspace));
    if (input === "/api/v1/concepts")
      return Promise.resolve(
        jsonResponse({ items: [agents], next_cursor: null }),
      );
    return Promise.resolve(
      jsonResponse({
        ...agents,
        markdown:
          "---\ntype: Topic\ntitle: Agents\n---\n# Agents\n\nUse tools [1].\n\n" +
          "# Citations\n\n[1] [Notes](/sources/notes.md) — raw lines 1–2\n",
        digest: "a".repeat(64),
      }),
    );
  });
  const user = userEvent.setup();
  const { container } = renderRoutes("/browse/topics/agents");

  await user.click(await screen.findByText("Metadata"));

  expect(container.querySelector("details")?.open).toBe(true);
  expect(await blockingViolations(container)).toEqual([]);
});

test("shows a proposal as a page without accessibility violations", async () => {
  const page =
    "---\ntype: Topic\ntitle: Agents\n---\n# Agents\n\nUse tools.\n\nOld text.\n";
  vi.mocked(fetch).mockImplementation((input) => {
    if (input === "/api/v1/workspace")
      return Promise.resolve(jsonResponse(workspace));
    if (input === "/api/v1/review")
      return Promise.resolve(
        jsonResponse({
          review_id: "a".repeat(32),
          kind: "ingestion",
          status: "pending",
          summary: "Integrate notes",
          diff:
            "--- wiki/log.md\n+++ wiki/log.md\n@@ -1 +1,2 @@\n # Log\n+* Entry\n" +
            "--- wiki/topics/agents.md\n+++ wiki/topics/agents.md\n" +
            "@@ -7,3 +7,5 @@\n-Use tools.\n+Use reviewed tools [1].\n \n" +
            "-Old text.\n+# Citations\n+\n" +
            "+[1] [Notes](/sources/notes.md) — raw lines 1–2\n",
          changed_paths: ["topics/agents"],
          created_at: "2026-07-25T12:00:00Z",
        }),
      );
    return Promise.resolve(
      jsonResponse({
        concept_id: "topics/agents",
        type: "Topic",
        title: "Agents",
        description: "",
        tags: [],
        markdown: page,
        digest: "a".repeat(64),
      }),
    );
  });
  const { container } = renderRoutes(`/review/${"a".repeat(32)}`);

  await screen.findByRole("article", { name: "Proposed page" });

  expect(await blockingViolations(container)).toEqual([]);
});

async function blockingViolations(container: Element) {
  const results = await axe.run(container, {
    resultTypes: ["violations"],
    rules: {
      "color-contrast": { enabled: false },
    },
  });
  return results.violations.filter(
    (violation) =>
      violation.impact === "serious" || violation.impact === "critical",
  );
}

test("finds favorites by path from the workspace manager using the keyboard", async () => {
  const fixtures = await import("./fixtures/contracts.json");
  vi.mocked(fetch).mockResolvedValueOnce(jsonResponse(fixtures.bookmarks));
  const user = userEvent.setup();
  const { container } = renderRoutes("/workspaces");
  await screen.findByRole("heading", { name: "Workspaces" });
  const search = screen.getByRole("searchbox", { name: "Search workspaces" });
  await user.type(search, "missing");
  expect(await screen.findByText("No matching workspaces.")).toBeTruthy();
  await user.clear(search);
  await user.type(search, "research");
  expect(
    await screen.findByRole("button", { name: "Open Field notes" }),
  ).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Favorites" })).toBeTruthy();
  expect(await blockingViolations(container)).toEqual([]);
});
