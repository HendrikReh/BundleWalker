// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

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
