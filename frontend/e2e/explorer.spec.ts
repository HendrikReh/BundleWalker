// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { mkdirSync, writeFileSync, readdirSync } from "node:fs";
import { join, dirname } from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { test, expect, smokeState } from "./fixtures";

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
    "---\ntype: Dataset\ntitle: Ledger\n---\nUnusual ledger text",
  );
  writeFileSync(
    join(root, "margin.md"),
    "---\ntype: Metric\ntitle: Margin\nstale_after: '2000-01-01'\nsources: [{resource: /ledger.md}]\n---\n[Ledger](ledger.md) and [lost](missing.md)",
  );
  await page.goto("/workspaces");
  await page.getByRole("button", { name: "Open OKF bundle" }).click();
  await page.getByLabel("Bundle folder").fill(root);
  await page.getByRole("button", { name: "Explore folder" }).click();
  await expect(
    page.getByRole("heading", { name: "Field atlas" }),
  ).toBeVisible();
  await page.getByRole("searchbox", { name: "Search bundle" }).fill("unusual");
  await page
    .getByRole("button", { name: "Ledger", exact: true })
    .first()
    .click();
  await expect(page.getByText("Unusual ledger text")).toBeVisible();
  await page.getByRole("button", { name: "Graph", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Margin", exact: true }).first(),
  ).toBeVisible();
  await page.getByRole("button", { name: "Health", exact: true }).click();
  await page.getByRole("button", { name: /Stale.*1/ }).click();
  await expect(
    page.getByRole("heading", { name: "Margin", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Verify concept" }),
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

test("verifying a workspace concept asks for a decision on the exact proposal", async ({
  page,
}) => {
  await page.goto("/explore?concept=topics%2Fagents");
  await page.getByRole("button", { name: "Verify concept" }).click();
  await page.getByLabel("Reviewer ID").fill("reader");
  await page.getByRole("button", { name: "Prepare review" }).click();
  await expect(
    page.getByRole("button", { name: "Apply proposal" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Discard proposal" }).click();
  await expect(
    page.getByRole("heading", { name: "Browse concepts" }),
  ).toBeVisible();
});

test("opens a search hit in its workspace and exports the wiki", async ({
  page,
}) => {
  await page.goto("/workspaces");
  await page.getByText("Search across workspaces").click();
  await page.getByRole("checkbox", { name: "knowledge", exact: true }).check();
  await page.getByLabel("Search concept text").fill("topics/agents");
  await page.getByRole("button", { name: "Search knowledge" }).click();
  const popup = page.waitForEvent("popup");
  await page
    .locator(".workspace-lookup")
    .getByRole("button", { name: "Agents", exact: true })
    .click();
  const reader = await popup;
  await expect(reader).toHaveURL(/explore[?]concept=topics%2Fagents/);
  reader.once("dialog", (dialog) => dialog.accept());
  const download = reader.waitForEvent("download");
  await reader.getByRole("button", { name: "Download ZIP" }).click();
  expect((await download).suggestedFilename()).toBe("okf-bundle.zip");
});
