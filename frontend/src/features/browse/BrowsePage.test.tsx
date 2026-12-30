// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { AppRoutes } from "../../app/routes";
import { queryKeys } from "../../api/queries";
import { MarkdownContent } from "../../components/MarkdownContent";
import { jsonResponse } from "../../test/responses";

const workspaceWithoutReview = {
  display_name: "knowledge",
  config_version: 1,
  concept_counts: { Topic: 1 },
  pending_review: null,
  invalid_documents: 0,
  csrf_token: "csrf-token",
};

const workspaceWithReview = {
  ...workspaceWithoutReview,
  pending_review: {
    review_id: "0123456789abcdef0123456789abcdef",
    kind: "ingestion",
    status: "pending",
    summary: "Prepared notes",
  },
};

const pendingReview = {
  ...workspaceWithReview.pending_review,
  diff:
    "--- /dev/null\n" +
    "+++ wiki/sources/prepared-notes.md\n" +
    "@@ -0,0 +1 @@\n" +
    "+Prepared notes.\n",
  changed_paths: ["sources/prepared-notes"],
  created_at: "2026-07-25T12:00:00Z",
};

const agents = {
  concept_id: "topics/agents",
  type: "Topic",
  title: "Agents",
  description: "Knowledge about agents.",
  tags: ["agents"],
};

const tools = {
  concept_id: "entities/tools",
  type: "Entity",
  title: "Tools",
  description: "Tools support agent workflows.",
  tags: ["tools"],
};

function renderRoutes(initialEntry = "/browse") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...result, queryClient };
}

/** Answer each path with its body, whatever the order of the requests is. */
function serve(responses: Readonly<Record<string, unknown>>) {
  vi.mocked(fetch).mockImplementation((input) => {
    const body = responses[String(input)];
    if (body === undefined) throw new Error(`Unexpected request: ${input}`);
    return Promise.resolve(jsonResponse(body));
  });
}

/** The searches that the server was asked for, in their order. */
function searches(): readonly string[] {
  return vi
    .mocked(fetch)
    .mock.calls.map(([input]) => String(input))
    .filter((address) => address.includes("/library?query="));
}

function concept(
  summary: typeof agents,
  markdown: string,
): typeof agents & { markdown: string; digest: string } {
  return { ...summary, markdown, digest: "a".repeat(64) };
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

test("opens Review first when workspace status contains a pending review", async () => {
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      return Promise.resolve(jsonResponse(workspaceWithReview));
    }
    if (path === "/api/v1/review") {
      return Promise.resolve(jsonResponse(pendingReview));
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  renderRoutes("/");

  await screen.findByRole("heading", { name: "Review proposal" });
  expect(screen.getByText("Prepared notes")).toBeTruthy();
});

test("opens the Library first when workspace has no pending review", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspaceWithoutReview))
    .mockResolvedValueOnce(
      jsonResponse({ items: [agents], next_cursor: null }),
    );

  renderRoutes("/");

  await screen.findByRole("heading", { name: "Library" });
});

test("the navigation leads to every task", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspaceWithoutReview))
    .mockResolvedValueOnce(jsonResponse({ items: [], next_cursor: null }));

  renderRoutes();

  const navigation = await screen.findByRole("navigation", {
    name: "Cockpit",
  });
  expect(
    within(navigation)
      .getAllByRole("link")
      .map((link) => link.getAttribute("href")),
  ).toEqual(["/browse", "/ask", "/health", "/review/unavailable"]);
  expect(
    screen.getByRole("link", { name: "Add source" }).getAttribute("href"),
  ).toBe("/ingest");
});

test("submits a lexical search exactly once", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspaceWithoutReview))
    .mockResolvedValueOnce(jsonResponse({ items: [], next_cursor: null }))
    .mockResolvedValueOnce(
      jsonResponse({ items: [agents], next_cursor: null }),
    );
  const user = userEvent.setup();
  renderRoutes();

  await user.type(
    await screen.findByRole("searchbox", { name: "Search pages" }),
    "agents",
  );
  await user.click(screen.getByRole("button", { name: "Search" }));

  await screen.findByRole("link", { name: "Agents" });
  const searchCalls = vi
    .mocked(fetch)
    .mock.calls.filter(([url]) => String(url).includes("/library?query="));
  expect(searchCalls).toHaveLength(1);
  expect(String(searchCalls[0]?.[0])).toContain("query=agents");
});

