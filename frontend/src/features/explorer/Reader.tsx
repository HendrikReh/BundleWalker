// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { BundlePage, WebBundleResponse } from "../../api/contracts";
import { MarkdownContent } from "../../components/MarkdownContent";
import { PageState } from "../../components/PageState";
import { Evidence, Graph } from "./Connections";
import { neighborsOf } from "./neighbors";
import { Verification } from "./Verification";

export type Citation = { id: string; label: string };
export type PageView = "Read" | "Connections" | "Evidence";

/** One page of a folder, seen as its text, its place between others, or its evidence. */
export function Reader({
  data,
  page,
  pages,
  view,
  follow,
  focus,
  accepts,
  citation,
  trace,
}: {
  data: WebBundleResponse;
  page: BundlePage;
  pages: ReadonlyMap<string, BundlePage>;
  view: PageView;
  follow: (id: string) => void;
  focus: (id: string) => void;
  accepts: (p: BundlePage) => boolean;
  citation: Citation | undefined;
  trace: (citation?: Citation) => void;
}) {
  const successor = page.links.find((l) => l.field === "superseded_by")?.target;
  return (
    <article className="reader-text">
      <header className="concept-header">
        <p className="concept-kind">
          {page.type} · {page.id}.md
        </p>
        <h2 className="concept-title">{page.title}</h2>
        <PageState
          {...page}
          replacement={
            successor ? (
              <button className="link-button" onClick={() => follow(successor)}>
                {pages.get(successor)?.title ?? successor}
              </button>
            ) : null
          }
        />
      </header>
      {view === "Read" ? (
        <>
          <Text {...{ page, pages, follow, citation, trace }} />
          <Neighbors page={page} pages={pages} follow={follow} />
          <details className="page-metadata">
            <summary>Metadata</summary>
            <pre>{page.metadata}</pre>
          </details>
        </>
      ) : view === "Connections" ? (
        <Graph page={page} pages={pages} focus={focus} accepts={accepts} />
      ) : (
        <div className="evidence-view">
          <Verification
            page={page}
            managed={false}
            issues={data.issues.filter((i) => i.path === `${page.id}.md`)}
          />
          <Evidence page={page} pages={pages} managed={false} follow={follow} />
        </div>
      )}
    </article>
  );
}

function Text({
  page,
  pages,
  follow,
  citation,
  trace,
}: {
  page: BundlePage;
  pages: ReadonlyMap<string, BundlePage>;
  follow: (id: string) => void;
  citation: Citation | undefined;
  trace: (citation?: Citation) => void;
}) {
  const traced = citation?.id === page.id ? citation : undefined;
  return (
    <div className={traced ? "x-trace" : ""}>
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
      {traced ? (
        <aside key={traced.label} className="card">
          <button className="link-button" onClick={() => trace(undefined)}>
            Close evidence
          </button>
          <h3>Citation {traced.label}</h3>
          <Evidence
            page={{
              ...page,
              links: page.links.filter(
                (l) => l.label?.toLowerCase() === traced.label.toLowerCase(),
              ),
            }}
            pages={pages}
            managed={false}
            follow={follow}
          />
        </aside>
      ) : null}
    </div>
  );
}

function Neighbors({
  page,
  pages,
  follow,
}: {
  page: BundlePage;
  pages: ReadonlyMap<string, BundlePage>;
  follow: (id: string) => void;
}) {
  const { incoming, outgoing } = neighborsOf(page, pages);
  return (
    <div className="x-related">
      {(
        [
          ["Linked from", incoming],
          ["Links to", outgoing],
        ] as const
      ).map(([label, list]) => (
        <section key={label}>
          <h3>{label}</h3>
          {list.length === 0 ? <p>No page</p> : null}
          {list.map((p) => (
            <button
              className="link-button"
              key={p.id}
              onClick={() => follow(p.id)}
            >
              {p.title}
            </button>
          ))}
        </section>
      ))}
    </div>
  );
}
