// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { readFileSync } from "node:fs";

import { test as base } from "@playwright/test";
import type { BrowserContext, Page } from "@playwright/test";

interface SmokeState {
  readonly bootstrap_url: string;
  readonly origin: string;
  readonly workspace: string;
}

interface AuthenticatedBrowser {
  readonly context: BrowserContext;
  readonly redirectedUrl: string;
}

const statePath = process.env["BUNDLEWALKER_WEB_SMOKE_STATE"];
if (!statePath) {
  throw new Error(
    "BUNDLEWALKER_WEB_SMOKE_STATE is required; run through scripts/run_web_smoke.py",
  );
}

export const smokeState = JSON.parse(
  readFileSync(statePath, "utf8"),
) as SmokeState;

export const test = base.extend<
  { page: Page },
  { authenticatedBrowser: AuthenticatedBrowser }
>({
  authenticatedBrowser: [
    async ({ browser }, provide) => {
      const context = await browser.newContext({ baseURL: smokeState.origin });
      const bootstrapPage = await context.newPage();
      await bootstrapPage.goto(smokeState.bootstrap_url);
      await bootstrapPage.waitForURL("**/browse");
      const redirectedUrl = bootstrapPage.url();
      await bootstrapPage.close();
      await provide({ context, redirectedUrl });
      await context.close();
    },
    { scope: "worker" },
  ],
  page: async ({ authenticatedBrowser }, provide) => {
    const page = await authenticatedBrowser.context.newPage();
    page.on("dialog", (dialog) => void dialog.accept());
    await page.goto("/browse");
    await provide(page);
    await page.close();
  },
});

test.afterEach(async ({ page }) => {
  const workspace = await page.request.get("/api/v1/workspace");
  if (!workspace.ok()) return;
  const body = (await workspace.json()) as {
    readonly csrf_token: string;
    readonly pending_review: { readonly review_id: string } | null;
  };
  if (body.pending_review === null) return;
  await page.request.post(
    `/api/v1/reviews/${encodeURIComponent(body.pending_review.review_id)}/discard`,
    {
      data: {},
      headers: {
        Origin: smokeState.origin,
        "X-BundleWalker-CSRF": body.csrf_token,
      },
    },
  );
});

/** Decide on the whole proposal, and confirm it in the question that follows. */
export async function decide(page: Page, decision: "Apply" | "Discard") {
  await page
    .getByRole("button", { name: `${decision} proposal`, exact: true })
    .click();
  await page
    .getByRole("dialog", { name: `${decision} this proposal?` })
    .getByRole("button", { name: decision, exact: true })
    .click();
}

/** Name the model of one request, which stands among the options. */
export async function chooseModel(page: Page, model = "test:model") {
  const field = page.getByRole("textbox", { name: "Model (optional)" });
  if (!(await field.isVisible())) await page.getByText("Options").click();
  await field.fill(model);
}

export { expect } from "@playwright/test";
