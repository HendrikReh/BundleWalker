// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { BundlePage, WebBundleResponse } from "../../api/contracts";
import Explorer from "./Explorer";

function page(id: string, values: Partial<BundlePage> = {}): BundlePage {
  return {
    id,
    type: "Topic",
    title: id.toUpperCase(),
    body: `Text of ${id}.`,
    metadata: "type: Topic",
    digest: "0".repeat(64),
    links: [],
    status: "stable",
    trust: "human-reviewed",
    bound: false,
    freshness: "fresh",
    deadline: "",
    verifications: [],
    current: 1,
    historical: 0,
    sources: ["one"],
    ...values,
  };
}

function link(field: string, target: string, label: string | null = null) {
  const href = `/${target}.md`;
  return { field, target, href, label, start: null, end: null };
}

const bundle: WebBundleResponse = {
  title: "Field notes",
  version: "0.3",
  description: null,
  license: null,
  pages: [
    page("alpha", {
      body: "Alpha has a [guide](/beta.md) and a claim [1].",
      links: [link("body", "beta"), link("citation", "gamma", "1")],
    }),
    page("beta", {
      status: "deprecated",
      links: [link("citation", "beta", "1")],
    }),
    page("gamma", { freshness: "stale", type: "Entity" }),
    page("delta", {
      type: "Synthesis",
      links: [link("citation", "beta", "1")],
    }),
    page("epsilon", {
      status: "draft",
      links: [link("citation", "alpha", "1")],
    }),
  ],
  issues: [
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
};

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(Response.json(bundle))),
  );
});

afterEach(() => vi.unstubAllGlobals());

async function open(address = "/") {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[address]}>
        <Explorer />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await screen.findByRole("heading", { level: 1, name: "Field notes" });
  return userEvent.setup();
}

const listed = () =>
  within(screen.getByRole("complementary", { name: "Concepts" }))
    .queryAllByRole("listitem")
    .map((item) => item.querySelector("strong")?.textContent);
const heading = (name: string) =>
  screen.queryByRole("heading", { level: 2, name });

test("search looks in titles and texts, and Reset shows all again", async () => {
  const user = await open();
  expect(listed()).toEqual(["ALPHA", "BETA", "GAMMA", "DELTA", "EPSILON"]);

  const search = screen.getByRole("searchbox", { name: "Search bundle" });
  await user.type(search, "text of G");
  await waitFor(() => expect(listed()).toEqual(["GAMMA"]));
  expect(heading("GAMMA")).toBeTruthy();

  await user.type(search, "x");
  await waitFor(() => expect(listed()).toEqual([]));
  expect(heading("No matching concepts")).toBeTruthy();

  await user.click(screen.getByRole("button", { name: "Reset" }));
  expect(listed()).toHaveLength(5);
  expect(heading("ALPHA")).toBeTruthy();
});

test("a filter and a selected concept go together", async () => {
  const user = await open("/?concept=delta");
  expect(heading("DELTA")).toBeTruthy();

  await user.selectOptions(screen.getByRole("combobox", { name: "Type" }), [
    "Entity",
  ]);
  expect(listed()).toEqual(["GAMMA"]);
  expect(heading("GAMMA")).toBeTruthy();
});

test("Health counts concepts that cite outdated ones and leads to them", async () => {
  const user = await open();
  await user.click(screen.getByRole("button", { name: "Health" }));

  const priorities = screen
    .getAllByRole("listitem")
    .map((item) => item.textContent)
    .filter((text) => text.includes(" · ") && !text.includes("OKF"));
  expect(priorities.slice(0, 4)).toEqual([
    "Inspect validation findings · GAMMA",
    "Check outdated evidence · ALPHA",
    "Check outdated evidence · DELTA · consider refreshing this Synthesis",
    "Check draft · EPSILON",
  ]);

  // Beta is outdated too, but citing itself does not count.
  await user.click(
    screen.getByRole("button", { name: "Cites stale or deprecated2" }),
  );
  expect(listed()).toEqual(["ALPHA", "DELTA"]);
  expect(heading("ALPHA")).toBeTruthy();
});

test("a finding leads to its concept if there is one", async () => {
  const user = await open();
  await user.click(screen.getByRole("button", { name: "Health" }));
  expect(screen.queryByRole("button", { name: "broken.md" })).toBeNull();

  await user.click(screen.getByRole("button", { name: "gamma.md" }));
  expect(heading("GAMMA")).toBeTruthy();
  expect(screen.getByText("LINK001 · A link leads nowhere.")).toBeTruthy();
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
  expect(screen.getByText(/^Timestamp only\./u)).toBeTruthy();
});
