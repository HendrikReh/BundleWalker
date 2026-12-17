// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { expect, test } from "vitest";

import { metadataText, splitFrontmatter } from "./frontmatter";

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

// What PyYAML writes for these titles, which is what BundleWalker writes.
test.each([
  ["Notes", "title: Notes"],
  ["Agents: an overview", "title: 'Agents: an overview'"],
  ["It's a 'quoted' thing: yes", "title: 'It''s a ''quoted'' thing: yes'"],
  ["  spaces  ", "title: '  spaces  '"],
  ["a\\b", "title: a\\b"],
  ["\u0007bell", 'title: "\\abell"'],
  [
    "A long description that does not fit into the eighty characters of one line of YAML and goes on for a while, with words.",
    "title: A long description that does not fit into the eighty characters of one line\n  of YAML and goes on for a while, with words.",
  ],
  [
    "It's long: a description that does not fit into the eighty characters of one line of YAML and goes on for a while.",
    "title: 'It''s long: a description that does not fit into the eighty characters of\n  one line of YAML and goes on for a while.'",
  ],
  [
    "Tab\tand\u2028sep and a very long text that has to be folded by the writer because it is longer than eighty characters",
    'title: "Tab\\tand\\Lsep and a very long text that has to be folded by the writer because\\\n  \\ it is longer than eighty characters"',
  ],
])("reads the title %j", (title, line) => {
  expect(metadataText(`type: Topic\n${line}\ntags:\n- title: x`, "title")).toBe(
    title,
  );
});

test.each([
  ["no metadata", null],
  ["metadata without it", "type: Topic"],
  ["an empty value", "title:\ntype: Topic"],
  ["a block", "title: |\n  Two\n  lines"],
  ["a list", "title: [a, b]"],
  ["a quote that does not end", "title: 'Agents"],
  ["an unknown escape", 'title: "\\q"'],
  ["a key inside of another", "sources:\n- id: '1'\n  title: Notes"],
])("reads no title from %s", (_case, metadata) => {
  expect(metadataText(metadata, "title")).toBeNull();
});
