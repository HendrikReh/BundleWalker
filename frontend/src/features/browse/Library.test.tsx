// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import {
  bundleLink,
  bundleOf,
  bundlePage,
  DIGEST,
  evidenceItem,
} from "../../test/bundle";
import {
  renderCockpit,
  requestsTo,
  serve,
  WORKSPACE,
} from "../../test/cockpit";

function summary(id: string, type = "Topic") {
  return {
    concept_id: id,
    type,
    title: id.toUpperCase(),
    description: "",
    tags: [],
  };
}
function concept(id: string, type = "Topic") {
  return {
    ...summary(id, type),
    markdown: `# ${id.toUpperCase()}\n\nText of ${id}.\n`,
    digest: DIGEST,
  };
}

const snapshot = bundleOf([
  bundlePage("alpha", { links: [bundleLink("body", "beta")] }),
  bundlePage("beta", { trust: "unverified", current: 0 }),
  bundlePage("gamma", { type: "Entity", freshness: "stale" }),
]);

const answers = {
  "/api/v1/workspace": {
    ...WORKSPACE,
    concept_counts: { Topic: 2, Entity: 1 },
  },
  "/api/v1/concepts": {
    items: [summary("alpha"), summary("beta"), summary("gamma", "Entity")],
    next_cursor: null,
  },
  "/api/v1/concepts/alpha": concept("alpha"),
  "/api/v1/concepts/beta": concept("beta"),
  "/api/v1/explorer": snapshot,
};

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  serve(answers);
});

afterEach(() => vi.unstubAllGlobals());

const listed = () =>
  within(screen.getByRole("navigation", { name: "Pages" }))
    .queryAllByRole("listitem")
    .map((item) => item.querySelector("a")?.textContent);

test("a type narrows the list without a search", async () => {
  const user = userEvent.setup();
  renderCockpit();
  await screen.findByRole("link", { name: "ALPHA" });
  expect(requestsTo("/api/v1/explorer")).toHaveLength(0);

  await user.selectOptions(screen.getByRole("combobox", { name: "Type" }), [
    "Entity",
  ]);

  await waitFor(() => expect(listed()).toEqual(["GAMMA"]));
  await user.click(screen.getByRole("button", { name: "Show all pages" }));
  await waitFor(() => expect(listed()).toHaveLength(3));
});

test("a filter by state looks at every page", async () => {
  const user = userEvent.setup();
  renderCockpit();
  await screen.findByRole("link", { name: "ALPHA" });

  await user.click(screen.getByRole("button", { name: "More filters" }));
  await user.selectOptions(screen.getByRole("combobox", { name: "Checked" }), [
    "Not checked yet",
  ]);

  await waitFor(() => expect(listed()).toEqual(["BETA"]));
});

test("Health hands over a filter, and the list says which", async () => {
  renderCockpit("/browse?show=overdue");

  await waitFor(() => expect(listed()).toEqual(["GAMMA"]));
  expect(screen.getByText("1 page: Review overdue")).toBeTruthy();
});

test("ten results are the best ten, and every match is one step away", async () => {
  const many = Array.from({ length: 12 }, (_, i) => `note-${i}`);
  serve({
    ...answers,
    "/api/v1/concepts/search?query=text": {
      items: many.slice(0, 10).map((id) => summary(id)),
    },
    "/api/v1/explorer": bundleOf([
      ...many.map((id) => bundlePage(id)),
      bundlePage("other", { body: "Nothing." }),
    ]),
  });
  const user = userEvent.setup();
  renderCockpit();
  await user.type(
    await screen.findByRole("searchbox", { name: "Search pages" }),
    "text{Enter}",
  );

  await screen.findByText("The 10 best matches for “text”");
  await user.click(screen.getByRole("button", { name: "Show every match" }));

  await waitFor(() => expect(listed()).toHaveLength(12));
  expect(screen.getByText("12 matches for “text”")).toBeTruthy();
});

