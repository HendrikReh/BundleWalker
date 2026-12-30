// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import AxeBuilder from "@axe-core/playwright";

import { chooseModel, expect, smokeState, test } from "./fixtures";

test("exchanges the bootstrap secret and opens the Library", async ({
  authenticatedBrowser,
  page,
}) => {
  const redirected = new URL(authenticatedBrowser.redirectedUrl);
  expect(redirected.pathname).toBe("/browse");
  expect(redirected.search).toBe("");
  await expect(
    page.getByRole("heading", { name: "Library", level: 1 }),
  ).toBeFocused();
  await expect(page.getByRole("link", { name: "Agents" })).toBeVisible();
  const firstResults = await page.evaluate(() => ({
    elapsedMs: Math.round(performance.now()),
    apiBytes: performance
      .getEntriesByType("resource")
      .filter((entry) => new URL(entry.name).pathname.startsWith("/api/"))
      .reduce(
        (sum, entry) =>
          sum + (entry as PerformanceResourceTiming).encodedBodySize,
        0,
      ),
  }));
  expect(firstResults.apiBytes).toBeGreaterThan(0);
  console.log("Library first results", firstResults);

  const skipLink = page.getByRole("link", { name: "Skip to main content" });
  await skipLink.focus();
  await expect
    .poll(() =>
      skipLink.evaluate(
        (element) => getComputedStyle(element).outlineStyle !== "none",
      ),
    )
    .toBe(true);
  await skipLink.click();
  await expect(page.getByRole("main")).toBeFocused();

  await page.emulateMedia({ reducedMotion: "reduce" });
  const reducedDuration = await skipLink.evaluate((element) =>
    Number.parseFloat(getComputedStyle(element).transitionDuration),
  );
  expect(reducedDuration).toBeLessThanOrEqual(0.00001);

  const scan = await new AxeBuilder({ page }).analyze();
  expect(
    scan.violations.filter(
      ({ impact }) => impact === "serious" || impact === "critical",
    ),
  ).toEqual([]);
});

test("tells about the running program and returns to the page", async ({
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 640 });
  const about = page.getByRole("button", { name: "About BundleWalker" });
  await about.click();
  const dialog = page.getByRole("dialog", { name: "About BundleWalker" });
  await expect(dialog.getByText("Copyright © 2026 Hendrik Reh")).toBeVisible();
  await expect(dialog.getByText("Workspace format")).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(320);
  const scan = await new AxeBuilder({ page }).analyze();
  expect(
    scan.violations.filter(
      ({ impact }) => impact === "serious" || impact === "critical",
    ),
  ).toEqual([]);

  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(about).toBeFocused();

  // The list of workspaces beside the button stays inside the page.
  await page.getByRole("button", { name: /^Workspace/ }).click();
  const list = page.getByRole("link", { name: "Manage workspaces" });
  await expect(list).toBeVisible();
  const left = await list.evaluate((link) => link.getBoundingClientRect().left);
  expect(left).toBeGreaterThanOrEqual(0);
});

test("focuses and titles a route-level error", async ({ page }) => {
  await page.goto("/browse/topics/missing");

  // A failure is shown at once: with silent retries this took seven seconds.
  await expect(
    page.getByRole("heading", { name: "Page unavailable", level: 1 }),
  ).toBeFocused();
  await expect(page).toHaveTitle("Page unavailable · BundleWalker");
  await expect(page.getByRole("alert")).toContainText("concept does not exist");
});

test("searches and reads one hierarchical concept", async ({ page }) => {
  await page.getByRole("searchbox", { name: "Search pages" }).fill("agents");
  await page.getByRole("button", { name: "Search" }).click();
  await page.getByRole("link", { name: "Agents" }).click();

  await expect(
    page.getByRole("heading", { name: "Agents", level: 1 }),
  ).toBeFocused();
  await expect(page.getByText("Agents can use tools.")).toBeVisible();

  // What the file says about the page comes on request, and not as a part of the text.
  const metadata = page.getByText("type: Topic");
  await expect(metadata).toBeHidden();
  await page.getByText("Metadata", { exact: true }).click();
  await expect(metadata).toBeVisible();
  const scan = await new AxeBuilder({ page }).analyze();
  expect(
    scan.violations.filter(
      ({ impact }) => impact === "serious" || impact === "critical",
    ),
  ).toEqual([]);
});

