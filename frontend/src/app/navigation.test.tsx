// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { bundleOf, bundlePage } from "../test/bundle";
import { renderCockpit, serve } from "../test/cockpit";

const agents = {
  concept_id: "topics/agents",
  type: "Topic",
  title: "Agents",
  description: "",
  tags: [],
};

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  serve({
    "/api/v1/library": { items: [agents], next_cursor: null },
    "/api/v1/concepts/topics/agents": {
      ...agents,
      markdown: "# Agents\n\nUse tools.\n",
      digest: "a".repeat(64),
    },
    "/api/v1/explorer": bundleOf([bundlePage("topics/agents")]),
    "/api/v1/health": {
      findings: [],
      deterministic_has_errors: false,
      total: 1,
      checked: 0,
      counts: {},
      titles: {},
      severities: {},
      next_cursor: null,
    },
  });
});

afterEach(() => vi.unstubAllGlobals());

test("the menu names four places, and adding a source stands beside it", async () => {
  renderCockpit();

  const menu = await screen.findByRole("navigation", { name: "Cockpit" });
  expect(
    within(menu)
      .getAllByRole("link")
      .map((link) => [link.textContent, link.getAttribute("href")]),
  ).toEqual([
    ["Library", "/browse"],
    ["Ask", "/ask"],
    ["Health", "/health"],
    ["Review", "/review/unavailable"],
  ]);
  expect(
    screen.getByRole("link", { name: "Add source" }).getAttribute("href"),
  ).toBe("/ingest");
  expect(
    screen.getByRole("link", { name: "BundleWalker" }).getAttribute("href"),
  ).toBe("/browse");
});

test.each([
  ["/lint", "/health", "Health"],
  ["/explore", "/browse", "Library"],
  ["/explore?concept=topics%2Fagents", "/browse/topics/agents", "Agents"],
  [
    "/explore?mode=evidence&concept=topics%2Fagents",
    "/browse/topics/agents?view=evidence",
    "Agents",
  ],
])("%s of earlier releases leads to %s", async (old, address, heading) => {
  renderCockpit(old);

  await screen.findByRole("heading", { level: 1, name: heading });
  expect(screen.getByTestId("address").textContent).toBe(address);
});
