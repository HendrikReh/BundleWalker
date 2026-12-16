// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

interface PageParts {
  /** The YAML as it is in the file, or `null` for a page without any. */
  readonly metadata: string | null;
  readonly text: string;
}

/** Take the metadata off a page: what is between its first two lines of three dashes. */
export function splitFrontmatter(page: string): PageParts {
  const lines = page.split("\n");
  const end = lines.findIndex((line, index) => index > 0 && isFence(line));
  if (end === -1 || !isFence(lines[0] ?? ""))
    return { metadata: null, text: page };
  return {
    metadata: lines.slice(1, end).join("\n"),
    text: lines.slice(end + 1).join("\n"),
  };
}

function isFence(line: string): boolean {
  return line === "---" || line === "---\r";
}

/**
 * Read one line of text, such as the title, from the metadata of a page.
 *
 * This knows the three ways in which YAML writes a short text, and the line breaks that its
 * writer adds to a long one. For anything else the answer is `null`, and the caller shows
 * something it is sure of instead.
 */
export function metadataText(
  metadata: string | null,
  key: "title" | "type" | "description",
): string | null {
  const lines = (metadata ?? "").split(/\r?\n/u);
  const first = lines.findIndex((line) => line.startsWith(`${key}:`));
  if (first === -1) return null;
  let end = first + 1;
  while (end < lines.length && /^(?:[ \t]|$)/u.test(lines[end] ?? "")) end += 1;
  const value = lines
    .slice(first, end)
    .join("\n")
    .slice(key.length + 1)
    .trim();
  if (value.startsWith("'")) {
    const quoted = /^'((?:[^']|'')*)'$/u.exec(value);
    return quoted === null
      ? null
      : unfolded(quoted[1] ?? "").replaceAll("''", "'");
  }
  if (value.startsWith('"')) {
    const quoted = /^"((?:[^"\\]|\\[^])*)"$/u.exec(value);
    return quoted === null ? null : unescaped(quoted[1] ?? "");
  }
  return value === "" || /^[|>&*!%@`[\]{}#,?-]/u.test(value)
    ? null
    : unfolded(value);
}

/** Undo the folding of a long line: one break is a space, and each more is a break. */
function unfolded(value: string): string {
  return value.replace(/[ \t]*\n\s*/gu, (fold) => {
    const breaks = fold.split("\n").length - 1;
    return breaks === 1 ? " " : "\n".repeat(breaks - 1);
  });
}

const ESCAPES: Readonly<Record<string, string>> = {
  "0": "\0",
  a: "\u0007",
  b: "\b",
  t: "\t",
  n: "\n",
  v: "\v",
  f: "\f",
  r: "\r",
  e: "\u001b",
  " ": " ",
  '"': '"',
  "/": "/",
  "\\": "\\",
  N: "\u0085",
  _: "\u00a0",
  L: "\u2028",
  P: "\u2029",
};

function unescaped(value: string): string | null {
  let known = true;
  const text = unfolded(value.replace(/\\\n[ \t]*/gu, "")).replace(
    /\\(?:x([0-9A-Fa-f]{2})|u([0-9A-Fa-f]{4})|U(00(?:0[0-9A-Fa-f]|10)[0-9A-Fa-f]{4})|([^]))/gu,
    (_escape, x?: string, u?: string, long?: string, letter?: string) => {
      const code = x ?? u ?? long;
      if (code !== undefined) return String.fromCodePoint(parseInt(code, 16));
      const character = ESCAPES[letter ?? ""];
      if (character === undefined) known = false;
      return character ?? "";
    },
  );
  return known ? text : null;
}
