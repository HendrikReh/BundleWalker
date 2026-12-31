// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { WebLintFinding } from "../../api/contracts";
import { renderCockpit, requestsTo, serve } from "../../test/cockpit";
import { jsonResponse } from "../../test/responses";

function finding(values: Partial<WebLintFinding>): WebLintFinding {
  return {
    origin: "deterministic",
    severity: "warning",
    code: "ORPHAN001",
    message: "concept has no inbound concept links",
    path: "topics/agents.md",
    evidence_paths: [],
    remediation: null,
    ...values,
  };
}

function answer(...findings: readonly WebLintFinding[]) {
  return {
    findings,
    total: 4,
    checked: 3,
    counts: { "outdated-evidence": 1, overdue: 1 },
    titles: { "topics/agents.md": "Agents", "topics/tools.md": "Tools" },
    next_cursor: null,
    severities: {
      error: findings.filter((f) => f.severity === "error").length,
      warning: findings.filter((f) => f.severity === "warning").length,
    },
    deterministic_has_errors: findings.some((f) => f.severity === "error"),
  };
}

function serveHealth(lint: unknown) {
  serve({ "/api/v1/health": lint, "/api/v1/lint": lint });
}

const sentRequests = () =>
  requestsTo("/api/v1/lint").map(
    ([, init]) => JSON.parse(String(init?.body)) as unknown,
  );

beforeEach(() => vi.stubGlobal("fetch", vi.fn()));
afterEach(() => vi.unstubAllGlobals());

test("checks once on opening and asks no model", async () => {
  serveHealth(answer());
  renderCockpit("/health");

  await screen.findByText("No problems found.");
  expect(sentRequests()).toEqual([]);
  expect(requestsTo("/api/v1/health")).toHaveLength(1);
  expect(requestsTo("/api/v1/explorer")).toHaveLength(0);
});

test("puts errors first, one group for each problem, with its pages as links", async () => {
  serveHealth(
    answer(
      finding({ path: "topics/tools.md" }),
      finding({ path: "topics/agents.md" }),
      finding({
        severity: "error",
        code: "OKF001",
        message: "unreadable frontmatter",
        path: "topics/broken.md",
      }),
      finding({ code: "NEW001", message: "Something new.", path: null }),
    ),
  );
  renderCockpit("/health");

  const problems = await screen.findByRole("region", { name: "Problems" });
  await screen.findByText("4 pages in the wiki");
  expect(
    within(problems)
      .getAllByRole("heading", { level: 3 })
      .map((heading) => heading.textContent),
  ).toEqual([
    "Files that cannot be read",
    "NEW001",
    "Pages that no other page links to",
  ]);
  expect(problems.textContent).toContain("Error");
  expect(problems.textContent).toContain("unreadable frontmatter");
  expect(problems.textContent).toContain("Whole workspace");

  // A page that can be read is a link. A file that cannot be read has no page to lead to.
  expect(
    within(problems)
      .getAllByRole("link")
      .map((link) => [link.textContent, link.getAttribute("href")]),
  ).toEqual([
    ["Agents", "/browse/topics/agents"],
    ["Tools", "/browse/topics/tools"],
  ]);
});

test("the upkeep of the wiki leads to the pages it concerns", async () => {
  serveHealth(answer());
  const user = userEvent.setup();
  renderCockpit("/health");

  const upkeep = await screen.findByRole("region", { name: "Upkeep" });
  const outdated = await within(upkeep).findByRole("link", {
    name: "1 page cites an overdue or retired page",
  });
  expect(upkeep.textContent).toContain("3 of 4 pages are checked by a person");
  await user.click(outdated);
  expect(screen.getByTestId("address").textContent).toBe(
    "/browse?show=outdated-evidence",
  );
});

test("a model is asked only by its own button, once at a time", async () => {
  serveHealth(answer());
  const user = userEvent.setup();
  renderCockpit("/health");
  await screen.findByText("No problems found.");

  let resolve!: (response: Response) => void;
  serveHealth(new Promise<Response>((done) => (resolve = done)));
  await user.type(
    screen.getByRole("textbox", { name: "Model (optional)" }),
    "test:model",
  );
  const button = screen.getByRole("button", { name: "Check with a model" });
  await user.click(button);
  await user.click(button);
  expect(sentRequests()).toEqual([{ semantic: true, model: "test:model" }]);

  resolve(
    jsonResponse(
      answer(
        finding({}),
        finding({
          origin: "semantic",
          severity: "info",
          code: "SEM-GAP",
          message: "Explain how tools support agents.",
          remediation: "Add one example.",
        }),
      ),
    ),
  );
  const advice = await screen.findByRole("region", {
    name: "Suggestions of the model",
  });
  expect(advice.textContent).toContain("Explain how tools support agents.");
  expect(advice.textContent).toContain("Suggested action: Add one example.");
  expect(advice.textContent).not.toContain("no other page links");
});

test("a failed check says so and can be repeated", async () => {
  const failure = jsonResponse(
    {
      error: {
        code: "workspace_busy",
        message: "workspace is busy; try again",
        retryable: false,
        review_id: null,
        diagnostic_id: null,
      },
    },
    409,
  );
  serveHealth(failure);
  const user = userEvent.setup();
  renderCockpit("/health");
  expect((await screen.findByRole("alert")).textContent).toContain(
    "workspace is busy",
  );
  expect(screen.queryByText("No problems found.")).toBeNull();

  serveHealth(answer());
  await user.click(screen.getByRole("button", { name: "Check again" }));
  await waitFor(() =>
    expect(screen.getByText("No problems found.")).toBeTruthy(),
  );
});

test("refresh drops continuation pages and requests one report", async () => {
  const user = userEvent.setup();
  serve({
    "/api/v1/health": { ...answer(finding({})), next_cursor: "second" },
    "/api/v1/health?cursor=second": answer(
      finding({ code: "LATE", message: "Another issue." }),
    ),
  });
  renderCockpit("/health");
  await user.click(
    await screen.findByRole("button", { name: "Load more findings" }),
  );
  await screen.findByText("Another issue.");
  serveHealth(answer());
  await user.click(screen.getByRole("button", { name: "Check again" }));
  await screen.findByText("No problems found.");
  expect(requestsTo("/api/v1/health")).toHaveLength(2);
  expect(requestsTo("/api/v1/health?cursor=second")).toHaveLength(1);
});
