// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { renderCockpit, requestsTo, serve } from "../../test/cockpit";

const ABOUT = "/api/v1/about";
const COMMIT = "0123456789abcdef0123456789abcdef01234567";
const FACTS = {
  version: "1.2.3" as string | null,
  commit: COMMIT as string | null,
  modified: false,
  python_version: "3.13.11",
  platform: "macOS 27.3 (arm64)",
  okf_version: "0.3",
  workspace_format: 1,
};
const REPOSITORY = "https://github.com/HendrikReh/BundleWalker";

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function openAbout(facts: unknown = FACTS, address = "/browse") {
  serve({
    "/api/v1/concepts": { items: [], next_cursor: null },
    "/api/v1/bookmarks": { csrf_token: "manager", items: [] },
    ...(facts === null ? {} : { [ABOUT]: facts }),
  });
  const user = userEvent.setup();
  const view = renderCockpit(address);
  await user.click(
    await screen.findByRole("button", { name: "About BundleWalker" }),
  );
  const dialog = await screen.findByRole("dialog", {
    name: "About BundleWalker",
  });
  return { user, view, dialog: within(dialog) };
}

function fact(dialog: ReturnType<typeof within>, name: string) {
  return dialog.getByText(name).nextElementSibling?.textContent;
}

test("names version, commit, copyright and the technical facts", async () => {
  const { dialog } = await openAbout();

  expect(await dialog.findByText("1.2.3")).toBeTruthy();
  const commit = dialog.getByRole("link", { name: "0123456789ab" });
  expect(commit.getAttribute("href")).toBe(`${REPOSITORY}/commit/${COMMIT}`);
  expect(fact(dialog, "Commit")).toBe("0123456789ab");
  expect(fact(dialog, "Python")).toBe("3.13.11");
  expect(fact(dialog, "System")).toBe("macOS 27.3 (arm64)");
  expect(fact(dialog, "OKF version")).toBe("0.3");
  expect(fact(dialog, "Workspace format")).toBe("1");
  expect(dialog.getByText("Copyright © 2026 Hendrik Reh")).toBeTruthy();
  expect(
    dialog
      .getByRole("link", { name: "BundleWalker Noncommercial License 1.0" })
      .getAttribute("href"),
  ).toBe(`${REPOSITORY}/blob/v1.2.3/LICENSE`);
  expect(
    dialog
      .getByRole("link", { name: "third-party software" })
      .getAttribute("href"),
  ).toBe(`${REPOSITORY}/blob/v1.2.3/THIRD_PARTY_NOTICES.md`);
});

test("asks for the facts only when the dialog opens, and only once", async () => {
  const { user, dialog } = await openAbout();
  await dialog.findByText("1.2.3");
  expect(requestsTo(ABOUT)).toHaveLength(1);

  await user.click(dialog.getByRole("button", { name: "Close" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  await user.click(screen.getByRole("button", { name: "About BundleWalker" }));

  expect(await screen.findByText("1.2.3")).toBeTruthy();
  expect(requestsTo(ABOUT)).toHaveLength(1);
});

test("copies all facts with the full commit", async () => {
  const { user, dialog } = await openAbout({ ...FACTS, modified: true });

  await dialog.findByText("1.2.3");
  expect(fact(dialog, "Commit")).toBe("0123456789ab, with local changes");
  await user.click(dialog.getByRole("button", { name: "Copy details" }));

  expect(await navigator.clipboard.readText()).toBe(
    [
      "Version: 1.2.3",
      `Commit: ${COMMIT}, with local changes`,
      "Python: 3.13.11",
      "System: macOS 27.3 (arm64)",
      "OKF version: 0.3",
      "Workspace format: 1",
    ].join("\n"),
  );
  await waitFor(() =>
    expect(dialog.getByRole("status").textContent).toBe("Copied."),
  );
});

test("says so when the browser does not allow copying", async () => {
  const { user, dialog } = await openAbout();
  await dialog.findByText("1.2.3");
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("no"));

  await user.click(dialog.getByRole("button", { name: "Copy details" }));

  await waitFor(() =>
    expect(dialog.getByRole("status").textContent).toBe(
      "Copying failed. Select the text instead.",
    ),
  );
});

test("does not guess an unknown version or commit", async () => {
  const { dialog } = await openAbout({ ...FACTS, version: null, commit: null });

  await dialog.findByText("3.13.11");
  expect(fact(dialog, "Version")).toBe("Unknown");
  expect(fact(dialog, "Commit")).toBe("Not recorded");
  expect(
    dialog
      .getByRole("link", { name: "BundleWalker Noncommercial License 1.0" })
      .getAttribute("href"),
  ).toBe(`${REPOSITORY}/blob/master/LICENSE`);
});

test("still shows copyright and license when the facts cannot be read", async () => {
  const { dialog } = await openAbout(null);

  expect(await dialog.findByRole("alert")).toBeTruthy();
  expect(dialog.getByText("Copyright © 2026 Hendrik Reh")).toBeTruthy();
  expect(dialog.queryByRole("button", { name: "Copy details" })).toBeNull();
});

test("opens in the workspace manager too, without serious accessibility faults", async () => {
  const { view, dialog } = await openAbout(FACTS, "/workspaces");

  await dialog.findByText("1.2.3");
  const result = await axe.run(view.container, {
    rules: { "color-contrast": { enabled: false } },
  });
  expect(result.violations).toEqual([]);
});