test("reads a concept beside the list and follows a claim to its citation", async ({
  page,
}) => {
  await page
    .getByRole("link", { name: "Agent Framework", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Agent Framework", level: 1 }),
  ).toBeFocused();

  const list = page.getByRole("navigation", { name: "Pages" });
  await expect(
    list.getByRole("link", { name: "Agent Framework", exact: true }),
  ).toHaveAttribute("aria-current", "page");
  await page.getByRole("link", { name: "Citation 1" }).click();
  const citation = page.locator("#citation-1");
  await expect(citation).toBeInViewport();
  expect(await citation.evaluate((element) => element.matches(":target"))).toBe(
    true,
  );
  await expect(
    page.getByRole("heading", { name: "Agent Framework", level: 1 }),
  ).toBeVisible();

  await citation.getByRole("link", { name: "Agents" }).click();
  await expect(
    page.getByRole("heading", { name: "Agents", level: 1 }),
  ).toBeFocused();
  await expect(list.getByRole("link", { name: "Agents" })).toBeVisible();
});

test("shows the list or the concept in a narrow viewport", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const list = page.getByRole("navigation", { name: "Pages" });
  await list.getByRole("link", { name: "Agents" }).click();

  await expect(
    page.getByRole("heading", { name: "Agents", level: 1 }),
  ).toBeFocused();
  await expect(list).toBeHidden();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);

  await page.getByRole("link", { name: "All pages" }).click();
  await expect(page.getByRole("heading", { name: "Library" })).toBeFocused();
  await expect(list.getByRole("link", { name: "Agents" })).toBeVisible();
});

test("keeps reading when the browser reports that the network is gone", async ({
  page,
}) => {
  await expect(page.getByRole("link", { name: "Agents" })).toBeVisible();
  // What a browser tells a page when the network drops. The server is on this machine.
  await page.evaluate(() => window.dispatchEvent(new Event("offline")));

  await page.getByRole("link", { name: "Agents" }).click();

  await expect(page.getByText("Agents can use tools.")).toBeVisible();
});

test("asks and checks the wiki without provider credentials", async ({
  page,
}) => {
  await page.getByRole("link", { name: "Ask", exact: true }).click();
  await page
    .getByRole("textbox", { name: "Question" })
    .fill("What do agents use?");
  await chooseModel(page);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("Answer ready");
  await expect(page.getByText("Agents can use tools")).toBeVisible();

  await page.getByRole("link", { name: "Health", exact: true }).click();
  await expect(
    page.getByText("Warning", { exact: true }).first(),
  ).toBeVisible();
  await expect(page.getByText(/pages are checked by a person/)).toBeVisible();
  const scan = await new AxeBuilder({ page }).analyze();
  expect(
    scan.violations.filter(
      ({ impact }) => impact === "serious" || impact === "critical",
    ),
  ).toEqual([]);
});

test("keeps browsing and points to Health when a wiki file is invalid", async ({
  page,
}) => {
  const broken = join(smokeState.workspace, "wiki", "topics", "broken.md");
  writeFileSync(broken, "---\ntype: [\n---\n", "utf8");
  try {
    await page.reload();
    const header = page.getByRole("banner", { name: "Workspace" });
    await expect(header.getByRole("status")).toContainText(
      "1 wiki file cannot be read as a page and is left out.",
    );
    await expect(page.getByRole("link", { name: "Agents" })).toBeVisible();

    const scan = await new AxeBuilder({ page }).analyze();
    expect(
      scan.violations.filter(
        ({ impact }) => impact === "serious" || impact === "critical",
      ),
    ).toEqual([]);

    await header.getByRole("link", { name: "See it in Health" }).click();
    await expect(page.getByText("topics/broken.md").first()).toBeVisible();
  } finally {
    rmSync(broken, { force: true });
  }
});

