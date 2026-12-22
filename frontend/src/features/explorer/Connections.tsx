// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState, useLayoutEffect, useRef, type ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";
import type { BundlePage } from "../../api/contracts";
import { apiClient } from "../../api/queries";
import { neighborsOf, type Pages } from "./neighbors";
import { stateSummary } from "../../components/stateWords";
import { RequestError } from "../../components/RequestError";
import "./explorer.css";

export function Original({
  page,
  start,
  end,
}: {
  page: BundlePage;
  start: number;
  end?: number;
}) {
  const [offset, setOffset] = useState(start);
  const [open, setOpen] = useState(false);
  const request = useMutation({
    mutationFn: (line: number) =>
      apiClient.passage({
        id: page.id,
        digest: page.digest,
        start: line,
        end: end === undefined ? null : Math.min(line + 199, end),
      }),
    gcTime: 0,
  });
  const data = request.data;
  function show(line: number) {
    setOffset(line);
    setOpen(true);
    request.mutate(line);
  }
  return (
    <div className="x-original">
      <button
        disabled={request.isPending}
        onClick={() => (open ? setOpen(false) : show(start))}
      >
        {open ? "Hide original text" : "Show original text"}
        {end !== undefined && " · lines " + start + "–" + end}
      </button>
      {open && request.error && <RequestError error={request.error} />}
      {open && data && (
        <>
          <small>
            {data.total} lines · Verified SHA-256 · {data.sha256}
          </small>
          <pre>
            {data.lines.map((s, i) => {
              const n = data.first + i;
              return (
                <span
                  key={n}
                  data-cited={end !== undefined && n >= start && n <= end}
                >
                  {n} {s}
                  {"\n"}
                </span>
              );
            })}
          </pre>
          {offset > start && (
            <button onClick={() => show(offset - 200)}>Previous lines</button>
          )}
          {offset + 200 <= (end ?? data.total) && (
            <button onClick={() => show(offset + 200)}>Next lines</button>
          )}
        </>
      )}
    </div>
  );
}

/** What the claims of a page rest on, down to the lines of the original text. */
export function Evidence({
  page,
  pages,
  managed,
  follow,
}: {
  page: BundlePage;
  pages: Pages;
  managed: boolean;
  follow: (id: string) => void;
}) {
  return (
    <section>
      <h2>What this page rests on</h2>
      <Chain
        page={page}
        pages={pages}
        path={[]}
        managed={managed}
        follow={follow}
      />
    </section>
  );
}

/** A page between the pages that link to it and those that it links to. */
export function Graph({
  page,
  pages,
  focus,
  accepts = () => true,
}: {
  page: BundlePage;
  pages: Pages;
  focus: (id: string) => void;
  accepts?: (p: BundlePage) => boolean;
}) {
  const { incoming, outgoing } = neighborsOf(page, pages);
  return (
    <>
      <Neighborhood>
        <Column
          direction="in"
          nodes={incoming.filter(accepts)}
          focus={focus}
          center={page}
        />
        <div className="x-node">
          <span aria-hidden="true">→</span>
          <strong>{page.title}</strong>
          <span aria-hidden="true">→</span>
        </div>
        <Column
          direction="out"
          nodes={outgoing.filter(accepts)}
          focus={focus}
          center={page}
        />
      </Neighborhood>
      <p className="field-hint">Choose a page to put it in the middle.</p>
    </>
  );
}

