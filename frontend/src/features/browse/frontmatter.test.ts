// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

import { expect, test } from "vitest";

import { splitFrontmatter } from "./frontmatter";

test("takes the metadata off a page", () => {
  expect(
    splitFrontmatter("---\ntype: Topic\ntags:\n- a\n---\n\n# Agents\n"),
  ).toEqual({
    metadata: "type: Topic\ntags:\n- a",
    text: "\n# Agents\n",
  });
});

test("takes the metadata off a page with Windows line ends", () => {
  expect(splitFrontmatter("---\r\ntype: Topic\r\n---\r\nAgents\r\n")).toEqual({
    metadata: "type: Topic\r",
    text: "Agents\r\n",
  });
});

test("ends the metadata at the first line of three dashes", () => {
  expect(
    splitFrontmatter(
      "---\ntitle: --- no end\nnote: ---\n----\n---\nOne\n\n---\n\nTwo\n",
    ),
  ).toEqual({
    metadata: "title: --- no end\nnote: ---\n----",
    text: "One\n\n---\n\nTwo\n",
  });
});

test.each([
  ["without metadata", "# Agents\n\n---\n\nTwo\n\n---\n"],
  ["with metadata that does not end", "---\ntype: Topic\n"],
  ["without content", ""],
])("leaves a page %s as it is", (_description, page) => {
  expect(splitFrontmatter(page)).toEqual({ metadata: null, text: page });
});
