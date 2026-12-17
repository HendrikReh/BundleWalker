// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";

/** A node of a parsed Markdown text: what the cockpit uses of an mdast node. */
export interface MarkdownNode {
  readonly type: string;
  readonly value?: string;
  readonly depth?: number;
  readonly url?: string;
  readonly title?: string | null;
  readonly alt?: string | null;
  readonly lang?: string | null;
  readonly meta?: string | null;
  readonly identifier?: string;
  readonly label?: string | null;
  readonly children?: readonly MarkdownNode[];
  readonly data?: {
    readonly hName?: string;
    readonly hProperties?: Readonly<Record<string, unknown>>;
  };
  readonly position?: {
    readonly start: { readonly offset?: number };
    readonly end: { readonly offset?: number };
  };
}

/**
 * Parse a text into the same tree that the cockpit renders.
 *
 * The renderer does not export its parser, but it is a plain function and shows the tree to
 * its plugins. Reading the tree there needs no second parser that could disagree with it.
 */
export function parseMarkdown(markdown: string): MarkdownNode {
  let parsed: MarkdownNode = { type: "root", children: [] };
  Markdown({
    children: markdown,
    remarkPlugins: [
      remarkGfm,
      () => (tree: MarkdownNode) => {
        parsed = tree;
      },
    ],
  });
  return parsed;
}

/** The text of a node as a reader sees it. */
export function nodeText(node: MarkdownNode): string {
  if (node.value !== undefined) return node.value;
  if (node.type === "image") return node.alt ?? "";
  return (node.children ?? []).map((child) => nodeText(child)).join("");
}
