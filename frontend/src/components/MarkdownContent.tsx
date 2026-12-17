// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ComponentPropsWithoutRef, ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import { Link } from "react-router";
import remarkGfm from "remark-gfm";

import { citationId } from "./citations";
import { classifyLink, resolvedHref } from "./links";
import type { MarkdownNode } from "./markdownTree";

const LEADING_TITLE = /^\s*#[ \t]+([^\r\n]*?)[ \t]*#*[ \t]*(?:\r?\n|$)/;

/** Drop a leading level-one heading that only repeats the title shown above. */
function withoutRepeatedTitle(markdown: string, title: string): string {
  const match = LEADING_TITLE.exec(markdown);
  if (match === null) return markdown;
  const heading = (match[1] ?? "").trim().toLowerCase();
  return heading === title.trim().toLowerCase()
    ? markdown.slice(match[0].length)
    : markdown;
}

const MARKER = /\[(\d{1,4})\]/u;

/** Turn each marker such as `[1]` that has a citation into a link to it. */
function withCitationLinks(
  node: MarkdownNode,
  cited: ReadonlySet<number>,
): MarkdownNode {
  if (node.children === undefined || node.type.startsWith("link")) return node;
  return {
    ...node,
    children: node.children.flatMap((child) =>
      child.type === "text"
        ? linkMarkers(child.value ?? "", cited)
        : [withCitationLinks(child, cited)],
    ),
  };
}

function linkMarkers(
  text: string,
  cited: ReadonlySet<number>,
): readonly MarkdownNode[] {
  // The numbers stand at the odd places, between the texts around them.
  return text.split(MARKER).map((part, index): MarkdownNode => {
    if (index % 2 === 0) return { type: "text", value: part };
    const marker = { type: "text", value: `[${part}]` };
    if (!cited.has(Number(part))) return marker;
    return {
      type: "link",
      url: `#${citationId(Number(part))}`,
      data: {
        hProperties: {
          className: ["citation-marker"],
          ariaLabel: `Citation ${Number(part)}`,
        },
      },
      children: [marker],
    };
  });
}

export function MarkdownContent({
  markdown,
  repeatedTitle,
  cited,
  onFollow,
  onCitation,
  targets,
}: {
  readonly markdown: string;
  readonly onFollow?: (target: string) => void;
  readonly onCitation?: (label: string) => void;
  readonly targets?: ReadonlyMap<string, string>;
  /** The title already rendered above this content, if any. */
  readonly repeatedTitle?: string;
  /** The numbers of the citations that are shown beside this content, if any. */
  readonly cited?: readonly number[];
}) {
  const content =
    repeatedTitle === undefined
      ? markdown
      : withoutRepeatedTitle(markdown, repeatedTitle);
  return (
    <div className="markdown-content">
      <ReactMarkdown
        remarkPlugins={[
          remarkGfm,
          () => (tree: MarkdownNode) =>
            withCitationLinks(tree, new Set(cited)) as never,
        ]}
        components={{
          a: ({ href, ...props }) => {
            if (onFollow) {
              const label = href?.match(
                /^#(?:citation-|(?:user-content-)?fn-)(.+)$/u,
              )?.[1];
              if (label && onCitation)
                return (
                  <button
                    className="link-button"
                    aria-label={"Trace citation " + label}
                    onClick={() => onCitation(label)}
                  >
                    {props.children}
                  </button>
                );
              const target = targets?.get(href ?? "");
              return target ? (
                <button
                  className="link-button"
                  onClick={() => onFollow(target)}
                >
                  {props.children}
                </button>
              ) : (
                <span title={href}>{props.children}</span>
              );
            }
            return <SafeLink {...props} href={resolvedHref(href, targets)} />;
          },
          img: ({ alt }) => <span>{alt}</span>,
          h1: "h2",
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}

/** A link of a document, rendered by where it leads. */
export function SafeLink({
  href,
  children,
  title,
  className,
  "aria-label": label,
}: ComponentPropsWithoutRef<"a"> & {
  readonly children?: ReactNode;
  readonly node?: unknown;
}) {
  const link =
    href === undefined ? { kind: "unsafe" as const } : classifyLink(href);
  if (link.kind === "unsafe") {
    return <span>{children}</span>;
  }
  if (link.kind === "external") {
    return (
      <a
        href={link.href}
        title={title}
        target="_blank"
        rel="noopener noreferrer"
      >
        {children} <span className="external-label">(external)</span>
      </a>
    );
  }
  if (link.kind === "concept") {
    return (
      <Link to={link.href} title={title}>
        {children}
      </Link>
    );
  }
  return (
    <a href={link.href} title={title} className={className} aria-label={label}>
      {children}
    </a>
  );
}
