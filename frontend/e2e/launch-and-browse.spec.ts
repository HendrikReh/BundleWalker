// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import AxeBuilder from "@axe-core/playwright";

import { expect, smokeState, test } from "./fixtures";

test("exchanges the bootstrap secret and opens a clean Browse workbench", async ({
  authenticatedBrowser,
  page,
}) => {
  const redirected = new URL(authenticatedBrowser.redirectedUrl);
  expect(redirected.pathname).toBe("/browse");
  expect(redirected.search).toBe("");
  await expect(
    page.getByRole("heading", { name: "Browse concepts", level: 1 }),
  ).toBeFocused();
  await expect(page.getByRole("link", { name: "Agents" })).toBeVisible();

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

test("focuses and titles a route-level error", async ({ page }) => {
  await page.goto("/browse/topics/missing");

  // A failure is shown at once: with silent retries this took seven seconds.
  await expect(
    page.getByRole("heading", { name: "Concept unavailable", level: 1 }),
  ).toBeFocused();
  await expect(page).toHaveTitle("Concept unavailable · BundleWalker");
  await expect(page.getByRole("alert")).toContainText("concept does not exist");
});

test("searches and reads one hierarchical concept", async ({ page }) => {
  await page.getByRole("searchbox", { name: "Search concepts" }).fill("agents");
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

  const list = page.getByRole("navigation", { name: "Concepts" });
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
  const list = page.getByRole("navigation", { name: "Concepts" });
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

  await page.getByRole("link", { name: "All concepts" }).click();
  await expect(
    page.getByRole("heading", { name: "Browse concepts" }),
  ).toBeFocused();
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

test("runs deterministic Ask and lint without provider credentials", async ({
  page,
}) => {
  await page.getByRole("link", { name: "Ask" }).click();
  await page
    .getByRole("textbox", { name: "Question" })
    .fill("What do agents use?");
  await page
    .getByRole("textbox", { name: "Model (optional)" })
    .fill("test:model");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("Answer ready");
  await expect(page.getByText("Agents can use tools")).toBeVisible();

  await page.getByRole("link", { name: "Lint" }).click();
  await page.getByRole("button", { name: "Run lint" }).click();
  await expect(page.getByRole("status")).toContainText("Lint complete");
  await expect(page.getByText(/Severity:/)).toBeVisible();
});

test("keeps browsing and points to lint when a wiki file is invalid", async ({
  page,
}) => {
  const broken = join(smokeState.workspace, "wiki", "topics", "broken.md");
  writeFileSync(broken, "---\ntype: [\n---\n", "utf8");
  try {
    await page.reload();
    const explorer = page.getByRole("banner", { name: "Workspace" });
    await expect(explorer.getByRole("status")).toContainText(
      "1 wiki file is not a valid OKF document and is left out.",
    );
    await expect(page.getByRole("link", { name: "Agents" })).toBeVisible();

    const scan = await new AxeBuilder({ page }).analyze();
    expect(
      scan.violations.filter(
        ({ impact }) => impact === "serious" || impact === "critical",
      ),
    ).toEqual([]);

    await explorer.getByRole("link", { name: "Run lint to find it." }).click();
    await page.getByRole("button", { name: "Run lint" }).click();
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
    await page.getByRole("button", { name: "Show evidence" }).click();
    await page.getByRole("link", { name: "Replacement topics/agents" }).click();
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
    await page.getByRole("button", { name: "Show evidence" }).click();
    await expect(
      page.getByText("This concept changed. Reload to see its evidence."),
    ).toBeVisible();
    await expect(page.getByText(/past verifications/)).toHaveCount(0);
    await page.reload();
    await expect(
      page.getByRole("heading", { name: "Later revision" }),
    ).toBeVisible();
    await page.getByRole("button", { name: "Show evidence" }).click();
    await expect(page.getByText(/past verifications/)).toBeVisible();
  } finally {
    rmSync(path, { force: true });
  }
});