test("narrows a search to the chosen type", async () => {
  serve({
    "/api/v1/workspace": {
      ...workspaceWithoutReview,
      concept_counts: { Topic: 1, Entity: 2, Synthesis: 1 },
    },
    "/api/v1/library": { items: [], next_cursor: null },
    "/api/v1/library?query=tools": {
      items: [tools, agents],
      next_cursor: null,
    },
    "/api/v1/library?query=tools&type=Entity": {
      items: [tools],
      next_cursor: null,
    },
    "/api/v1/library?query=tools&type=Topic": {
      items: [agents],
      next_cursor: null,
    },
  });
  const user = userEvent.setup();
  renderRoutes();

  const type = await screen.findByRole("combobox", { name: "Type" });
  expect(
    [...type.querySelectorAll("option")].map((option) => option.textContent),
  ).toEqual(["All types", "Entities (2)", "Syntheses (1)", "Topics (1)"]);

  // Nothing is searched while the words are typed.
  await user.type(
    screen.getByRole("searchbox", { name: "Search pages" }),
    "tools",
  );
  expect(searches()).toEqual([]);

  await user.click(screen.getByRole("button", { name: "Search" }));
  await screen.findByText("2 matches for “tools”");
  await user.selectOptions(type, "Entity");
  await screen.findByText("1 match for “tools” in Entities");
  await user.selectOptions(type, "Topic");
  await screen.findByText("1 match for “tools” in Topics");
  expect(searches()).toEqual([
    "/api/v1/library?query=tools",
    "/api/v1/library?query=tools&type=Entity",
    "/api/v1/library?query=tools&type=Topic",
  ]);
});

test("drops a chosen type that the workspace no longer has", async () => {
  const answers = {
    "/api/v1/workspace": {
      ...workspaceWithoutReview,
      concept_counts: { Entity: 1, Topic: 1 },
    },
    "/api/v1/library": { items: [], next_cursor: null },
    "/api/v1/library?type=Entity": { items: [tools], next_cursor: null },
    "/api/v1/library?query=agents": { items: [], next_cursor: null },
  };
  serve(answers);
  const user = userEvent.setup();
  const { queryClient } = renderRoutes();

  const type = await screen.findByRole("combobox", { name: "Type" });
  await user.selectOptions(type, "Entity");
  expect((type as HTMLSelectElement).value).toBe("Entity");

  serve({ ...answers, "/api/v1/workspace": workspaceWithoutReview });
  await queryClient.refetchQueries({
    queryKey: queryKeys.workspace,
    exact: true,
  });

  await waitFor(() => {
    expect((type as HTMLSelectElement).value).toBe("");
  });
  expect(
    [...type.querySelectorAll("option")].map((option) => option.textContent),
  ).toEqual(["All types", "Topics (1)"]);

  await user.type(
    screen.getByRole("searchbox", { name: "Search pages" }),
    "agents",
  );
  await user.click(screen.getByRole("button", { name: "Search" }));
  await screen.findByText("No pages match “agents”.");
  expect(searches()).toEqual(["/api/v1/library?query=agents"]);
});

test("announces the initial concept page while it is loading", async () => {
  let resolveConcepts!: (response: Response) => void;
  const pendingConcepts = new Promise<Response>((resolve) => {
    resolveConcepts = resolve;
  });
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspaceWithoutReview))
    .mockReturnValueOnce(pendingConcepts);

  renderRoutes();

  await screen.findByRole("heading", { name: "Library" });
  expect(screen.getByRole("status").textContent).toContain("Loading pages");

  resolveConcepts(jsonResponse({ items: [agents], next_cursor: null }));
  await screen.findByRole("link", { name: "Agents" });
});