test("emptying the search field brings the whole list back", async () => {
  serve({
    ...answers,
    "/api/v1/concepts/search?query=beta": { items: [summary("beta")] },
  });
  const user = userEvent.setup();
  renderCockpit();
  const field = await screen.findByRole("searchbox", { name: "Search pages" });
  await user.type(field, "beta{Enter}");
  await waitFor(() => expect(listed()).toEqual(["BETA"]));

  await user.clear(field);

  await waitFor(() => expect(listed()).toHaveLength(3));
});

test("an empty workspace gets the steps to its first answer", async () => {
  serve({
    ...answers,
    "/api/v1/workspace": { ...WORKSPACE, concept_counts: {} },
    "/api/v1/concepts": { items: [], next_cursor: null },
  });
  renderCockpit();

  const steps = await screen.findByRole("list", { name: "First steps" });
  expect(
    within(steps)
      .getAllByRole("listitem")
      .map((item) => item.querySelector("strong")?.textContent),
  ).toEqual(["Add a source", "Review the proposal", "Read and ask"]);
});

test("a page says its state in words, without the snapshot of the bundle", async () => {
  serve({
    ...answers,
    "/api/v1/evidence": {
      items: [
        evidenceItem("alpha", {
          trust: "human-reviewed",
          freshness: "stale",
          status: "deprecated",
          successor: "beta",
        }),
      ],
    },
  });
  renderCockpit("/browse/alpha");

  const state = await screen.findByRole("list", { name: "State of this page" });
  expect(
    within(state)
      .getAllByRole("listitem")
      .map((item) => item.textContent),
  ).toEqual(["Checked by a person", "Review overdue", "Replaced by beta"]);
  expect(
    within(state).getByRole("link", { name: "beta" }).getAttribute("href"),
  ).toBe("/browse/beta");
  expect(requestsTo("/api/v1/explorer")).toHaveLength(0);
});

test("the state of another revision is not shown", async () => {
  serve({
    ...answers,
    "/api/v1/evidence": {
      items: [
        evidenceItem("alpha", {
          digest: "f".repeat(64),
          trust: "human-reviewed",
        }),
      ],
    },
  });
  renderCockpit("/browse/alpha");

  await screen.findByText(
    "This page has changed since you opened it. Reload to see its state.",
  );
  expect(screen.queryByText("Checked by a person")).toBeNull();
});

test("Connections and Evidence are views of the same page", async () => {
  const user = userEvent.setup();
  renderCockpit("/browse/beta");
  await screen.findByText("Text of beta.");

  await user.click(screen.getByRole("link", { name: "Connections" }));
  const backlink = await screen.findByRole("button", { name: /ALPHA/ });
  expect(screen.getByTestId("address").textContent).toBe(
    "/browse/beta?view=connections",
  );
  await user.click(backlink);
  expect(screen.getByTestId("address").textContent).toBe(
    "/browse/alpha?view=connections",
  );

  await user.click(screen.getByRole("link", { name: "Evidence" }));
  await screen.findByRole("heading", { name: "Checks of this page" });
});

test("an action opens its form above the page, and the reviewer is asked once", async () => {
  const user = userEvent.setup();
  renderCockpit("/browse/alpha");
  await screen.findByText("Text of alpha.");
  expect(requestsTo("/api/v1/explorer")).toHaveLength(0);

  await user.click(screen.getByRole("button", { name: "Verify" }));
  await user.type(
    await screen.findByRole("textbox", { name: "Your reviewer ID" }),
    "alex",
  );
  expect(screen.getByRole("button", { name: "Prepare proposal" })).toBeTruthy();
  expect(screen.getByText("Text of alpha.")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Cancel" }));

  await user.click(screen.getByRole("button", { name: "Edit" }));
  const author = await screen.findByRole("textbox", { name: "Your author ID" });
  expect((author as HTMLInputElement).value).toBe("alex");
});

test("a waiting proposal takes the place of the actions", async () => {
  serve({
    ...answers,
    "/api/v1/workspace": {
      ...WORKSPACE,
      pending_review: {
        review_id: "a".repeat(32),
        kind: "ingestion",
        status: "pending",
        summary: "Notes",
      },
    },
  });
  renderCockpit("/browse/alpha");

  await screen.findByRole("link", { name: "Decide on the waiting proposal" });
  expect(screen.queryByRole("button", { name: "Verify" })).toBeNull();
});
