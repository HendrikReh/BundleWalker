// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { describe, expect, test } from "vitest";

import { readCitations } from "./citations";

describe("readCitations", () => {
  test("takes a complete section off the text", () => {
    const { text, citations } = readCitations(
      "# Notes\n\nA claim [1], another [2].\n\n# Citations\n\n" +
        "[1] [Browser notes](/sources/0f93-notes.md) — raw lines 1–3\n" +
        "[2] [A \\[draft\\] of `x`](/topics/agents.md)\n",
    );

    expect(text).toBe("# Notes\n\nA claim [1], another [2].\n\n");
    expect(citations).toEqual([
      {
        number: 1,
        title: "Browser notes",
        href: "/sources/0f93-notes.md",
        lines: "1–3",
        source: "[1] [Browser notes](/sources/0f93-notes.md) — raw lines 1–3",
      },
      {
        number: 2,
        title: "A [draft] of `x`",
        href: "/topics/agents.md",
        lines: null,
        source: "[2] [A \\[draft\\] of `x`](/topics/agents.md)",
      },
    ]);
  });

  test.each([
    ["no heading", "Text [1].\n"],
    [
      "another sentence",
      "Text.\n\n# Citations\n\n[1] [A](/topics/a.md)\nSee.\n",
    ],
    ["a number twice", "# Citations\n\n[1] [A](/a.md)\n[1] [B](/b.md)\n"],
    ["nothing below the heading", "Text.\n\n# Citations\n"],
    [
      "a later section",
      "# Citations\n\n[1] [A](/topics/a.md)\n\n# More\n\nText.\n",
    ],
    [
      "a heading in a code block",
      "```\n# Citations\n\n[1] [A](/topics/a.md)\n",
    ],
    ["a heading of another level", "## Citations\n\n[1] [A](/topics/a.md)\n"],
  ])("leaves the text as it is with %s", (_case, text) => {
    expect(readCitations(text)).toEqual({ text, citations: [] });
  });
});