test("announces a submitted concept search while it is loading", async () => {
  let resolveSearch!: (response: Response) => void;
  const pendingSearch = new Promise<Response>((resolve) => {
    resolveSearch = resolve;
  });
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspaceWithoutReview))
    .mockResolvedValueOnce(jsonResponse({ items: [agents], next_cursor: null }))
    .mockReturnValueOnce(pendingSearch);
  const user = userEvent.setup();
  renderRoutes();

  await user.type(
    await screen.findByRole("searchbox", { name: "Search pages" }),
    "missing",
  );
  await user.click(screen.getByRole("button", { name: "Search" }));

  expect(screen.getByRole("status").textContent).toContain("Searching pages");
  expect(screen.queryByRole("link", { name: "Agents" })).toBeNull();

  resolveSearch(jsonResponse({ items: [], next_cursor: null }));
  await screen.findByText("No pages match “missing”.");
});

test("distinguishes an empty workspace from a search with no matches", async () => {
  const empty = { ...workspaceWithoutReview, concept_counts: {} };
  serve({
    "/api/v1/workspace": empty,
    "/api/v1/library": { items: [], next_cursor: null },
  });
  const { unmount } = renderRoutes();
  await screen.findByText(/^This workspace has no pages yet\./u);
  expect(
    screen
      .getByRole("link", { name: "Add the first source" })
      .getAttribute("href"),
  ).toBe("/ingest");
  expect(screen.queryByRole("searchbox")).toBeNull();
  unmount();

  serve({
    "/api/v1/workspace": workspaceWithoutReview,
    "/api/v1/library": { items: [agents], next_cursor: null },
    "/api/v1/library?query=robots": { items: [], next_cursor: null },
  });
  const user = userEvent.setup();
  renderRoutes();
  await user.type(
    await screen.findByRole("searchbox", { name: "Search pages" }),
    "robots",
  );
  await user.click(screen.getByRole("button", { name: "Search" }));

  await screen.findByText("No pages match “robots”.");
  expect(screen.queryByText(/no pages yet/u)).toBeNull();
});

test("appends later concept pages without duplicate entries", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspaceWithoutReview))
    .mockResolvedValueOnce(
      jsonResponse({ items: [agents], next_cursor: "opaque-cursor" }),
    )
    .mockResolvedValueOnce(
      jsonResponse({ items: [agents, tools], next_cursor: null }),
    );
  const user = userEvent.setup();
  renderRoutes();

  await screen.findByRole("link", { name: "Agents" });
  await user.click(screen.getByRole("button", { name: "Load more" }));

  await screen.findByRole("link", { name: "Tools" });
  expect(screen.getAllByRole("link", { name: "Agents" })).toHaveLength(1);
});

test("opens a hierarchical concept beside the list", async () => {
  serve({
    "/api/v1/workspace": workspaceWithoutReview,
    "/api/v1/library": { items: [tools, agents], next_cursor: null },
    "/api/v1/concepts/topics/agents": concept(
      agents,
      "# Agents\n\nAgents can use tools.",
    ),
  });

  renderRoutes("/browse/topics/agents");

  await screen.findByRole("heading", { name: "Agents", level: 1 });
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  const list = screen.getByRole("navigation", { name: "Pages" });
  const open = await within(list).findByRole("link", { name: "Agents" });
  expect(open.getAttribute("aria-current")).toBe("page");
  expect(
    within(list)
      .getByRole("link", { name: "Tools" })
      .hasAttribute("aria-current"),
  ).toBe(false);
  expect(
    screen.getByRole("link", { name: "All pages" }).getAttribute("href"),
  ).toBe("/browse");
});

test("groups the concepts by type in the order in which they come", async () => {
  serve({
    "/api/v1/workspace": workspaceWithoutReview,
    "/api/v1/library": {
      items: [
        tools,
        { ...tools, concept_id: "recipes/bread", type: "Recipe" },
        agents,
      ],
      next_cursor: null,
    },
  });

  renderRoutes();

  const list = await screen.findByRole("navigation", { name: "Pages" });
  await within(list).findByRole("link", { name: "Agents" });
  expect(
    within(list)
      .getAllByRole("heading", { level: 2 })
      .map((heading) => heading.textContent),
  ).toEqual(["Entities", "Recipe", "Topics"]);
});

