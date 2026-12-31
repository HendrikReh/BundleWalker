// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

// Run only with the temporary workspace and session created by benchmarks.cockpit.
import { chromium, expect } from "@playwright/test";
import { readFileSync, statSync } from "node:fs";
import { execFileSync } from "node:child_process";

const state = JSON.parse(
  readFileSync(process.env.BUNDLEWALKER_WEB_SMOKE_STATE, "utf8"),
);
const browser = await chromium.launch();
const page = await browser.newPage({
  baseURL: state.origin,
  viewport: { width: 1280, height: 800 },
});
page.setDefaultTimeout(180000);
const check = expect.configure({ timeout: 180000 });
const responses = [];
let stage = "start";
let snapshots = 0;
let lastCompletion;
page.on("requestfinished", (request) => {
  if (new URL(request.url()).pathname.startsWith("/api/v1/"))
    lastCompletion = performance.now();
});
page.on("response", (response) => {
  const path = new URL(response.url()).pathname;
  if (path === "/api/v1/explorer") snapshots++;
  if (path.startsWith("/api/v1/") && path !== "/api/v1/export")
    responses.push(response);
});
// Observe within the navigation so a slow retry in a Playwright assertion
// cannot add a whole polling interval after the application is ready.
await page.addInitScript(() => {
  const times = (window.libraryTimings = {});
  const observe = () => {
    if (
      document.querySelectorAll('nav[aria-label="Pages"] .concept-list > li')
        .length === 100
    )
      times.rows_ms ??= performance.now();
    if (document.activeElement?.matches("h1.reader-list-title"))
      times.focus_ms ??= performance.now();
    if (times.rows_ms !== undefined && times.focus_ms !== undefined) {
      observer.disconnect();
      document.removeEventListener("focusin", observe);
    }
  };
  const observer = new MutationObserver(observe);
  observer.observe(document, { childList: true, subtree: true });
  document.addEventListener("focusin", observe);
});

