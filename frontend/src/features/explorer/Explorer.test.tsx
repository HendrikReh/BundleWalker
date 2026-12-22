// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { apiClient } from "../../api/queries";
import { bundleLink, bundleOf, bundlePage } from "../../test/bundle";
import fixtures from "../../test/fixtures/contracts.json";
import Explorer from "./Explorer";

const bundle = bundleOf(
  [
    bundlePage("alpha", {
      body: "Alpha has a [guide](/beta.md) and a claim [1].",
      links: [bundleLink("body", "beta"), bundleLink("citation", "gamma", "1")],
    }),
    bundlePage("beta", {
      status: "deprecated",
      links: [bundleLink("citation", "beta", "1")],
    }),
    bundlePage("gamma", { freshness: "stale", type: "Entity" }),
    bundlePage("delta", {
      type: "Synthesis",
      links: [bundleLink("citation", "beta", "1")],
    }),
    bundlePage("epsilon", {
      status: "draft",
      links: [bundleLink("citation", "alpha", "1")],
    }),
  ],
  [
    {
      code: "LINK001",
      severity: "warning",
      path: "gamma.md",
      message: "A link leads nowhere.",
    },
    {
      code: "OKF001",
      severity: "error",
      path: "broken.md",
      message: "Not a concept.",
    },
  ],
);

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: unknown) =>
      Promise.resolve(
        Response.json(
          input === "/api/v1/bookmarks" ? fixtures.bookmarks : bundle,
        ),
      ),
    ),
  );
});

afterEach(() => vi.unstubAllGlobals());

async function open() {
  const user = userEvent.setup();
  // The workspace manager, which opens the reader, has read its list before.
  await apiClient.bookmarks();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Explorer onClose={() => undefined} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await user.type(
    screen.getByRole("textbox", { name: "Bundle folder" }),
    "/notes",
  );
  await user.click(screen.getByRole("button", { name: "Read folder" }));
  await screen.findByRole("heading", { level: 1, name: "Field notes" });
  return user;
}

const listed = () =>
  within(screen.getByRole("complementary", { name: "Pages" }))
    .queryAllByRole("listitem")
    .map((item) => item.querySelector("strong")?.textContent);
const heading = (name: string) =>
  screen.queryByRole("heading", { level: 2, name });

test("reads the chosen folder and offers no change to it", async () => {
  await open();
  const [address, init] = vi.mocked(fetch).mock.calls[1] ?? [];
  expect(address).toBe("/api/v1/bookmarks/explore");
  expect(JSON.parse(String(init?.body))).toEqual({ path: "/notes" });

  expect(screen.getByText(/Read-only folder/u)).toBeTruthy();
  for (const name of ["Verify", "Edit", "Status and review date"])
    expect(screen.queryByRole("button", { name })).toBeNull();
});

test("search looks in titles and texts, and all pages can be shown again", async () => {
  const user = await open();
  expect(listed()).toEqual(["ALPHA", "BETA", "GAMMA", "DELTA", "EPSILON"]);

  const search = screen.getByRole("searchbox", { name: "Search pages" });
  await user.type(search, "text of G");
  await waitFor(() => expect(listed()).toEqual(["GAMMA"]));
  expect(heading("GAMMA")).toBeTruthy();

  await user.type(search, "x");
  await waitFor(() => expect(listed()).toEqual([]));
  expect(heading("No matching pages")).toBeTruthy();

  await user.click(screen.getByRole("button", { name: "Show all pages" }));
  expect(listed()).toHaveLength(5);
  expect(heading("ALPHA")).toBeTruthy();
});

test("a filter and a selected page go together", async () => {
  const user = await open();
  await user.click(screen.getByRole("button", { name: /DELTA/u }));
  expect(heading("DELTA")).toBeTruthy();

  await user.selectOptions(screen.getByRole("combobox", { name: "Type" }), [
    "Entity",
  ]);
  expect(listed()).toEqual(["GAMMA"]);
  expect(heading("GAMMA")).toBeTruthy();
});

test("Health counts pages that cite outdated ones and leads to them", async () => {
  const user = await open();
  await user.click(screen.getByRole("button", { name: "Health" }));

  // The most pressing comes first. Beta is outdated too, but citing itself does not count.
  const upkeep = screen.getByRole("region", { name: "Upkeep" });
  expect(
    within(upkeep)
      .getAllByRole("button")
      .map((button) => button.textContent),
  ).toEqual([
    "2 pages cite an overdue or retired page",
    "1 page is past its review date",
    "1 page is a draft",
    "1 page is retired",
  ]);

  await user.click(
    screen.getByRole("button", {
      name: "2 pages cite an overdue or retired page",
    }),
  );
  expect(listed()).toEqual(["ALPHA", "DELTA"]);
  expect(heading("ALPHA")).toBeTruthy();
});

test("a problem leads to its page if there is one", async () => {
  const user = await open();
  await user.click(screen.getByRole("button", { name: "Health" }));
  const problems = screen.getByRole("region", { name: "Problems" });
  expect(problems.textContent).toContain("broken.md");
  expect(screen.queryByRole("button", { name: "broken.md" })).toBeNull();

  await user.click(within(problems).getByRole("button", { name: "GAMMA" }));
  expect(heading("GAMMA")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Evidence" }));
  expect(screen.getByText("A link leads nowhere. (LINK001)")).toBeTruthy();
});

test("the text opens links and evidence, and Evidence shows the checks", async () => {
  const user = await open();
  await user.click(screen.getByRole("button", { name: "Trace citation 1" }));
  expect(screen.getByRole("heading", { name: "Citation 1" })).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Close evidence" }));
  expect(screen.queryByRole("heading", { name: "Citation 1" })).toBeNull();

  await user.click(screen.getByRole("button", { name: "guide" }));
  expect(heading("BETA")).toBeTruthy();

  await user.click(screen.getByRole("button", { name: "Evidence" }));
  expect(heading("BETA")).toBeTruthy();
  expect(
    screen.getByText(/^There is a check with a time only\./u),
  ).toBeTruthy();
});
