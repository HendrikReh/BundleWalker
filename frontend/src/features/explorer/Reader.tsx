// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { BundlePage, WebBundleResponse } from "../../api/contracts";
import { MarkdownContent } from "../../components/MarkdownContent";
import { Connections, Original } from "./Connections";
import { Maintenance } from "./Maintenance";

export type Citation = { id: string; label: string };
type Shared = {
  data: WebBundleResponse;
  page: BundlePage;
  pages: ReadonlyMap<string, BundlePage>;
  managed: boolean;
  follow: (id: string) => void;
  accepts: (p: BundlePage) => boolean;
};
type Traced = {
  citation: Citation | undefined;
  trace: (citation?: Citation) => void;
};

/** One concept, seen as its text, its evidence or its place in the graph. */
export function Reader({
  data,
  page,
  pages,
  managed,
  mode,
  follow,
  focus,
  accepts,
  ...traced
}: Shared &
  Traced & {
    mode: "Reader" | "Graph" | "Evidence";
    focus: (id: string) => void;
  }) {
  return (
    <article>
      <div className="x-meta">
        {page.type} · {page.id}.md
      </div>
      <h2>{page.title}</h2>
      <div className="x-flags">
        {[page.trust, page.freshness, page.status].map((s, i) => (
          <span key={i} data-tone={s}>
            {s}
          </span>
        ))}
      </div>
      {page.links
        .filter((l) => l.field === "superseded_by")
        .map((l) => (
          <p key={l.target}>
            Replaced by{" "}
            <button className="link-button" onClick={() => follow(l.target)}>
              {pages.get(l.target)?.title ?? l.target}
            </button>
          </p>
        ))}
      {managed && mode === "Reader" && (
        <Maintenance page={page} pages={data.pages} follow={follow} />
      )}
      {mode === "Reader" && (
        <Text
          {...{ data, page, pages, managed, follow, accepts }}
          {...traced}
        />
      )}
      {mode === "Evidence" && <Verification page={page} managed={managed} />}
      <Connections
        page={page}
        pages={pages}
        managed={managed}
        mode={mode}
        follow={follow}
        focus={focus}
        accepts={accepts}
      />
    </article>
  );
}

function Text({
  data,
  page,
  pages,
  managed,
  follow,
  accepts,
  citation,
  trace,
}: Shared & Traced) {
  return (
    <>
      <div className={citation?.id === page.id ? "x-trace" : ""}>
        <MarkdownContent
          markdown={page.body}
          cited={page.links
            .filter((l) => l.field === "citation" && l.label)
            .map((l) => Number(l.label))}
          onCitation={(label) => trace({ id: page.id, label })}
          repeatedTitle={page.title}
          onFollow={follow}
          targets={new Map(page.links.map((e) => [e.href, e.target]))}
        />
        {citation?.id === page.id && (
          <aside key={citation.label} className="card">
            <button className="link-button" onClick={() => trace(undefined)}>
              Close evidence
            </button>
            <h3>Citation {citation.label}</h3>
            <Connections
              mode="Evidence"
              page={{
                ...page,
                links: page.links.filter(
                  (l) =>
                    l.label?.toLowerCase() === citation.label.toLowerCase(),
                ),
              }}
              pages={pages}
              managed={managed}
              follow={follow}
              focus={follow}
              accepts={accepts}
            />
          </aside>
        )}
      </div>
      <details>
        <summary>Metadata</summary>
        <pre>{page.metadata}</pre>
      </details>
      {data.issues
        .filter((i) => i.path === page.id + ".md")
        .map((i, n) => (
          <p key={n} className="notice notice--warning">
            {i.code} · {i.message}
          </p>
        ))}
    </>
  );
}

function Verification({
  page,
  managed,
}: {
  page: BundlePage;
  managed: boolean;
}) {
  return (
    <>
      <h3>Verification history</h3>
      {page.bound ? (
        <p>The verification digest matches this revision.</p>
      ) : page.current > 0 ? (
        <p className="notice notice--warning">
          Timestamp only. Verify this revision to bind the check to its content.
        </p>
      ) : page.historical > 0 ? (
        <p className="notice notice--warning">
          No current check covers this revision. Review the content again.
        </p>
      ) : null}
      <p>
        {page.current} current · {page.historical} past{" "}
        {page.deadline && " · Review by " + page.deadline}
      </p>
      <ul>
        {page.verifications.map((v, i) => (
          <li key={i}>{v}</li>
        ))}
      </ul>
      {page.sources.length > 0 && (
        <details>
          <summary>Source references</summary>
          <ul>
            {page.sources.map((v, i) => (
              <li key={i}>{v}</li>
            ))}
          </ul>
        </details>
      )}
      {managed && page.type === "Source" && <Original page={page} start={1} />}
    </>
  );
}