async function milestones() {
  return page.evaluate(() => {
    const checked = performance.now();
    const resources = performance.getEntriesByType("resource");
    const received = (path) =>
      resources.find((entry) => new URL(entry.name).pathname === path)
        .responseEnd;
    const { rows_ms, focus_ms } = window.libraryTimings;
    const roster_ms = received("/api/v1/library");
    return {
      minimal_ms: received("/api/v1/workspace"),
      roster_ms,
      rows_ms,
      focus_ms,
      render_ms: Math.max(0, rows_ms - roster_ms),
      assertion_ms: checked - Math.max(rows_ms, focus_ms),
    };
  });
}
async function measure(label, action) {
  stage = label;
  const before = responses.length;
  const start = performance.now();
  await action();
  const end = performance.now();
  const elapsed = Math.round(end - start);
  const timings = label === "library" ? await milestones() : {};
  const remaining =
    lastCompletion >= start ? Math.round(end - lastCompletion) : undefined;
  const recent = responses.slice(before);
  const sizes = await Promise.all(
    recent.map(async (response) => (await response.body()).length),
  );
  console.log(
    JSON.stringify({
      stage,
      ms: elapsed,
      ...timings,
      after_response_ms: remaining,
      requests: recent.length,
      bytes: sizes.reduce((a, b) => a + b, 0),
    }),
  );
}
const button = (name) => page.getByRole("button", { name, exact: true });
const link = (name) => page.getByRole("link", { name, exact: true });
const search = page.getByRole("searchbox", {
  name: "Search pages",
  exact: true,
});
async function find(term) {
  await search.fill(term);
  await search.press("Enter");
}
try {
  async function ready() {
    await check(
      page.getByRole("navigation", { name: "Pages" }).getByRole("listitem"),
    ).toHaveCount(100);
    await check(
      page.getByRole("heading", { name: "Library", level: 1 }),
    ).toBeFocused();
  }
  await measure("first", async () => {
    await page.goto(state.bootstrap_url);
    await ready();
  });
  async function inventory() {
    // Finish the deferred request before another navigation. Keep both timings.
    const start = performance.now();
    await check(
      page.getByRole("list", { name: "Pages by type" }),
    ).toBeVisible();
    console.log(
      JSON.stringify({
        inventory_wait_ms: Math.round(performance.now() - start),
      }),
    );
  }
  await inventory();
  if (process.argv.includes("--series")) {
    for (let i = 0; i < 30; i++) {
      await measure("library", async () => {
        await page.reload();
        await page.waitForFunction(() => {
          const times = window.libraryTimings;
          return times.rows_ms !== undefined && times.focus_ms !== undefined;
        });
        await ready();
      });
      await inventory();
    }
    const rssKiB = Number(
      execFileSync("ps", ["-o", "rss=", "-p", String(process.ppid)], {
        encoding: "utf8",
      }),
    );
    console.log(JSON.stringify({ idle_rss: rssKiB * 1024 }));
  }
  await measure("next", async () => {
    await button("Load more").press("Enter");
    await check(
      page.getByRole("navigation", { name: "Pages" }).getByRole("listitem"),
    ).toHaveCount(200);
  });
  await measure("search", async () => {
    await find("branches");
    await check(link("branches")).toBeVisible();
  });
  await measure("evidence", async () => {
    await link("branches").press("Enter");
    await link("Evidence").click();
    await check(
      page.getByRole("button", { name: /Show its sources/ }),
    ).toHaveCount(8);
  });
  await measure("connections", async () => {
    await link("Connections").click();
    await check(
      page.getByRole("heading", { name: /Links to · 8/ }),
    ).toBeVisible();
  });
  await measure("edit", async () => {
    await button("Edit").click();
    await page.getByLabel("Your author ID").fill("bench");
    await page.getByLabel("Page title").fill("Branches revised");
    await button("Prepare proposal").click();
    await check(button("Discard proposal")).toBeVisible();
  });
  await measure("discard", async () => {
    await button("Discard proposal").click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Discard", exact: true })
      .click();
    await check(
      page.getByRole("navigation", { name: "Pages" }).getByRole("listitem"),
    ).toHaveCount(100);
  });
  await measure("health", async () => {
    await link("Health").click();
    await check(page.getByText(/pages in the wiki/).first()).toBeVisible();
    await check(page.getByRole("progressbar")).toBeVisible();
  });
  await measure("narrow", async () => {
    await page.setViewportSize({ width: 375, height: 760 });
    await link("Library").click();
    await find("Benchmark Source 000000");
    const hit = page
      .getByRole("navigation", { name: "Pages" })
      .getByRole("link", { name: "Benchmark Source 000000", exact: true });
    stage = "narrow-hit";
    await hit.press("Enter");
    await check(
      page.getByRole("heading", { level: 1, name: /Benchmark Source/ }),
    ).toBeFocused();
    await link("Evidence").click();
    stage = "narrow-original";
    await page
      .getByRole("button", { name: /Show original text/ })
      .first()
      .click();
    await check(page.getByText(/Verified SHA-256/).first()).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
    await link("All pages").click();
    stage = "narrow";
  });
  await page.setViewportSize({ width: 1280, height: 800 });
  await measure("export", async () => {
    await button("Download the wiki").click();
    const event = page.waitForEvent("download");
    await button("Download").click();
    const file = await (await event).path();
    execFileSync(
      process.env.BUNDLEWALKER_PYTHON,
      [
        "-c",
        "import sys,zipfile; z=zipfile.ZipFile(sys.argv[1]); assert z.read('example.bin')==b'synthetic asset' and not any(p.startswith(('raw/','.')) for p in z.namelist()); assert z.testzip() is None",
        file,
      ],
      { stdio: "pipe" },
    );
    console.log(JSON.stringify({ archive_bytes: statSync(file).size }));
  });
  await measure("cross", async () => {
    await page.goto("/workspaces");
    await page.getByText("Search the pages of several workspaces").click();
    for (const name of ["Benchmark", "Companion"])
      await page.getByRole("checkbox", { name, exact: true }).check();
    await page
      .getByRole("searchbox", { name: "Search pages in the chosen workspaces" })
      .fill("benchmark-needle");
    stage = "cross-submit";
    await button("Search pages").click();
    await check(page.getByText("2 matches", { exact: true })).toBeVisible();
  });
  expect(snapshots).toBe(0);
  console.log(JSON.stringify({ snapshots }));
} catch (error) {
  console.error(
    "Failed stage",
    stage,
    error.name,
    "visible headings",
    (await page.getByRole("heading").allTextContents())
      .map(
        (text) =>
          text.match(
            /^(Health|Library|Review|Connections|Benchmark Source|Workspaces|Problems|Evidence)/,
          )?.[0] ?? "-",
      )
      .slice(0, 10),
    "alert count",
    await page.getByRole("alert").count(),
  );
  process.exitCode = 1;
} finally {
  await browser.close();
}
