// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { resolvedHref, classifyLink } from "./links";
import type { MarkdownNode } from "./markdownTree";
import { nodeText, parseMarkdown } from "./markdownTree";

/** A link of a text to a concept, with the first words that the text uses for it. */
export interface ConceptLink {
  readonly href: string;
  readonly text: string;
}

/** The concepts that a text links to, each one once, in the order of the text. */
export function conceptLinks(
  markdown: string,
  targets?: ReadonlyMap<string, string>,
): readonly ConceptLink[] {
  const links = new Map<string, ConceptLink>();
  function visit(node: MarkdownNode) {
    const href =
      node.type === "link" ? (resolvedHref(node.url, targets) ?? "") : "";
    const target = classifyLink(href);
    const text = nodeText(node);
    if (target.kind === "concept" && text !== "" && !links.has(target.href))
      links.set(target.href, { href, text });
    if (node.type === "image" || node.type === "footnoteDefinition") return;
    for (const child of node.children ?? []) visit(child);
  }
  visit(parseMarkdown(markdown));
  return [...links.values()];
}
