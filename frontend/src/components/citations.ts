// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { nodeText, parseMarkdown } from "./markdownTree";

/** One line below the heading `# Citations`. */
export interface Citation {
  readonly number: number;
  readonly title: string;
  readonly href: string;
  /** The raw lines that support the claim, such as `3–11`. */
  readonly lines: string | null;
  /** The line as the page has it. */
  readonly source: string;
}

/** The element ID of a citation that is shown beside its text. */
export function citationId(number: number): string {
  return `citation-${number}`;
}

interface CitedText {
  /** The text above the citations, or all of it if they could not be taken off. */
  readonly text: string;
  readonly citations: readonly Citation[];
}

// The form that BundleWalker writes, see `okf/citations.py`.
const CITATION =
  /^\[(\d{1,4})\]\s+\[((?:\\.|[^\\\]])+)\]\(([^)\s]+)\)(?:\s+[—-]\s+raw lines (\d+)[–-](\d+))?\s*$/u;

/**
 * Take the citations off a text.
 *
 * They are taken off only if every line from the heading to the end is a citation, so a line
 * of another form stays where a reader finds it.
 */
export function readCitations(markdown: string): CitedText {
  const whole = { text: markdown, citations: [] };
  const heading = parseMarkdown(markdown).children?.find(
    (node) =>
      node.type === "heading" &&
      node.depth === 1 &&
      nodeText(node) === "Citations",
  );
  const start = heading?.position?.start.offset;
  const end = heading?.position?.end.offset;
  if (start === undefined || end === undefined) return whole;

  const citations = new Map<number, Citation>();
  for (const line of markdown.slice(end).split("\n")) {
    if (line.trim() === "") continue;
    const match = CITATION.exec(line);
    const number = Number(match?.[1]);
    if (match === null || citations.has(number)) return whole;
    const [, , title = "", href = "", first, last] = match;
    citations.set(number, {
      number,
      title: title.replace(/\\([\\[\]])/gu, "$1"),
      href,
      lines: first === undefined ? null : `${first}–${last}`,
      source: line.trimEnd(),
    });
  }
  return citations.size === 0
    ? whole
    : { text: markdown.slice(0, start), citations: [...citations.values()] };
}
