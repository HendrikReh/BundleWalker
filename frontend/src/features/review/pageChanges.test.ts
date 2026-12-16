// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { describe, expect, test } from "vitest";

import type { MarkdownNode } from "../../components/markdownTree";
import { comparePageText } from "./pageChanges";

/** Write a tree as text, with [+added+] and [-removed-] around what is marked. */
function written(node: MarkdownNode): string {
  const inner =
    node.value ?? (node.children ?? []).map((child) => written(child)).join("");
  if (node.type === "insertedText") return `[+${inner}+]`;
  if (node.type === "removedText") return `[-${inner}-]`;
  if (node.type === "listItem") return `(${inner})`;
  return inner;
}

function changes(before: string | null, after: string) {
  return comparePageText(before, after).map(({ change, nodes }) => [
    change,
    nodes.map((node) => written(node)).join("|"),
  ]);
}

describe("comparePageText", () => {
  test("shows a new page without marks", () => {
    expect(changes(null, "# Notes\n\nEvidence [1].\n")).toEqual([
      ["none", "Notes|Evidence [1]."],
    ]);
  });

  test("marks the words that change in a paragraph", () => {
    expect(
      changes(
        "First.\n\nA host such as MCP makes tools available.\n",
        "First.\n\nA host such as MCP offers the same tools available.\n",
      ),
    ).toEqual([
      ["none", "First."],
      [
        "reworded",
        "A host such as MCP [-makes-][+offers the same+] tools available.",
      ],
    ]);
  });

  test("labels whole paragraphs that come and go", () => {
    expect(changes("One.\n\nTwo.\n", "Two.\n\nThree new words.\n")).toEqual([
      ["removed", "[-One.-]"],
      ["none", "Two."],
      ["added", "[+Three new words.+]"],
    ]);
  });

  test("does not mark words of two paragraphs that share little", () => {
    expect(
      changes(
        "Agents use tools.\n",
        "The weather was cold in the north of Norway.\n",
      ),
    ).toEqual([
      ["removed", "[-Agents use tools.-]"],
      ["added", "[+The weather was cold in the north of Norway.+]"],
    ]);
  });

  test("marks the items of a list, not the list", () => {
    expect(
      changes(
        "- one thing\n- two things\n- three things\n",
        "- one thing\n- two good things\n- four new animals here\n",
      ),
    ).toEqual([
      [
        "changed",
        "(one thing)(two [+good+] things)([-three things-])([+four new animals here+])",
      ],
    ]);
  });

  test("marks a link whose address alone changes", () => {
    expect(
      changes(
        "Read [the guide](/topics/a.md) first.\n",
        "Read [the guide](/topics/b.md) first.\n",
      ),
    ).toEqual([["reworded", "Read [-the guide-][+the guide+] first."]]);
  });

  test("marks a link whose definition alone changes", () => {
    expect(
      changes(
        "Read [the guide][g] first.\n\n[g]: https://example.com/a\n",
        "Read [the guide][g] first.\n\n[g]: https://example.com/b\n",
      ),
    ).toEqual([
      [
        "reworded",
        "Read [-the guide-][+the guide+] first.|[g]: https://example.com/[-a-][+b+]",
      ],
    ]);
  });

  test("says so when a change has no look of its own", () => {
    expect(changes("## Agents\n", "### Agents\n")).toEqual([
      ["markup", "Agents"],
    ]);
    expect(changes("Use *tools*.\n", "Use _tools_.\n")).toEqual([
      ["markup", "Use tools."],
    ]);
  });

  test("shows a changed table and a changed code block as old and new", () => {
    expect(changes("```\na = 1\n```\n", "```\na = 2\n```\n")).toEqual([
      ["removed", "a = 1"],
      ["added", "a = 2"],
    ]);
  });

  test("shows what stands behind the fence of a code block", () => {
    expect(changes(null, "```python title=x\na = 1\n```\n")).toEqual([
      ["none", "python title=xa = 1"],
    ]);
    expect(changes("```js\na = 1\n```\n", "```python\na = 1\n```\n")).toEqual([
      ["removed", "jsa = 1"],
      ["added", "pythona = 1"],
    ]);
  });

  test("frames code that comes and goes inside of a list", () => {
    const [list] = comparePageText(
      "- one step of many\n",
      "- one step of many\n\n  ```sh\n  ls\n  ```\n",
    );

    expect(list?.change).toBe("changed");
    expect(JSON.stringify(list?.nodes)).toContain('"type":"insertedBlock"');
  });

  test("writes definitions and footnotes out", () => {
    expect(
      changes(
        null,
        'Text[^n].\n\n[^n]: A note.\n\n[g]: https://example.com "Title"\n',
      ),
    ).toEqual([
      ["none", 'Text[^n].|[^n]: A note.|[g]: https://example.com "Title"'],
    ]);
  });

  test("compares very long paragraphs without comparing every word", () => {
    const long = (word: string) =>
      Array.from({ length: 5_000 }, (_, index) => `${word}${index}`).join(" ");

    expect(
      comparePageText(`${long("a")}\n`, `${long("b")}\n`).map(
        ({ change }) => change,
      ),
    ).toEqual(["removed", "added"]);
  });
});