test("keeps a search and its order while its results are read", async () => {
  serve({
    "/api/v1/workspace": workspaceWithoutReview,
    "/api/v1/library": { items: [tools, agents], next_cursor: null },
    "/api/v1/library?query=agent": {
      items: [agents, tools],
      next_cursor: null,
    },
    "/api/v1/concepts/topics/agents": concept(agents, "Text.\n"),
    "/api/v1/concepts/entities/tools": concept(tools, "Text.\n"),
  });
  const user = userEvent.setup();
  renderRoutes();

  await user.type(
    await screen.findByRole("searchbox", { name: "Search pages" }),
    "agent",
  );
  await user.click(screen.getByRole("button", { name: "Search" }));
  await screen.findByText("2 matches for “agent”");

  for (const title of ["Agents", "Tools"]) {
    await user.click(screen.getByRole("link", { name: title }));
    await screen.findByRole("heading", { name: title, level: 1 });
    expect(screen.getByText("2 matches for “agent”")).toBeTruthy();
  }
  const list = screen.getByRole("navigation", { name: "Pages" });
  expect(within(list).queryByRole("heading", { level: 2 })).toBeNull();
  expect(
    within(list)
      .getAllByRole("listitem")
      .map((item) => item.textContent),
  ).toEqual([
    "AgentsTopic. Knowledge about agents.",
    "ToolsEntity. Tools support agent workflows.",
  ]);
});

test("puts the citations beside the text and leads each marker to its own", async () => {
  serve({
    "/api/v1/workspace": workspaceWithoutReview,
    "/api/v1/library": { items: [], next_cursor: null },
    "/api/v1/concepts/topics/agents": concept(
      agents,
      "# Agents\n\nAgents use [Tools](/entities/tools.md) [1], see `x[1]` and " +
        "[tools](/entities/tools.md) [3].\n\n# Citations\n\n" +
        "[1] [Loop notes](/sources/5c21-notes.md) — raw lines 4–9\n" +
        "[2] [Frameworks](/syntheses/frameworks.md)\n",
    ),
  });

  const { container } = renderRoutes("/browse/topics/agents");
  await screen.findByRole("heading", { name: "Agents", level: 1 });

  expect(container.querySelector(".markdown-content")?.textContent.trim()).toBe(
    "Agents use Tools [1], see x[1] and tools [3].",
  );
  expect(
    screen.getByRole("link", { name: "Citation 1" }).getAttribute("href"),
  ).toBe("#citation-1");
  expect(screen.queryByRole("link", { name: "Citation 3" })).toBeNull();

  const margin = screen.getByRole("complementary", { name: "About this page" });
  const first = container.querySelector("#citation-1");
  expect(margin.contains(first)).toBe(true);
  expect(first?.textContent).toBe("1Loop notesraw lines 4–9");
  expect(
    within(margin)
      .getAllByRole("link")
      .map((link) => [link.textContent, link.getAttribute("href")]),
  ).toEqual([
    ["Loop notes", "/browse/sources/5c21-notes"],
    ["Frameworks", "/browse/syntheses/frameworks"],
    ["Tools", "/browse/entities/tools"],
  ]);
});

test("leaves a citation section of another form in the text", async () => {
  serve({
    "/api/v1/workspace": workspaceWithoutReview,
    "/api/v1/library": { items: [], next_cursor: null },
    "/api/v1/concepts/topics/agents": concept(
      agents,
      "A claim [1].\n\n# Citations\n\n[1] [Notes](/sources/a.md)\n[2] A book.\n",
    ),
  });

  const { container } = renderRoutes("/browse/topics/agents");
  await screen.findByRole("heading", { name: "Agents", level: 1 });

  expect(
    within(
      container.querySelector(".markdown-content") as HTMLElement,
    ).getByRole("heading", { name: "Citations" }),
  ).toBeTruthy();
  expect(container.textContent).toContain("[2] A book.");
  expect(container.querySelector("#citation-1")).toBeNull();
});

