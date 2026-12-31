// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { UserEvent } from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { queryKeys } from "../../api/queries";
import { AppRoutes } from "../../app/routes";
import { jsonResponse } from "../../test/responses";

const reviewId = "a".repeat(32);
const replacementId = "b".repeat(32);
const review = {
  review_id: reviewId,
  kind: "ingestion",
  status: "pending",
  summary: "Integrate browser notes",
  diff:
    "--- /dev/null\n" +
    "+++ wiki/sources/browser-notes.md\n" +
    "@@ -0,0 +1,2 @@\n" +
    "+# Browser notes\n" +
    "+Complete evidence.\n",
  changed_paths: ["sources/browser-notes"],
  created_at: "2026-07-25T12:00:00Z",
};
const workspace = {
  display_name: "knowledge",
  config_version: 1,
  concept_counts: { Source: 1 },
  pending_review: {
    review_id: reviewId,
    kind: "ingestion",
    status: "pending",
    summary: "Integrate browser notes",
  },
  invalid_documents: 0,
  csrf_token: "csrf-token",
};

function LocationProbe() {
  return <output data-testid="location">{useLocation().pathname}</output>;
}

function renderReview() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  const invalidate = vi.spyOn(queryClient, "invalidateQueries");
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/review/${reviewId}`]}>
        <AppRoutes />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { queryClient, invalidate };
}

function errorResponse(
  code: string,
  message: string,
  currentReviewId: string | null = null,
) {
  return jsonResponse(
    {
      error: {
        code,
        message,
        retryable: false,
        review_id: currentReviewId,
        diagnostic_id: null,
      },
    },
    code === "review_not_found" ? 404 : 409,
  );
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockReturnValue({
      matches: false,
      media: "(max-width: 48rem)",
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function sentDecisions(): readonly string[] {
  return vi
    .mocked(fetch)
    .mock.calls.map(([path]) => String(path))
    .filter((path) => path.includes("/reviews/"));
}

async function confirmWith(user: UserEvent, verb: "Apply" | "Discard") {
  await user.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: verb }),
  );
}

test("shows what is proposed and only whole-proposal resolution controls", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(jsonResponse(review));
  renderReview();

  expect(
    await screen.findByRole("heading", { name: "Review proposal" }),
  ).toBeTruthy();
  expect(screen.getByText(/checks found no errors/).textContent).toMatch(
    /^Prepared .+\. The checks found no errors\.$/,
  );
  expect(screen.getByText("Integrate browser notes")).toBeTruthy();
  expect(screen.getByText("wiki/sources/browser-notes.md")).toBeTruthy();
  expect(screen.getByText(reviewId)).toBeTruthy();
  expect(screen.getByText("2026-07-25T12:00:00Z")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Apply proposal" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Discard proposal" })).toBeTruthy();
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(screen.queryByText(/partial/i)).toBeNull();
});

test.each([
  ["Apply proposal", "Apply", "apply", "applied", "Read the result"],
  [
    "Discard proposal",
    "Discard",
    "discard",
    "discarded",
    "The wiki did not change.",
  ],
])(
  "confirms and resolves the complete proposal through %s",
  async (buttonName, verb, action, status, consequence) => {
    vi.mocked(fetch).mockImplementation((input) => {
      const path = String(input);
      if (path === "/api/v1/workspace")
        return Promise.resolve(jsonResponse(workspace));
      if (path === "/api/v1/review")
        return Promise.resolve(jsonResponse(review));
      if (path === `/api/v1/reviews/${reviewId}/${action}`) {
        return Promise.resolve(jsonResponse({ review_id: reviewId, status }));
      }
      throw new Error(`Unexpected request: ${path}`);
    });
    const user = userEvent.setup();
    renderReview();
    await screen.findByRole("heading", { name: "Review proposal" });

    await user.click(screen.getByRole("button", { name: buttonName }));
    const dialog = screen.getByRole("dialog", {
      name: `${verb} this proposal?`,
    });
    expect(dialog.textContent).toContain("Integrate browser notes");
    expect(dialog.textContent).toContain("The entire proposal");
    expect(sentDecisions()).toHaveLength(0);
    await user.click(within(dialog).getByRole("button", { name: verb }));

    await waitFor(() => {
      expect(screen.getByTestId("location").textContent).toBe("/browse");
    });
    expect(sentDecisions()).toEqual([`/api/v1/reviews/${reviewId}/${action}`]);
    const notice = await screen.findByText(consequence, { exact: false });
    expect(notice.closest("[role=status]")?.textContent).toContain(
      "Integrate browser notes",
    );
  },
);

test("keeps both controls disabled through mutation and query reconciliation", async () => {
  let resolveMutation!: (response: Response) => void;
  let resolveReload!: (response: Response) => void;
  const mutation = new Promise<Response>((resolve) => {
    resolveMutation = resolve;
  });
  const reload = new Promise<Response>((resolve) => {
    resolveReload = resolve;
  });
  let workspaceCalls = 0;
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      workspaceCalls += 1;
      return workspaceCalls === 1
        ? Promise.resolve(jsonResponse(workspace))
        : reload;
    }
    if (path === "/api/v1/review") return Promise.resolve(jsonResponse(review));
    if (path === `/api/v1/reviews/${reviewId}/apply`) return mutation;
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderReview();
  const apply = await screen.findByRole("button", { name: "Apply proposal" });
  const discard = screen.getByRole("button", { name: "Discard proposal" });

  await user.click(apply);
  await confirmWith(user, "Apply");
  expect((apply as HTMLButtonElement).disabled).toBe(true);
  expect((discard as HTMLButtonElement).disabled).toBe(true);
  resolveMutation(jsonResponse({ review_id: reviewId, status: "applied" }));
  await waitFor(() => expect(workspaceCalls).toBe(2));
  expect((apply as HTMLButtonElement).disabled).toBe(true);
  expect((discard as HTMLButtonElement).disabled).toBe(true);

  resolveReload(jsonResponse({ ...workspace, pending_review: null }));
  await waitFor(() => {
    expect(screen.getByTestId("location").textContent).toBe("/browse");
  });
});

test("invalidates exact authoritative queries before navigating after success", async () => {
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace")
      return Promise.resolve(jsonResponse(workspace));
    if (path === "/api/v1/review") return Promise.resolve(jsonResponse(review));
    if (path === `/api/v1/reviews/${reviewId}/apply`) {
      return Promise.resolve(
        jsonResponse({ review_id: reviewId, status: "applied" }),
      );
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  const { invalidate } = renderReview();
  let finishInvalidation!: () => void;
  const finalInvalidation = new Promise<void>((resolve) => {
    finishInvalidation = resolve;
  });
  invalidate.mockImplementation((options) =>
    options?.queryKey === queryKeys.lint
      ? finalInvalidation
      : Promise.resolve(undefined),
  );
  await user.click(
    await screen.findByRole("button", { name: "Apply proposal" }),
  );
  await confirmWith(user, "Apply");

  await waitFor(() => expect(invalidate).toHaveBeenCalledTimes(9));
  expect(screen.getByTestId("location").textContent).toBe(
    `/review/${reviewId}`,
  );
  expect(invalidate.mock.calls.map(([options]) => options?.queryKey)).toEqual([
    queryKeys.workspace,
    queryKeys.review,
    queryKeys.concepts,
    ["concept"],
    ["concept-search"],
    ["concept-evidence"],
    ["relationships"],
    ["neighborhood"],
    queryKeys.lint,
  ]);
  finishInvalidation();
  await waitFor(() => {
    expect(screen.getByTestId("location").textContent).toBe("/browse");
  });
});

test("reloads and announces the current proposal after a resolution conflict without retrying", async () => {
  const replacement = {
    ...review,
    review_id: replacementId,
    summary: "A newer authoritative proposal",
  };
  const replacementWorkspace = {
    ...workspace,
    pending_review: {
      ...workspace.pending_review,
      review_id: replacementId,
      summary: replacement.summary,
    },
  };
  let workspaceCalls = 0;
  let reviewCalls = 0;
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      workspaceCalls += 1;
      return Promise.resolve(
        jsonResponse(workspaceCalls === 1 ? workspace : replacementWorkspace),
      );
    }
    if (path === "/api/v1/review") {
      reviewCalls += 1;
      return Promise.resolve(
        jsonResponse(reviewCalls === 1 ? review : replacement),
      );
    }
    if (path === `/api/v1/reviews/${reviewId}/apply`) {
      return Promise.resolve(
        errorResponse(
          "review_id_mismatch",
          "review ID does not match the pending review",
          replacementId,
        ),
      );
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderReview();
  await user.click(
    await screen.findByRole("button", { name: "Apply proposal" }),
  );
  await confirmWith(user, "Apply");

  expect(
    (
      await screen.findByRole("status", {
        name: "Review state changed",
      })
    ).textContent,
  ).toContain("A newer authoritative proposal");
  expect(screen.getByText(replacementId)).toBeTruthy();
  await waitFor(() => {
    expect(screen.getByTestId("location").textContent).toBe(
      `/review/${replacementId}`,
    );
  });
  expect(
    vi
      .mocked(fetch)
      .mock.calls.filter(
        ([path]) => String(path) === `/api/v1/reviews/${reviewId}/apply`,
      ),
  ).toHaveLength(1);
});

test("keeps resolution blocked and does not navigate when success reconciliation fails", async () => {
  let workspaceCalls = 0;
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      workspaceCalls += 1;
      return workspaceCalls === 1
        ? Promise.resolve(jsonResponse(workspace))
        : Promise.reject(new Error("workspace reload failed"));
    }
    if (path === "/api/v1/review") return Promise.resolve(jsonResponse(review));
    if (path === `/api/v1/reviews/${reviewId}/apply`) {
      return Promise.resolve(
        jsonResponse({ review_id: reviewId, status: "applied" }),
      );
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderReview();
  await user.click(
    await screen.findByRole("button", { name: "Apply proposal" }),
  );
  await confirmWith(user, "Apply");

  expect(
    await screen.findByRole("status", {
      name: "Review reconciliation failed",
    }),
  ).toBeTruthy();
  expect(screen.getByTestId("location").textContent).toBe(
    `/review/${reviewId}`,
  );
  expect(
    (
      screen.getByRole("button", {
        name: "Apply proposal",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(
    (
      screen.getByRole("button", {
        name: "Discard proposal",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
});

test("does not reuse stale cached review or retry when conflict reconciliation fails", async () => {
  let reviewCalls = 0;
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      return Promise.resolve(jsonResponse(workspace));
    }
    if (path === "/api/v1/review") {
      reviewCalls += 1;
      return reviewCalls === 1
        ? Promise.resolve(jsonResponse(review))
        : Promise.reject(new Error("review reload failed"));
    }
    if (path === `/api/v1/reviews/${reviewId}/apply`) {
      return Promise.resolve(
        errorResponse(
          "review_id_mismatch",
          "review ID does not match the pending review",
          replacementId,
        ),
      );
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderReview();
  await user.click(
    await screen.findByRole("button", { name: "Apply proposal" }),
  );
  await confirmWith(user, "Apply");

  expect(
    await screen.findByRole("status", {
      name: "Review reconciliation failed",
    }),
  ).toBeTruthy();
  expect(screen.queryByText(/Current proposal:/)).toBeNull();
  expect(screen.getByTestId("location").textContent).toBe(
    `/review/${reviewId}`,
  );
  expect(
    (
      screen.getByRole("button", {
        name: "Apply proposal",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(
    vi
      .mocked(fetch)
      .mock.calls.filter(
        ([path]) => String(path) === `/api/v1/reviews/${reviewId}/apply`,
      ),
  ).toHaveLength(1);
});

test("keeps the no-longer-pending conflict announcement in the live region", async () => {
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
            : { ...workspace, pending_review: null },
        ),
      );
    }
    if (path === "/api/v1/review") {
      reviewCalls += 1;
      return Promise.resolve(jsonResponse(reviewCalls === 1 ? review : null));
    }
    if (path === `/api/v1/reviews/${reviewId}/discard`) {
      return Promise.resolve(
        errorResponse("review_not_found", "review was not found"),
      );
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderReview();
  await user.click(
    await screen.findByRole("button", { name: "Discard proposal" }),
  );
  await confirmWith(user, "Discard");

  expect(
    (
      await screen.findByRole("status", {
        name: "Review state changed",
      })
    ).textContent,
  ).toContain("The proposal is no longer pending.");
  expect(
    screen.getByRole("heading", { name: "Nothing to review" }),
  ).toBeTruthy();
});

test("does not mutate when confirmation is declined", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(jsonResponse(review));
  const user = userEvent.setup();
  renderReview();

  await user.click(
    await screen.findByRole("button", { name: "Discard proposal" }),
  );

  await user.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }),
  );

  expect(screen.queryByRole("dialog")).toBeNull();
  expect(sentDecisions()).toHaveLength(0);
});

describe("the proposal", () => {
  const log =
    "--- wiki/log.md\n+++ wiki/log.md\n@@ -1 +1,2 @@\n # Log\n+* Entry\n";
  const newSource =
    "--- /dev/null\n" +
    "+++ wiki/sources/browser-notes.md\n" +
    "@@ -0,0 +1,11 @@\n" +
    "+---\n" +
    "+type: Source\n" +
    "+title: Browser notes\n" +
    "+description: Notes from the browser.\n" +
    "+---\n" +
    "+# Browser notes\n" +
    "+\n" +
    "+Complete evidence [1].\n" +
    "+\n" +
    "+# Citations\n" +
    "+[1] [Browser notes](/sources/browser-notes.md) — raw lines 1–3\n";
  const agentsPage =
    "---\n" +
    "type: Topic\n" +
    "title: Agents\n" +
    "description: Knowledge about agents.\n" +
    "timestamp: 2026-07-25 12:00:00+00:00\n" +
    "---\n" +
    "# Agents\n" +
    "\n" +
    "Agents act in a loop [1].\n" +
    "\n" +
    "A host such as MCP makes tools available.\n" +
    "\n" +
    "# Citations\n" +
    "\n" +
    "[1] [Loop notes](/sources/loop.md) — raw lines 4–9\n";
  const changedTopic =
    "--- wiki/topics/agents.md\n" +
    "+++ wiki/topics/agents.md\n" +
    "@@ -2,14 +2,15 @@\n" +
    " type: Topic\n" +
    " title: Agents\n" +
    " description: Knowledge about agents.\n" +
    "-timestamp: 2026-07-25 12:00:00+00:00\n" +
    "+timestamp: 2026-12-16 08:12:00+00:00\n" +
    " ---\n" +
    " # Agents\n" +
    " \n" +
    " Agents act in a loop [1].\n" +
    " \n" +
    "-A host such as MCP makes tools available.\n" +
    "+A host such as MCP offers tools to several agents [2].\n" +
    " \n" +
    " # Citations\n" +
    " \n" +
    " [1] [Loop notes](/sources/loop.md) — raw lines 4–9\n" +
    "+[2] [Browser notes](/sources/browser-notes.md) — raw lines 1–3\n";

  function open(
    diff: string,
    changedPaths: readonly string[],
    pages: Readonly<Record<string, string>> = {},
  ) {
    vi.mocked(fetch).mockImplementation((input) => {
      const path = String(input);
      if (path === "/api/v1/workspace")
        return Promise.resolve(jsonResponse(workspace));
      if (path === "/api/v1/review")
        return Promise.resolve(
          jsonResponse({ ...review, diff, changed_paths: changedPaths }),
        );
      const id = path.replace("/api/v1/concepts/", "");
      const markdown = pages[id];
      if (markdown === undefined)
        return Promise.resolve(
          errorResponse("review_not_found", "concept does not exist"),
        );
      return Promise.resolve(
        jsonResponse({
          concept_id: id,
          type: "Topic",
          title: "Agents",
          description: "Knowledge about agents.",
          tags: [],
          markdown,
          digest: "a".repeat(64),
        }),
      );
    });
    renderReview();
    return screen.findByRole("heading", { name: "Review proposal" });
  }

  function proposedPage() {
    return screen.findByRole("article", { name: "Proposed page" });
  }

  test("shows a new page as a page and counts the lines it leaves out", async () => {
    const user = userEvent.setup();
    await open(newSource, ["sources/browser-notes"]);

    const page = await proposedPage();
    expect(
      within(page).getByRole("heading", { name: "Browser notes", level: 2 }),
    ).toBeTruthy();
    expect(within(page).getByText("Notes from the browser.")).toBeTruthy();
    expect(within(page).getByText("Complete evidence [1].")).toBeTruthy();
    expect(within(page).getByText("New")).toBeTruthy();
    expect(page.querySelector("ins, del")).toBeNull();
    expect(page.textContent).toContain(
      "Not shown here: 5 changed metadata lines.",
    );
    expect(screen.queryByTestId("review-diff")).toBeNull();

    await user.click(
      within(page).getByRole("button", { name: "See them in the exact diff" }),
    );

    expect(screen.getByTestId("review-diff").textContent).toContain(
      "+title: Browser notes",
    );
    expect(screen.queryByRole("article", { name: "Proposed page" })).toBeNull();
  });

  test("marks in words and in the text what changes on a page", async () => {
    await open(changedTopic, ["topics/agents"], {
      "topics/agents": agentsPage,
    });

    const page = await proposedPage();
    expect(
      [...page.querySelectorAll(".proof-row[data-change]")].map((row) => [
        row.getAttribute("data-change"),
        row.textContent,
      ]),
    ).toEqual([
      ["none", "Agents act in a loop [1]."],
      [
        "reworded",
        "RewordedA host such as MCP makesoffers tools availableto several agents [2].",
      ],
    ]);
    expect(
      [...page.querySelectorAll("del")].map((node) => node.textContent),
    ).toEqual(["makes", "available"]);
    expect(
      [...page.querySelectorAll("ins")].map((node) => node.textContent),
    ).toEqual(["offers", "to several agents [2]"]);
    expect(
      within(within(page).getByRole("list", { name: "Citations" }))
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual([
      "[1] Loop notes raw lines 4–9 /sources/loop.md",
      "[2] Browser notes raw lines 1–3 /sources/browser-notes.md Added",
    ]);
    expect(page.textContent).toContain(
      "Not shown here: 2 changed metadata lines.",
    );
  });

  test("marks a title and a description that change", async () => {
    await open(
      "--- wiki/topics/agents.md\n+++ wiki/topics/agents.md\n" +
        "@@ -1,7 +1,7 @@\n ---\n type: Topic\n-title: Agents\n+title: AI agents\n" +
        "-description: Knowledge about agents.\n+description: What agents are.\n" +
        " timestamp: 2026-07-25 12:00:00+00:00\n ---\n # Agents\n",
      ["topics/agents"],
      { "topics/agents": agentsPage },
    );

    const page = await proposedPage();
    expect(within(page).getByRole("heading", { level: 2 }).textContent).toBe(
      "Agents AI agents",
    );
    expect(
      [...page.querySelectorAll("del, ins")].map((node) => node.textContent),
    ).toEqual([
      "Agents",
      "AI agents",
      "Knowledge about agents.",
      "What agents are.",
    ]);
    // The heading still has the old title, so it is not left out as a repetition.
    expect(
      within(page).getByRole("heading", { name: "Agents", level: 3 }),
    ).toBeTruthy();
    expect(page.textContent).toContain(
      "The text of this page does not change. Not shown here: 4 changed metadata lines.",
    );
  });

  test("names the address of everything and lets nothing in a proposal act", async () => {
    const text =
      "Read [the guide](https://example.com/guide 'A hidden title'), [this](javascript:alert(1)) " +
      "and [agents](/topics/agents.md).\n\n" +
      "![A chart](https://example.com/chart.png)\n\n" +
      "<script>alert('bad')</script>\n";
    const lines = text.split("\n").slice(0, -1);
    await open(
      "--- /dev/null\n+++ wiki/topics/links.md\n" +
        `@@ -0,0 +1,${lines.length} @@\n` +
        lines.map((line) => `+${line}\n`).join(""),
      ["topics/links"],
    );

    const page = await proposedPage();
    expect(page.querySelector("a, img, script, iframe, [href], [src]")).toBe(
      null,
    );
    for (const address of [
      "https://example.com/guide “A hidden title”",
      "javascript:alert(1)",
      "/topics/agents.md",
      "https://example.com/chart.png",
      "<script>alert('bad')</script>",
    ])
      expect(page.textContent).toContain(address);
    expect(page.textContent).not.toContain("Not shown here");
  });

  test.each([
    ["does not fit the current text", "---\ntitle: Agents\n---\nOther.\n"],
    ["could not be loaded", undefined],
  ])("shows only the exact diff of a page that %s", async (reason, current) => {
    await open(
      changedTopic,
      ["topics/agents"],
      current === undefined ? {} : { "topics/agents": current },
    );

    expect(await screen.findByText(new RegExp(reason))).toBeTruthy();
    expect(screen.getByTestId("review-diff").textContent).toContain(
      "+A host such as MCP offers tools to several agents [2].",
    );
    expect(screen.queryByRole("article", { name: "Proposed page" })).toBeNull();
    expect(
      (
        screen.getByRole("button", {
          name: "Apply proposal",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false);
  });

  test("lists the files that follow from the pages apart and as a diff", async () => {
    const user = userEvent.setup();
    await open(
      log + newSource + changedTopic,
      ["sources/browser-notes", "topics/agents"],
      { "topics/agents": agentsPage },
    );

    const files = screen.getByRole("region", { name: "Files" });
    await within(files).findByRole("button", { name: /^Agents/ });
    expect(
      within(files)
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual([
      "Browser notesSource, newViewed",
      "AgentsTopic, changed",
      "log.md",
      "Exact diff of all files",
    ]);
    expect(screen.getByText(/1 of 2 pages viewed/)).toBeTruthy();

    await user.click(within(files).getByRole("button", { name: /^Agents/ }));
    expect(await screen.findByText(/2 of 2 pages viewed/)).toBeTruthy();
    expect(screen.getByText("wiki/topics/agents.md")).toBeTruthy();

    await user.click(within(files).getByRole("button", { name: "log.md" }));
    expect(screen.queryByRole("radio", { name: "As a page" })).toBeNull();
    expect(
      screen.getByRole("region", { name: "Unified diff of wiki/log.md" })
        .textContent,
    ).toBe(log);
  });

  test("shows the complete diff of the proposal in one piece", async () => {
    const user = userEvent.setup();
    await open(log + newSource, ["sources/browser-notes"]);

    await user.click(
      screen.getByRole("button", { name: "Exact diff of all files" }),
    );

    expect(
      screen.getByRole("region", { name: "Complete unified diff evidence" })
        .textContent,
    ).toBe(log + newSource);
  });

  test("shows a diff that it cannot split as it is, with the changed paths", async () => {
    const diff = "--- odd\n+++ odd\n@@ -1 +1 @@\n-a\n+b\n";
    await open(diff, ["topics/agents"]);

    expect(screen.getByText(/could not be split into its pages/)).toBeTruthy();
    expect(screen.getByText("topics/agents")).toBeTruthy();
    expect(
      screen.getByRole("region", { name: "Complete unified diff evidence" })
        .textContent,
    ).toBe(diff);
  });

  test("names a changed path that has no lines in the diff", async () => {
    await open(newSource, ["sources/browser-notes", "topics/agents"]);

    expect(screen.getByRole("region", { name: "Files" }).textContent).toContain(
      "No line changes in topics/agents",
    );
  });
});

test.each(["initial", "dialog", "conflict"])(
  "blocks stale Apply on %s and permits discard",
  async (when) => {
    let stale = when === "initial";
    const updated = { ...review, status: "stale" };
    vi.mocked(fetch).mockImplementation(async (path) => {
      if (path === "/api/v1/workspace") return jsonResponse(workspace);
      if (path === "/api/v1/review")
        return jsonResponse(stale ? updated : review);
      if (path === `/api/v1/reviews/${reviewId}/apply`) {
        stale = true;
        return errorResponse("review_stale", "Review is stale");
      }
      throw new Error("Unexpected request");
    });
    const user = userEvent.setup();
    const { queryClient } = renderReview();
    const apply = await screen.findByRole("button", { name: "Apply proposal" });
    if (!stale) {
      await user.click(apply);
      if (when === "dialog")
        queryClient.setQueryData(queryKeys.review, updated);
      else await confirmWith(user, "Apply");
    }
    await screen.findByText(/proposal is stale/i);
    expect(screen.queryByText(/checks found no errors/i)).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect((apply as HTMLButtonElement).disabled).toBe(true);
    await user.click(apply);
    expect(sentDecisions()).toHaveLength(when === "conflict" ? 1 : 0);
    await user.click(screen.getByRole("button", { name: "Discard proposal" }));
    expect(
      screen.getByRole("dialog", { name: "Discard this proposal?" }),
    ).toBeTruthy();
  },
);

test.each([
  ["refresh", "Verify topics/example"],
  ["refresh", "Edit topics/example"],
  ["refresh", "Update lifecycle for topics/example"],
  ["ingestion", "Replace source sources/example"],
])("shows the recorded %s kind separately from %s", async (kind, summary) => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(jsonResponse({ ...review, kind, summary }));
  renderReview();
  await screen.findByText(summary);
  expect(screen.queryByText(/^(Refresh|Ingestion), prepared/)).toBeNull();
  expect(
    screen.getByText("Recorded kind").nextElementSibling?.textContent,
  ).toBe(kind);
});
