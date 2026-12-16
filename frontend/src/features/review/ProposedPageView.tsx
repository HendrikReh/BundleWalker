// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ComponentPropsWithoutRef } from "react";
import ReactMarkdown from "react-markdown";

import type { MarkdownNode } from "../../components/markdownTree";
import type { PageChange } from "./pageChanges";
import type {
  CitationChange,
  ProposedPage,
  TextVersions,
} from "./proposedPage";

const CHANGE_LABELS: Readonly<Record<PageChange["change"], string | null>> = {
  none: null,
  reworded: "Reworded",
  changed: "Changed",
  added: "Added",
  removed: "Removed",
  markup: "Markup changed",
};

/** A page as it would be after the proposal. Nothing in it can be followed or loaded. */
export function ProposedPageView({
  page,
  conceptId,
  isNew,
  onShowDiff,
}: {
  readonly page: ProposedPage;
  /** What to call a page that has no title. */
  readonly conceptId: string;
  readonly isNew: boolean;
  readonly onShowDiff: () => void;
}) {
  const { title, description, changes, citations, metadataLines } = page;
  const sameText =
    !isNew &&
    changes.every(({ change }) => change === "none") &&
    citations.every(({ change }) => change === "none");
  return (
    <article className="proposed-page" aria-label="Proposed page">
      <div className="proof-row">
        <span className="proof-label">{isNew ? "New" : "Changed"}</span>
        <header>
          <h2>
            {title.before === null && title.after === null ? (
              conceptId
            ) : (
              <Versions {...title} />
            )}
          </h2>
          {description.before === null && description.after === null ? null : (
            <p className="page-lead">
              <Versions {...description} />
            </p>
          )}
        </header>
      </div>
      {changes.map(({ change, nodes }, index) => (
        <div className="proof-row" data-change={change} key={index}>
          {CHANGE_LABELS[change] === null ? null : (
            <span className="proof-label">{CHANGE_LABELS[change]}</span>
          )}
          <ProposedText nodes={nodes} />
        </div>
      ))}
      {citations.length === 0 ? null : <ProposedCitations items={citations} />}
      {sameText || metadataLines > 0 ? (
        <p className="proof-note">
          {sameText ? "The text of this page does not change. " : null}
          {metadataLines > 0 ? (
            <>
              Not shown here: {metadataLines} changed metadata{" "}
              {metadataLines === 1 ? "line" : "lines"}.{" "}
              <button
                type="button"
                className="link-button"
                onClick={onShowDiff}
              >
                See {metadataLines === 1 ? "it" : "them"} in the exact diff
              </button>
            </>
          ) : null}
        </p>
      ) : null}
    </article>
  );
}

/** One line of the metadata, with the old one in front if it changes. */
function Versions({ before, after }: TextVersions) {
  if (before === after) return <>{after}</>;
  return (
    <>
      {before === null ? null : (
        <del className="proposed-removal">{before}</del>
      )}{" "}
      {after === null ? null : <ins>{after}</ins>}
    </>
  );
}

function ProposedCitations({
  items,
}: {
  readonly items: readonly CitationChange[];
}) {
  return (
    <div className="proof-row proof-row--citations">
      <div>
        <h3>Citations</h3>
        <ul aria-label="Citations">
          {items.map(({ change, citation }) => (
            <li key={`${change}-${citation.number}`} data-change={change}>
              [{citation.number}] {citation.title}{" "}
              {citation.lines === null ? null : (
                <>
                  <span className="citation-lines">
                    raw lines {citation.lines}
                  </span>{" "}
                </>
              )}
              <span className="proposed-address">{citation.href}</span>
              {change === "none" ? null : (
                <>
                  {" "}
                  <span className="proof-label">{CHANGE_LABELS[change]}</span>
                </>
              )}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

function ProposedText({ nodes }: { readonly nodes: readonly MarkdownNode[] }) {
  return (
    <div className="markdown-content">
      <ReactMarkdown
        remarkPlugins={[
          () => () => ({ type: "root", children: nodes }) as never,
        ]}
        // The address of a link becomes text and never an attribute, so it is shown as it is.
        urlTransform={(url) => url}
        components={{
          a: ProposedLink,
          img: ProposedImage,
          h1: "h3",
          h2: "h3",
          h3: "h4",
          h4: "h5",
          h5: "h6",
        }}
      >
        {""}
      </ReactMarkdown>
    </div>
  );
}

function ProposedLink({
  href,
  title,
  children,
}: ComponentPropsWithoutRef<"a">) {
  return (
    <>
      <span className="proposed-link">{children}</span>
      {children === href ? null : <Address value={href} title={title} />}
    </>
  );
}

function ProposedImage({ src, alt, title }: ComponentPropsWithoutRef<"img">) {
  return (
    <>
      <span className="proposed-link">Image: {alt || "no description"}</span>
      <Address
        value={typeof src === "string" ? src : undefined}
        title={title}
      />
    </>
  );
}

function Address({
  value,
  title,
}: {
  readonly value: string | undefined;
  readonly title: string | undefined;
}) {
  return (
    <>
      {" "}
      <span className="proposed-address">
        {value || "no address"}
        {title ? ` “${title}”` : null}
      </span>
    </>
  );
}