test("shows the metadata of a concept apart from its text", async () => {
  const metadata =
    "type: Synthesis\ntitle: What the notes say\ntags:\n- synthesis\n- notes\n" +
    "sources:\n- id: '1'\n  resource: /sources/notes.md";
  serve({
    "/api/v1/workspace": workspaceWithoutReview,
    "/api/v1/library": { items: [], next_cursor: null },
    "/api/v1/concepts/syntheses/what-the-notes-say": {
      concept_id: "syntheses/what-the-notes-say",
      type: "Synthesis",
      title: "What the notes say",
      description: "A saved answer.",
      tags: ["synthesis", "notes"],
      markdown: `---\n${metadata}\n---\nThe notes have two lines [1].\n`,
      digest: "a".repeat(64),
    },
  });

  const { container } = renderRoutes("/browse/syntheses/what-the-notes-say");

  await screen.findByRole("heading", { name: "What the notes say", level: 1 });
  expect(screen.getByText("A saved answer.")).toBeTruthy();
  expect(
    within(screen.getByRole("list", { name: "Tags" }))
      .getAllByRole("listitem")
      .map((tag) => tag.textContent),
  ).toEqual(["synthesis", "notes"]);
  expect(container.querySelector(".markdown-content")?.textContent.trim()).toBe(
    "The notes have two lines [1].",
  );
  const details = screen.getByText("Metadata").closest("details");
  expect(details?.open).toBe(false);
  expect(details?.querySelector("pre")?.textContent).toBe(metadata);
});

test("closes the metadata again on the next concept", async () => {
  serve({
    "/api/v1/workspace": workspaceWithoutReview,
    "/api/v1/library": { items: [], next_cursor: null },
    "/api/v1/concepts/topics/agents": concept(
      agents,
      "---\ntitle: Agents\n---\n[Tools](/entities/tools.md)\n",
    ),
    "/api/v1/concepts/entities/tools": concept(
      tools,
      "---\ntitle: Tools\n---\n[Agents](/topics/agents.md)\n",
    ),
  });
  const user = userEvent.setup();
  const { container } = renderRoutes("/browse/topics/agents");

  // The way back leads to a concept that is shown at once, because it is known already.
  for (const next of ["Tools", "Agents"]) {
    await user.click(await screen.findByText("Metadata"));
    expect(container.querySelector("details")?.open).toBe(true);
    const text = container.querySelector<HTMLElement>(".markdown-content");
    if (text === null) throw new Error("the concept has no text");
    await user.click(within(text).getByRole("link", { name: next }));
    await screen.findByRole("heading", { name: next, level: 1 });
    expect(container.querySelector("details")?.open).toBe(false);
  }
});

test("leaves out what a concept does not say about itself", async () => {
  serve({
    "/api/v1/workspace": workspaceWithoutReview,
    "/api/v1/library": { items: [], next_cursor: null },
    "/api/v1/concepts/topics/agents": concept(
      { ...agents, description: "", tags: [] },
      "# Agents\n\nAgents can use tools.",
    ),
  });

  const { container } = renderRoutes("/browse/topics/agents");

  await screen.findByRole("heading", { name: "Agents", level: 1 });
  expect(container.querySelector("article p:empty")).toBeNull();
  expect(screen.queryByRole("list", { name: "Tags" })).toBeNull();
  expect(container.querySelector("details")).toBeNull();
  const margin = screen.getByRole("complementary", { name: "About this page" });
  expect(
    within(margin)
      .getAllByRole("heading")
      .map((heading) => heading.textContent),
  ).toEqual(["File"]);
});