/** Draw only the visible links. The buttons carry the accessible graph. */
function Neighborhood({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [edges, draw] = useState<string[]>([]);
  useLayoutEffect(() => {
    const root = ref.current;
    const node = root?.querySelector(".x-node");
    if (!root || !node) return;
    function measure() {
      if (!root || !node) return;
      const frame = root.getBoundingClientRect();
      const center = node.getBoundingClientRect();
      const y = center.top + center.height / 2 - frame.top;
      const paths: string[] = [];
      for (const column of root.querySelectorAll("section")) {
        const box = column.getBoundingClientRect();
        const left = box.right <= center.left;
        if (!left && box.left < center.right) continue;
        const x = (left ? center.left : center.right) - frame.left;
        for (const button of column.querySelectorAll("button[data-node]")) {
          const r = button.getBoundingClientRect();
          const neighborY = r.top + r.height / 2;
          if (neighborY < box.top || neighborY > box.bottom) continue;
          const ex = (left ? r.right : r.left) - frame.left;
          const ey = neighborY - frame.top;
          const middle = (ex + x) / 2;
          paths.push(["M", ex, ey, "C", middle, ey, middle, y, x, y].join(" "));
        }
      }
      draw(paths);
    }
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    root
      .querySelectorAll("section,button,.x-node")
      .forEach((el) => observer.observe(el));
    root.addEventListener("scroll", measure, true);
    return () => {
      observer.disconnect();
      root.removeEventListener("scroll", measure, true);
    };
  }, [children]);
  return (
    <div className="x-graph" ref={ref}>
      <svg aria-hidden="true" width="100%" height="100%">
        {edges.map((d, i) => (
          <path
            key={i}
            d={d}
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
          />
        ))}
      </svg>
      {children}
    </div>
  );
}

function Column({
  direction,
  nodes,
  focus,
  center,
}: {
  center: BundlePage;
  direction: "in" | "out";
  nodes: BundlePage[];
  focus: (id: string) => void;
}) {
  const [limit, setLimit] = useState(25);
  function connections(node: BundlePage) {
    const from = direction === "in" ? node : center;
    const to = from === node ? center : node;
    return [
      ...new Set(
        from.links
          .filter((l) => l.target === to.id)
          .map((l) => LINK_WORDS.get(l.field) ?? l.field),
      ),
    ].join(" · ");
  }
  return (
    <section>
      <h3>
        {direction === "in" ? "Linked from" : "Links to"} · {nodes.length}
      </h3>
      {!nodes.length && <small>None</small>}
      {nodes.slice(0, limit).map((node) => (
        <button
          key={node.id}
          data-node={node.id}
          onClick={() => focus(node.id)}
        >
          <small>
            {node.type} · {connections(node)}
          </small>
          {node.title}
          <small>{stateSummary(node)}</small>
        </button>
      ))}
      {nodes.length > limit && (
        <button onClick={() => setLimit(limit + 25)}>
          Show more connections
        </button>
      )}
    </section>
  );
}

const LINK_WORDS: ReadonlyMap<string, string> = new Map([
  ["body", "link in the text"],
  ["citation", "citation"],
  ["sources.resource", "source"],
  ["superseded_by", "replacement"],
]);

function Chain({
  page,
  pages,
  path,
  managed,
  follow,
}: Parameters<typeof Evidence>[0] & { path: string[] }) {
  const [expanded, expand] = useState(path.length === 0);
  const edges = page.links.filter(
    (e) => e.field === "citation" || e.field === "sources.resource",
  );
  if (!edges.length) return <p>No further sources.</p>;
  if (path.includes(page.id)) return <p>Already shown above.</p>;
  return (
    <>
      {path.length > 0 && (
        <button
          className="link-button"
          aria-expanded={expanded}
          onClick={() => expand(!expanded)}
        >
          {expanded ? "Hide its sources" : "Show its sources"} ({edges.length})
        </button>
      )}
      {expanded && (
        <ol className="x-chain">
          {edges.map((e, i) => {
            const target = pages.get(e.target);
            if (!target) return null;
            return (
              <li key={i}>
                {e.label && "[" + e.label + "] "}
                <button
                  className="link-button"
                  onClick={() => follow(target.id)}
                >
                  {target.title}
                </button>{" "}
                <small>
                  {target.type} · {stateSummary(target)}
                </small>
                {e.start && e.end && (
                  <small>
                    Lines {e.start}–{e.end}
                  </small>
                )}
                {managed && target.type === "Source" && e.start && e.end && (
                  <Original page={target} start={e.start} end={e.end} />
                )}
                {target.id !== page.id && (
                  <Chain
                    page={target}
                    pages={pages}
                    path={[...path, page.id]}
                    managed={managed}
                    follow={follow}
                  />
                )}
              </li>
            );
          })}
        </ol>
      )}
    </>
  );
}
