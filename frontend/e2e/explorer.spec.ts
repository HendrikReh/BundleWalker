// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { mkdirSync, writeFileSync, readdirSync } from "node:fs";
import { join, dirname } from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { chooseModel, decide, expect, smokeState, test } from "./fixtures";

test("explores an external bundle without initialization and follows backlinks", async ({
  page,
}) => {
  const root = join(dirname(smokeState.workspace), "Atlas");
  mkdirSync(root);
  writeFileSync(
    join(root, "index.md"),
    "---\nokf_version: '0.3'\ntitle: Field atlas\n---\n# Atlas",
  );
  writeFileSync(
    join(root, "ledger.md"),
    "---\ntype: Dataset\ntitle: Ledger\nverified: {by: 'human:reader', at: '2020-03-01'}\n---\nUnusual ledger text",
  );
  writeFileSync(
    join(root, "margin.md"),
    "---\ntype: Metric\ntitle: Margin\nstale_after: '2000-01-01'\nsources: [{resource: /ledger.md}]\n---\n[Ledger](ledger.md) and [lost](missing.md)",
  );
  await page.goto("/workspaces");
  await page.getByRole("button", { name: "Read a folder" }).click();
  await page.getByLabel("Bundle folder").fill(root);
  await page.getByRole("button", { name: "Read folder" }).click();
  await expect(
    page.getByRole("heading", { name: "Field atlas" }),
  ).toBeVisible();
  await page.getByRole("searchbox", { name: "Search pages" }).fill("unusual");
  await page
    .locator(".x-list")
    .getByRole("button", { name: /Ledger/ })
    .first()
    .click();
  await expect(page.getByText("Unusual ledger text")).toBeVisible();
  await page.getByRole("button", { name: "Evidence", exact: true }).click();
  await expect(page.getByText(/check with a time only/)).toBeVisible();
  await page.getByRole("button", { name: "Connections", exact: true }).click();
  await expect(page.locator(".x-graph svg path").first()).toBeVisible();
  await expect(
    page
      .locator(".x-graph")
      .getByRole("button", { name: /Margin/ })
      .first(),
  ).toBeVisible();
  await page.getByRole("button", { name: "Health", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Upkeep" })).toBeVisible();
  await page
    .getByRole("button", { name: "1 page is past its review date" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Margin", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Verify", exact: true }),
  ).toHaveCount(0);
  await page.setViewportSize({ width: 360, height: 740 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(360);
  const audit = await new AxeBuilder({ page }).analyze();
  expect(
    audit.violations.filter((v) =>
      ["serious", "critical"].includes(v.impact ?? ""),
    ),
  ).toEqual([]);
  expect(readdirSync(root).sort()).toEqual([
    "index.md",
    "ledger.md",
    "margin.md",
  ]);
});

test("verifying a page asks for a decision on the exact proposal", async ({
  page,
}) => {
  await page.goto("/browse/topics/agents");
  await page.getByRole("button", { name: "Verify", exact: true }).click();
  await page.getByLabel("Your reviewer ID").fill("reader");
  await page.getByRole("button", { name: "Prepare proposal" }).click();
  await expect(
    page.getByRole("button", { name: "Apply proposal" }),
  ).toBeVisible();
  await decide(page, "Discard");
  await expect(page.getByText("The wiki did not change.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
});

test("opens a search hit in its workspace and exports the wiki", async ({
  page,
}) => {
  await page.goto("/workspaces");
  await page.getByText("Search the pages of several workspaces").click();
  await page.getByRole("checkbox", { name: "knowledge", exact: true }).check();
  await page
    .getByLabel("Search pages in the chosen workspaces")
    .fill("topics/agents");
  await page.getByRole("button", { name: "Search pages" }).click();
  const popup = page.waitForEvent("popup");
  await page
    .locator(".workspace-lookup")
    .getByRole("button", { name: "Agents", exact: true })
    .click();
  const reader = await popup;
  await expect(reader).toHaveURL(/\/browse\/topics\/agents$/);
  await reader.getByRole("link", { name: "Library", exact: true }).click();
  await reader.getByRole("button", { name: "Download the wiki" }).click();
  const download = reader.waitForEvent("download");
  await reader.getByRole("button", { name: "Download", exact: true }).click();
  expect((await download).suggestedFilename()).toBe("okf-bundle.zip");
  await reader.close();
});

test("previews a saved web page as inert editable text before ingestion", async ({
  page,
}) => {
  await page.goto("/ingest");
  await page.getByText("PDF or web page").click();
  await page.getByLabel("File", { exact: true }).setInputFiles({
    name: "article.html",
    mimeType: "text/html",
    buffer: Buffer.from(
      "<h1>Title</h1><p>Hello</p><script>window.close()</script>",
    ),
  });
  await page.getByRole("button", { name: "Extract text" }).click();
  await expect(page.getByLabel("Extracted text")).toHaveValue("Title\nHello");
  await page.getByRole("button", { name: "Use this text" }).click();
  await expect(page.getByLabel("File name")).toHaveValue("article.txt");
  await expect(page.getByLabel("Text", { exact: true })).toHaveValue(
    "Title\nHello",
  );
});

test("confirms the visible files before creating a separate workspace", async ({
  page,
}) => {
  const parent = dirname(smokeState.workspace);
  const root = join(parent, "Original");
  mkdirSync(root);
  writeFileSync(
    join(root, "index.md"),
    "---\nokf_version: '0.3'\n---\n# Original\n\n- [Rate](rate.md)\n",
  );
  writeFileSync(
    join(root, "rate.md"),
    "---\ntype: Metric\ntitle: Rate\n---\n# Rate\n",
  );
  await page.goto("/workspaces");
  await page.getByRole("button", { name: "Read a folder" }).click();
  await page.getByLabel("Bundle folder").fill(root);
  await page.getByRole("button", { name: "Read folder" }).click();
  await page.getByRole("button", { name: "Preview workspace copy" }).click();
  await expect(page.locator(".x-copy")).toContainText("rate.md");
  await page.getByLabel("Parent folder").fill(parent);
  await page.getByLabel("Workspace name").fill("Managed prices");
  await page.getByRole("button", { name: "Create workspace copy" }).click();
  await expect(page.getByRole("button", { name: "Open copy" })).toBeVisible();
  expect(readdirSync(root).sort()).toEqual(["index.md", "rate.md"]);
});

test("keeps the evidence of a source inside a phone's width", async ({
  page,
}) => {
  await page.getByRole("link", { name: "Add source" }).click();
  await page.getByRole("textbox", { name: "File name" }).fill("wide.md");
  await page
    .getByRole("textbox", { name: "Text" })
    .fill(`https://example.test/${"unbroken".repeat(40)}\n\nA short line.`);
  await chooseModel(page);
  await page.getByRole("button", { name: "Prepare proposal" }).click();
  await decide(page, "Apply");
  await page
    .getByRole("status")
    .filter({ hasText: "Applied" })
    .getByRole("link")
    .first()
    .click();
  await page.getByRole("link", { name: "Evidence", exact: true }).click();

  await page.setViewportSize({ width: 400, height: 800 });
  const show = page.getByRole("button", { name: /^Show original text/ });
  // Once for the whole source, and once for the lines that a claim cites.
  await expect(show).toHaveCount(2);
  await show.first().click();
  await show.click();
  const originals = page.locator(".x-original");
  await expect(originals.getByText(/Verified SHA-256/)).toHaveCount(2);
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme });
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(400);
    for (const text of await originals.locator("pre").all()) {
      expect(
        await text.evaluate((box) => box.scrollWidth - box.clientWidth),
      ).toBe(0);
    }
  }
});
