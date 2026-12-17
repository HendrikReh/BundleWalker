// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { describe, expect, test } from "vitest";

import { applyFileDiff, splitProposalDiff } from "./proposalDiff";

const newPage =
  "--- /dev/null\n" +
  "+++ wiki/sources/notes.md\n" +
  "@@ -0,0 +1,4 @@\n" +
  "+---\n" +
  "+title: Notes\n" +
  "+---\n" +
  "+Evidence.\n";
const changedLog =
  "--- wiki/log.md\n" +
  "+++ wiki/log.md\n" +
  "@@ -1,2 +1,3 @@\n" +
  " # Log\n" +
  "+* Entry\n" +
  " End\n";

describe("splitProposalDiff", () => {
  test("splits a proposal into its files and loses nothing", () => {
    const files = splitProposalDiff(changedLog + newPage);

    expect(files?.map(({ path, state }) => [path, state])).toEqual([
      ["log.md", "changed"],
      ["sources/notes.md", "new"],
    ]);
    expect(files?.map(({ diff }) => diff).join("")).toBe(changedLog + newPage);
  });

  test("knows a removed line that looks like a file header by the counts", () => {
    const diff =
      "--- wiki/topics/sql.md\n" +
      "+++ wiki/topics/sql.md\n" +
      "@@ -1,3 +1,2 @@\n" +
      " Keep\n" +
      "--- a comment\n" +
      "-++ more\n" +
      "+++ wiki/topics/fake.md\n" +
      changedLog;

    expect(splitProposalDiff(diff)?.map(({ path }) => path)).toEqual([
      "topics/sql.md",
      "log.md",
    ]);
  });

  test.each([
    ["text that is no diff", "Not a diff.\n"],
    ["nothing", ""],
    ["a hunk that ends early", newPage.replace("+Evidence.\n", "")],
    ["a hunk that goes on too long", `${newPage}+One more.\n`],
    [
      "a path outside of the wiki",
      newPage.replace("wiki/sources/notes.md", "raw/notes.md"),
    ],
    [
      "a file that changes its name",
      changedLog.replace("+++ wiki/log.md", "+++ wiki/other.md"),
    ],
    ["a file without a hunk", "--- wiki/a.md\n+++ wiki/a.md\n"],
  ])("refuses %s", (_case, diff) => {
    expect(splitProposalDiff(diff)).toBeNull();
  });
});

describe("applyFileDiff", () => {
  function only(diff: string) {
    const file = splitProposalDiff(diff)?.[0];
    if (file === undefined) throw new Error("the diff has no file");
    return file;
  }

  test("takes a new page from its diff alone", () => {
    const pages = applyFileDiff(only(newPage), null);

    expect(pages?.before).toBeNull();
    expect(pages?.after).toBe("---\ntitle: Notes\n---\nEvidence.\n");
    expect(
      pages?.added.map(([start, end]) => pages.after.slice(start, end)),
    ).toEqual(["---\n", "title: Notes\n", "---\n", "Evidence.\n"]);
    expect(pages?.removed).toEqual([]);
  });

  test("restores a changed page from the current one", () => {
    const current = "a\nb\nc\nd\ne\nf\ng\nh\ni\nj\n";
    const diff =
      "--- wiki/topics/a.md\n+++ wiki/topics/a.md\n" +
      "@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n" +
      "@@ -8,3 +8,4 @@\n h\n i\n+I\n j\n";

    const pages = applyFileDiff(only(diff), current);

    expect(pages?.after).toBe("a\nB\nc\nd\ne\nf\ng\nh\ni\nI\nj\n");
    expect(
      pages?.removed.map(([start, end]) => current.slice(start, end)),
    ).toEqual(["b\n"]);
  });

  test("keeps a missing newline at the end and a separator inside a line", () => {
    const diff =
      "--- wiki/topics/a.md\n+++ wiki/topics/a.md\n" +
      "@@ -1,2 +1,3 @@\n" +
      " one\u2028\n\\ No newline at end of file\n" +
      "-two\n\\ No newline at end of file\n" +
      "+two\n" +
      "+three\n\\ No newline at end of file\n";

    expect(applyFileDiff(only(diff), "one\u2028two")?.after).toBe(
      "one\u2028two\nthree",
    );
  });

  test.each([
    ["a context line", "x\nb\nc\n"],
    ["a removed line", "a\nx\nc\n"],
    ["a page that ends early", "a\n"],
  ])("refuses a current page that does not match in %s", (_case, current) => {
    const diff =
      "--- wiki/topics/a.md\n+++ wiki/topics/a.md\n" +
      "@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n";

    expect(applyFileDiff(only(diff), current)).toBeNull();
  });

  test("refuses a changed page without the current one", () => {
    expect(applyFileDiff(only(changedLog), null)).toBeNull();
  });
});
