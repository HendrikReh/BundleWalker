// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

import { join } from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, smokeState, test } from "./fixtures";

test("manages local workspaces and keeps open tabs bound to their own knowledge", async ({
  page,
}) => {
  const original = page.getByRole("button", { name: "Workspace knowledge" });
  await original.click();
  const managerTab = page.waitForEvent("popup");
  await page.getByRole("link", { name: "Manage workspaces" }).click();
  const manager = await managerTab;
  await expect(
    manager.getByRole("heading", { name: "Recently opened" }),
  ).toBeVisible();
  await manager.getByRole("button", { name: "Add workspace" }).click();
  await manager
    .getByLabel("Workspace directory")
    .fill(join(smokeState.workspace, "..", "research"));
  await manager.getByLabel("Display name").fill("Field notes");
  await manager.getByLabel("Add to favorites").check();
  await manager.getByRole("button", { name: "Save workspace" }).click();
  await expect(
    manager.getByRole("heading", { name: "Favorites" }),
  ).toBeVisible();
  await manager.setViewportSize({ width: 360, height: 720 });
  expect(
    await manager.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(360);
  const audit = await new AxeBuilder({ page: manager }).analyze();
  expect(
    audit.violations.filter((v) =>
      ["serious", "critical"].includes(v.impact ?? ""),
    ),
  ).toEqual([]);

  const cockpitTab = manager.waitForEvent("popup");
  await manager.getByRole("button", { name: "Open Field notes" }).click();
  const cockpit = await cockpitTab;
  await expect(
    cockpit.getByRole("button", { name: "Workspace Field notes" }),
  ).toBeVisible();
  await expect(cockpit.getByRole("link", { name: "Agents" })).toHaveCount(0);
  await cockpit.getByRole("link", { name: "Lint" }).click();
  await cockpit.reload();
  await expect(
    cockpit.getByRole("heading", { name: "Lint", level: 1 }),
  ).toBeVisible();
  await cockpit.getByRole("button", { name: "Run lint" }).click();
  await expect(cockpit.getByText("Lint complete")).toBeVisible();

  // From a scoped tab the dropdown must still use the manager session.
  await cockpit.getByRole("button", { name: "Workspace Field notes" }).click();
  const quickTab = cockpit.waitForEvent("popup");
  await cockpit.getByRole("button", { name: "knowledge", exact: true }).click();
  const quick = await quickTab;
  await quick.waitForURL("**/w/*/browse");
  const base = new URL(".", quick.url());
  const relationships = quick.waitForResponse(
    new URL("api/v1/relationships/topics/agents", base).href,
  );
  await quick.getByRole("link", { name: "Agents" }).click();
  expect((await relationships).ok()).toBe(true);
  await expect(
    quick.getByRole("heading", { name: "Agents", level: 1 }),
  ).toBeVisible();
  const evidence = quick.waitForResponse(new URL("api/v1/evidence", base).href);
  await quick.getByRole("button", { name: "Show evidence" }).click();
  expect((await evidence).ok()).toBe(true);
  await expect(
    quick.getByRole("region", { name: "Source evidence" }),
  ).toContainText("unverified");
  await quick.close();

  await page.reload();
  await expect(page.getByRole("link", { name: "Agents" })).toBeVisible();
  await original.click();
  await expect(page.getByRole("button", { name: "Field notes" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(original).toBeFocused();
  await manager.getByRole("button", { name: "Edit Field notes" }).click();
  await manager.getByLabel("Display name").fill("Updated notes");
  await manager.getByRole("button", { name: "Save workspace" }).click();
  await manager.getByRole("button", { name: "Edit Updated notes" }).click();
  await manager.getByRole("button", { name: "Remove from list" }).click();
  await expect(
    manager.getByRole("button", { name: "Open Updated notes" }),
  ).toHaveCount(0);
  await expect(manager.getByRole("status")).toContainText(
    "Removed Updated notes from the list.",
  );
  await cockpit.reload();
  await expect(
    cockpit.getByRole("button", { name: "Workspace research" }),
  ).toBeVisible();
  await cockpit.close();
  await manager.close();
});