test("follows a relative link and shows the current successor", async ({
  page,
}) => {
  const root = join(smokeState.workspace, "wiki");
  const old = join(root, "topics", "earlier.md");
  const notes = join(root, "README.md");
  try {
    writeFileSync(notes, "Local observations\n");
    writeFileSync(
      old,
      "---\ntype: Topic\ntitle: Earlier\nstatus: deprecated\nsuperseded_by: ./agents.md\n---\n[Related](../entities/tools.md#api)\n",
    );
    await page.goto("/browse/topics/earlier");
    await expect(
      page.locator(".markdown-content").getByRole("link", { name: "Related" }),
    ).toHaveAttribute("href", "/browse/entities/tools#api");
    await page
      .getByRole("list", { name: "State of this page" })
      .getByRole("link", { name: "topics/agents" })
      .click();
    await expect(
      page.getByRole("heading", { name: "Agents", level: 1 }),
    ).toBeVisible();
  } finally {
    rmSync(old, { force: true });
    rmSync(notes, { force: true });
  }
});

test("hides evidence for a newer revision until the page is reloaded", async ({
  page,
}) => {
  const path = join(smokeState.workspace, "wiki", "topics", "newer.md");
  const recordedCheck = page.getByText(/check with a time only/);
  try {
    writeFileSync(
      path,
      "---\ntype: Topic\ntitle: Earlier revision\n---\nEarlier text\n",
    );
    await page.goto("/browse/topics/newer");
    await expect(
      page.getByRole("heading", { name: "Earlier revision" }),
    ).toBeVisible();
    writeFileSync(
      path,
      "---\ntype: Topic\ntitle: Later revision\nverified: {by: 'human:reader', at: 2026-01-02T00:00:00Z}\n---\nNew text\n",
    );
    await page.getByRole("link", { name: "Evidence", exact: true }).click();
    await expect(
      page.getByText(
        "This page has changed since you opened it. Reload to continue.",
      ),
    ).toBeVisible();
    await expect(recordedCheck).toHaveCount(0);
    await page.reload();
    await expect(
      page.getByRole("heading", { name: "Later revision" }),
    ).toBeVisible();
    await expect(recordedCheck).toBeVisible();
  } finally {
    rmSync(path, { force: true });
  }
});

test("narrows the list by type and by state, and goes back to all pages", async ({
  page,
}) => {
  const list = page.getByRole("navigation", { name: "Pages" });
  await expect(list.getByRole("link", { name: "Agents" })).toBeVisible();
  await list.getByRole("combobox", { name: "Type" }).selectOption("Synthesis");
  await expect(list.getByRole("link", { name: "Agents" })).toHaveCount(0);
  await expect(
    list.getByRole("link", { name: "Agent Framework", exact: true }),
  ).toBeVisible();

  await list.getByRole("button", { name: "More filters" }).click();
  await list
    .getByRole("combobox", { name: "Checked" })
    .selectOption({ label: "Checked by a person" });
  await expect(list.getByText("No pages match these filters.")).toBeVisible();
  await list.getByRole("button", { name: "Show all pages" }).click();
  await expect(list.getByRole("link", { name: "Agents" })).toBeVisible();
});

test("keeps the addresses of earlier versions working", async ({ page }) => {
  await page.goto("/lint");
  await expect(page).toHaveURL("/health");
  await page.goto("/explore");
  await expect(page).toHaveURL("/browse");
  await page.goto("/explore?concept=topics%2Fagents&mode=evidence");
  await expect(page).toHaveURL("/browse/topics/agents?view=evidence");
  await expect(
    page.getByRole("heading", { name: "What this page rests on" }),
  ).toBeVisible();
});
