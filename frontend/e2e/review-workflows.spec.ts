// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { execFileSync } from "node:child_process";

import AxeBuilder from "@axe-core/playwright";

import { expect, smokeState, test } from "./fixtures";

async function preparePaste(
  page: import("@playwright/test").Page,
  name: string,
) {
  await page.getByRole("link", { name: "New ingestion" }).click();
  await page.getByRole("textbox", { name: "Source filename" }).fill(name);
  await page
    .getByRole("textbox", { name: "Content" })
    .fill(`# Browser notes\n\nEvidence from ${name}.`);
  await page
    .getByRole("textbox", { name: "Model (optional)" })
    .fill("test:model");
  await page.getByRole("button", { name: "Prepare ingestion" }).click();
  await expect(
    page.getByRole("heading", { name: "Review proposal" }),
  ).toBeVisible();
}

test("prepares pasted and uploaded text, then applies and discards exact diffs", async ({
  page,
}) => {
  await preparePaste(page, "pasted-smoke.md");
  const proposed = page.getByRole("article", { name: "Proposed page" });
  await expect(proposed).toContainText("The source contains browser evidence");
  await expect(proposed.getByRole("link")).toHaveCount(0);
  await expect(
    proposed.getByText(/^Not shown here: \d+ changed metadata lines\./),
  ).toBeVisible();
  const scan = await new AxeBuilder({ page }).analyze();
  expect(
    scan.violations.filter(
      ({ impact }) => impact === "serious" || impact === "critical",
    ),
  ).toEqual([]);

  await page.getByRole("radio", { name: "Exact diff" }).check();
  await expect(
    page.getByText(/^wiki\/sources\/.*-pasted-smoke\.md$/),
  ).toBeVisible();
  await expect(page.getByTestId("review-diff")).toContainText("+type: Source");
  await expect(page.getByTestId("review-diff")).toContainText(
    /\[\^bw-[0-9a-f]{16}\]:/,
  );
  await page.getByRole("button", { name: "Exact diff of all files" }).click();
  await expect(
    page.getByRole("region", { name: "Complete unified diff evidence" }),
  ).toContainText("+++ wiki/log.md");
  await page.getByRole("button", { name: "Apply proposal" }).click();
  await expect(
    page.getByRole("heading", { name: "Browse concepts" }),
  ).toBeVisible();

  await page.getByRole("link", { name: "New ingestion" }).click();
  await page.getByRole("radio", { name: "Choose files" }).check();
  await page.getByLabel("Add files").setInputFiles({
    name: "uploaded-smoke.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Uploaded browser evidence."),
  });
  await page
    .getByRole("textbox", { name: "Model (optional)" })
    .fill("test:model");
  await page.getByRole("button", { name: "Prepare ingestion" }).click();
  await expect(
    page.getByRole("heading", { name: "Review proposal" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Discard proposal" }).click();
  await expect(
    page.getByRole("heading", { name: "Browse concepts" }),
  ).toBeVisible();
});

test("keeps synthesis and refresh result variants distinct", async ({
  page,
}) => {
  await page.getByRole("link", { name: "Ask" }).click();
  await page
    .getByRole("textbox", { name: "Question" })
    .fill("What do agents use?");
  await page
    .getByRole("textbox", { name: "Model (optional)" })
    .fill("test:model");
  await page.getByRole("button", { name: "Prepare synthesis" }).click();
  await expect(page.getByText("Synthesis proposal ready")).toBeVisible();
  await page
    .getByRole("link", { name: "Review the synthesis proposal" })
    .click();
  await page.getByRole("button", { name: "Discard proposal" }).click();

  await page.goto("/browse/syntheses/current-agent-framework");
  await page.getByRole("link", { name: "Prepare refresh" }).click();
  await page
    .getByRole("textbox", { name: "Refresh instruction" })
    .fill("Check current evidence");
  await page
    .getByRole("textbox", { name: "Model (optional)" })
    .fill("test:model");
  await page.getByRole("button", { name: "Prepare refresh" }).click();
  await expect(page.getByRole("status")).toContainText(
    "already current; no review was created",
  );

  await page.goto("/browse/syntheses/agent-framework");
  await page.getByRole("link", { name: "Prepare refresh" }).click();
  await page
    .getByRole("textbox", { name: "Refresh instruction" })
    .fill("Add current evidence");
  await page
    .getByRole("textbox", { name: "Model (optional)" })
    .fill("test:model");
  await page.getByRole("button", { name: "Prepare refresh" }).click();
  await expect(
    page.getByRole("heading", { name: "Review proposal" }),
  ).toBeVisible();

  // The page exists already, so what is proposed is marked in its text.
  const proposed = page.getByRole("article", { name: "Proposed page" });
  await expect(
    proposed.getByRole("heading", { name: "Agent Framework", level: 2 }),
  ).toBeVisible();
  await expect(proposed.locator("ins").first()).toBeVisible();
  await page.getByRole("button", { name: "Discard proposal" }).click();
});

test("opens a review prepared through MCP as the root default", async ({
  page,
}) => {
  const reviewId = execFileSync(
    process.env["BUNDLEWALKER_PYTHON"] ?? "python",
    [
      "../scripts/run_web_smoke.py",
      "--prepare-mcp-review",
      smokeState.workspace,
    ],
    { cwd: process.cwd(), stdio: "pipe" },
  )
    .toString()
    .trim();

  const rootResponse = await page.goto("/");

  expect(rootResponse?.status()).toBe(200);
  await expect(page).toHaveURL(`/review/${reviewId}`);
  await expect(
    page.getByRole("heading", { name: "Review proposal", level: 1 }),
  ).toBeFocused();
  await expect(
    page.getByText("Saved synthesis: MCP handoff", { exact: true }),
  ).toBeVisible();
  await expect(page.getByText(reviewId, { exact: true })).toBeVisible();
  await expect(
    page.getByText("wiki/syntheses/mcp-handoff.md", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Discard proposal" }).click();
});

test("defaults exact diffs to unified mode in a narrow viewport", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await preparePaste(page, "narrow-smoke.md");
  await expect(
    page.getByRole("button", { name: "Apply proposal" }),
  ).toBeInViewport();
  await page.getByRole("radio", { name: "Exact diff" }).check();

  await expect(page.getByTestId("review-diff")).toHaveAttribute(
    "data-mode",
    "unified",
  );
  await expect(page.getByText("Added", { exact: true }).first()).toBeVisible();
  await expect(
    page.getByRole("navigation", { name: "Explorer" }),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page.getByRole("button", { name: "Discard proposal" }).click();
});

test("imports a queue one decision at a time and skips identical accepted bytes", async ({
  page,
}) => {
  const submitted: string[] = [];
  page.on("request", (request) => {
    if (new URL(request.url()).pathname === "/api/v1/ingestions") {
      submitted.push(
        (request.postDataJSON() as { source_name: string }).source_name,
      );
    }
  });
  await page.getByRole("link", { name: "New ingestion" }).click();
  await page.getByRole("radio", { name: "Choose files" }).check();
  const file = (name: string, text: string) => ({
    name,
    mimeType: "text/plain",
    buffer: Buffer.from(text),
  });
  await page
    .getByLabel("Add files")
    .setInputFiles([
      file("first.md", "Queue evidence A"),
      file("copy.txt", "Queue evidence A"),
      file("final.md", "Queue evidence B"),
      file("unused.txt", "Remove before starting"),
    ]);
  await page.getByRole("button", { name: "Remove unused.txt" }).click();
  await page
    .getByRole("textbox", { name: "Model (optional)" })
    .fill("test:model");
  await page.setViewportSize({ width: 360, height: 740 });
  await page.getByRole("button", { name: "Start import" }).click();
  const apply = page.getByRole("button", { name: "Apply proposal" });
  await expect(apply).toBeVisible();
  expect(submitted).toEqual(["first.md"]);
  await page.getByRole("button", { name: "Pause" }).click();
  await apply.click();
  await expect(page.getByText("Imported", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Browse", exact: true }).click();
  await page.getByRole("link", { name: "New ingestion" }).click();
  expect(submitted).toEqual(["first.md"]);
  await page.getByRole("button", { name: "Resume" }).click();
  await expect(
    page.getByRole("button", { name: "Discard proposal" }),
  ).toBeVisible();
  expect(submitted).toEqual(["first.md", "copy.txt", "final.md"]);
  await page.getByRole("button", { name: "Discard proposal" }).click();
  await expect(page.getByText("Import complete")).toBeVisible();
  await expect(page.getByText("Duplicate", { exact: true })).toBeVisible();
  await expect(page.getByText("Discarded", { exact: true })).toBeVisible();
  await expect(page.getByRole("progressbar")).toHaveAttribute("value", "3");
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(360);
  const audit = await new AxeBuilder({ page }).analyze();
  expect(
    audit.violations.filter((v) =>
      ["serious", "critical"].includes(v.impact ?? ""),
    ),
  ).toEqual([]);
});

test("continues after discard and cancels only the files behind an open review", async ({
  page,
}) => {
  await page.getByRole("link", { name: "New ingestion" }).click();
  await page.getByRole("radio", { name: "Choose files" }).check();
  const picker = page.getByLabel("Add files");
  for (const name of ["spring.md", "summer.md", "autumn.md"]) {
    await picker.setInputFiles({
      name,
      mimeType: "text/markdown",
      buffer: Buffer.from("# " + name),
    });
  }
  await page
    .getByRole("textbox", { name: "Model (optional)" })
    .fill("test:model");
  await page.getByRole("button", { name: "Start import" }).click();
  await expect(page.getByText("1 of 3", { exact: true })).toBeVisible();
  const discard = page.getByRole("button", { name: "Discard proposal" });
  await discard.click();
  await expect(page.getByText("2 of 3", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Cancel remaining" }).click();
  await expect(discard).toBeEnabled();
  await discard.click();
  await expect(page.getByText("Import stopped")).toBeVisible();
  await expect(page.getByText("Discarded", { exact: true })).toHaveCount(2);
  await expect(
    page.getByRole("listitem").filter({ hasText: "autumn.md" }),
  ).toContainText("Cancelled");
});