describe("MarkdownContent", () => {
  test("does not execute raw HTML or executable links", () => {
    render(
      <MarkdownContent
        markdown={
          "Before <script>alert('bad')</script> after\n\n[unsafe](javascript:alert('bad'))"
        }
      />,
    );

    expect(document.querySelector("script")).toBeNull();
    expect(document.body.textContent).toContain(
      "<script>alert('bad')</script>",
    );
    expect(screen.queryByRole("link", { name: "unsafe" })).toBeNull();
  });

  test("marks external links with safe browser relationship attributes", () => {
    render(
      <MarkdownContent markdown="[BundleWalker](https://example.com/docs)" />,
    );

    const link = screen.getByRole("link", { name: "BundleWalker (external)" });
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  });

  test("marks protocol-relative links as external instead of local", () => {
    render(<MarkdownContent markdown="[Outside](//evil.example/docs)" />);

    const link = screen.getByRole("link", { name: "Outside (external)" });
    expect(link.getAttribute("href")).toBe("//evil.example/docs");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  });

  test.each([
    ["/topics/agent%20systems.md", "/browse/topics/agent%20systems"],
    ["entities/index.md#tools", "/browse/entities/index#tools"],
  ])(
    "opens OKF concept reference %s through the client concept route",
    async (reference, expectedRoute) => {
      const user = userEvent.setup();
      render(
        <MemoryRouter initialEntries={["/browse"]}>
          <MarkdownContent markdown={`[Concept](${reference})`} />
          <Routes>
            <Route path="*" element={<LocationProbe />} />
          </Routes>
        </MemoryRouter>,
      );

      const link = screen.getByRole("link", { name: "Concept" });
      expect(link.getAttribute("href")).toBe(expectedRoute);
      await user.click(link);
      expect(screen.getByTestId("current-location").textContent).toBe(
        expectedRoute,
      );
    },
  );

  test("rejects traversal-shaped concept references", () => {
    render(
      <MarkdownContent
        markdown={
          "[parent](../topics/agents.md) [encoded](/topics/%2e%2e/agents.md)"
        }
      />,
    );

    expect(screen.queryByRole("link", { name: "parent" })).toBeNull();
    expect(screen.queryByRole("link", { name: "encoded" })).toBeNull();
  });

  test("preserves safe non-concept local links and their text", () => {
    render(
      <MarkdownContent markdown="[Guide](guide.pdf) [Docs](/documentation)" />,
    );

    expect(
      screen.getByRole("link", { name: "Guide" }).getAttribute("href"),
    ).toBe("guide.pdf");
    expect(
      screen.getByRole("link", { name: "Docs" }).getAttribute("href"),
    ).toBe("/documentation");
  });
});

function LocationProbe() {
  const location = useLocation();
  return (
    <output data-testid="current-location">
      {location.pathname}
      {location.search}
      {location.hash}
    </output>
  );
}

test("renders a bounded request error instead of raw response text", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspaceWithoutReview))
    .mockResolvedValueOnce(
      new Response("<html>private traceback /private/workspace</html>", {
        status: 500,
      }),
    );

  renderRoutes();

  await waitFor(() => {
    expect(screen.getByRole("alert").textContent).toContain("Request failed");
  });
  expect(document.body.textContent).not.toContain("private traceback");
  expect(document.body.textContent).not.toContain("/private/workspace");
});

test("uses a matching relationship digest for relative links and keeps footnotes", async () => {
  serve({
    "/api/v1/workspace": workspaceWithoutReview,
    "/api/v1/library": { items: [], next_cursor: null },
    "/api/v1/concepts/topics/agents": concept(
      agents,
      "[Related](../entities/tools.md#api) [^p]\n\n[^p]: Note.",
    ),
    "/api/v1/relationships/topics/agents": {
      digest: "a".repeat(64),
      items: [
        {
          field: "body",
          href: "../entities/tools.md#api",
          fragment: "api",
          target: "entities/tools",
          title: "Tools",
          label: null,
          start: null,
          end: null,
        },
      ],
    },
  });
  const { container } = renderRoutes("/browse/topics/agents");
  await waitFor(() =>
    expect(
      container.querySelector(".markdown-content a")?.getAttribute("href"),
    ).toBe("/browse/entities/tools#api"),
  );
  expect(container.querySelector(".footnotes")?.textContent).toContain("Note.");
});

test("opens Library before deferred inventory and loads exact counts later", async () => {
  let finish!: (response: Response) => void;
  const full = new Promise<Response>((resolve) => {
    finish = resolve;
  });
  vi.mocked(fetch).mockImplementation((input, init) => {
    if (input === "/api/v1/workspace") {
      if (new Headers(init?.headers).get("Prefer") === "return=minimal")
        return Promise.resolve(
          jsonResponse({
            display_name: "knowledge",
            config_version: 1,
            pending_review: null,
            csrf_token: "csrf-token",
            inventory: "deferred",
          }),
        );
      return full;
    }
    return Promise.resolve(
      jsonResponse({ items: [agents], next_cursor: null }),
    );
  });
  renderRoutes("/");
  await screen.findByRole("link", { name: "Agents" });
  expect(screen.queryByText(/0 pages/)).toBeNull();
  expect(screen.getByRole("combobox", { name: "Type" })).toHaveProperty(
    "disabled",
    true,
  );
  finish(jsonResponse(workspaceWithoutReview));
  await screen.findByRole("list", { name: "Pages by type" });
  expect(screen.getByRole("combobox", { name: "Type" })).toHaveProperty(
    "disabled",
    false,
  );
});
