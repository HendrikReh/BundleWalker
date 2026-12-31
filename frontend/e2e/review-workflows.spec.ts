// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { join } from "node:path";
import { writeFileSync, readFileSync, unlinkSync } from "node:fs";
import { execFileSync } from "node:child_process";

import AxeBuilder from "@axe-core/playwright";

import { chooseModel, decide, expect, smokeState, test } from "./fixtures";

async function preparePaste(
  page: import("@playwright/test").Page,
  name: string,
) {
  await page.getByRole("link", { name: "Add source" }).click();
  await page.getByRole("textbox", { name: "File name" }).fill(name);
  await page
    .getByRole("textbox", { name: "Text" })
    .fill(`# Browser notes\n\nEvidence from ${name}.`);
  await chooseModel(page);
  await page.getByRole("button", { name: "Prepare proposal" }).click();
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
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(
    page.getByRole("link", { name: "Review 1 waiting" }),
  ).toBeVisible();
  await decide(page, "Apply");
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();

  // The next page says what became of the proposal and leads to its result.
  const outcome = page.getByRole("status").filter({ hasText: "Applied" });
  await outcome.getByRole("link").first().click();
  await expect(page.getByRole("heading", { level: 1 })).toBeFocused();
  await expect(outcome).toHaveCount(0);

  await page.getByRole("link", { name: "Add source" }).click();
  await page.getByRole("radio", { name: "Choose files" }).check();
  await page.getByLabel("Add files").setInputFiles({
    name: "uploaded-smoke.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Uploaded browser evidence."),
  });
  await chooseModel(page);
  await page.getByRole("button", { name: "Prepare proposal" }).click();
  await expect(
    page.getByRole("heading", { name: "Review proposal" }),
  ).toBeVisible();
  await decide(page, "Discard");
  await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
});

test("keeps synthesis and refresh result variants distinct", async ({
  page,
}) => {
  await page.getByRole("link", { name: "Ask", exact: true }).click();
  await page
    .getByRole("textbox", { name: "Question" })
    .fill("What do agents use?");
  await chooseModel(page);
  await page.getByRole("button", { name: "Ask and draft a page" }).click();
  await expect(page.getByText("Draft ready for review")).toBeVisible();
  await page.getByRole("link", { name: "Review the drafted page" }).click();
  await decide(page, "Discard");

  await page.goto("/browse/syntheses/current-agent-framework");
  await page.getByRole("link", { name: "Refresh", exact: true }).click();
  await page
    .getByRole("textbox", { name: "What should change?" })
    .fill("Check current evidence");
  await chooseModel(page);
  await page.getByRole("button", { name: "Prepare proposal" }).click();
  await expect(page.getByRole("status")).toContainText(
    "already current; no proposal was created",
  );

  await page.goto("/browse/syntheses/agent-framework");
  await page.getByRole("link", { name: "Refresh", exact: true }).click();
  await page
    .getByRole("textbox", { name: "What should change?" })
    .fill("Add current evidence");
  await chooseModel(page);
  await page.getByRole("button", { name: "Prepare proposal" }).click();
  await expect(
    page.getByRole("heading", { name: "Review proposal" }),
  ).toBeVisible();

  // The page exists already, so what is proposed is marked in its text.
  const proposed = page.getByRole("article", { name: "Proposed page" });
  await expect(
    proposed.getByRole("heading", { name: "Agent Framework", level: 2 }),
  ).toBeVisible();
  await expect(proposed.locator("ins").first()).toBeVisible();
  await decide(page, "Discard");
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
  await decide(page, "Discard");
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
  await expect(page.getByRole("navigation", { name: "Cockpit" })).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await decide(page, "Discard");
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
  await page.getByRole("link", { name: "Add source" }).click();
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
  await chooseModel(page);
  await page.setViewportSize({ width: 360, height: 740 });
  await page.getByRole("button", { name: "Start import" }).click();
  const apply = page.getByRole("button", { name: "Apply proposal" });
  await expect(apply).toBeVisible();
  expect(submitted).toEqual(["first.md"]);
  await page.getByRole("button", { name: "Pause" }).click();
  await decide(page, "Apply");
  await expect(page.getByText("Imported", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Library", exact: true }).click();
  await page.getByRole("link", { name: "Add source" }).click();
  expect(submitted).toEqual(["first.md"]);
  await page.getByRole("button", { name: "Resume" }).click();
  await expect(
    page.getByRole("button", { name: "Discard proposal" }),
  ).toBeVisible();
  expect(submitted).toEqual(["first.md", "copy.txt", "final.md"]);
  await decide(page, "Discard");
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
  await page.getByRole("link", { name: "Add source" }).click();
  await page.getByRole("radio", { name: "Choose files" }).check();
  const picker = page.getByLabel("Add files");
  for (const name of ["spring.md", "summer.md", "autumn.md"]) {
    await picker.setInputFiles({
      name,
      mimeType: "text/markdown",
      buffer: Buffer.from("# " + name),
    });
  }
  await chooseModel(page);
  await page.getByRole("button", { name: "Start import" }).click();
  await expect(page.getByText("1 of 3", { exact: true })).toBeVisible();
  const discard = page.getByRole("button", { name: "Discard proposal" });
  await decide(page, "Discard");
  await expect(page.getByText("2 of 3", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Cancel remaining" }).click();
  await expect(discard).toBeEnabled();
  await decide(page, "Discard");
  await expect(page.getByText("Import stopped")).toBeVisible();
  await expect(page.getByText("Discarded", { exact: true })).toHaveCount(2);
  await expect(
    page.getByRole("listitem").filter({ hasText: "autumn.md" }),
  ).toContainText("Cancelled");
});

test("a proposal that becomes stale during confirmation preserves the owner's edit", async ({
  page,
}) => {
  await preparePaste(page, "stale-confirm.md");
  await page
    .getByRole("button", { name: "Apply proposal", exact: true })
    .click();
  const dialog = page.getByRole("dialog", { name: "Apply this proposal?" });
  await expect(dialog).toBeVisible();
  const edit = join(
    smokeState.workspace,
    "wiki",
    "topics",
    "external-stale.md",
  );
  const contents = "---\ntype: Topic\n---\nOwner edit\n";
  writeFileSync(edit, contents, { flag: "wx" });
  try {
    await dialog.getByRole("button", { name: "Apply", exact: true }).click();
    await expect(page.getByText(/proposal is stale/i)).toBeVisible();
    await expect(dialog).not.toBeVisible();
    await expect(
      page.getByRole("button", { name: "Apply proposal", exact: true }),
    ).toBeDisabled();
    await decide(page, "Discard");
    await expect(page.getByRole("heading", { name: "Library" })).toBeVisible();
    expect(readFileSync(edit, "utf8")).toBe(contents);
  } finally {
    unlinkSync(edit);
  }
});
