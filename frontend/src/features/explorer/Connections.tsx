// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import type { BundlePage } from "../../api/contracts";
import { apiClient } from "../../api/queries";
import { RequestError } from "../../components/RequestError";

export function Original({
  page,
  start,
  end,
}: {
  page: BundlePage;
  start: number;
  end: number;
}) {
  const [offset, setOffset] = useState(start);
  const [open, setOpen] = useState(false);
  const request = useMutation({
    mutationFn: (line: number) =>
      apiClient.passage({
        id: page.id,
        digest: page.digest,
        start: line,
        end: Math.min(line + 199, end),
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
        {open ? "Hide original" : "Show original"} · lines {start}–{end}
      </button>
      {open && request.error && <RequestError error={request.error} />}
      {open && data && (
        <>
          <small>Verified SHA-256 · {data.sha256}</small>
          <pre>
            {data.lines.map((s, i) => {
              const n = data.first + i;
              return (
                <span key={n} data-cited={n >= start && n <= end}>
                  {n} {s}
                  {"\n"}
                </span>
              );
            })}
          </pre>
          {offset > start && (
            <button onClick={() => show(offset - 200)}>Previous lines</button>
          )}
          {offset + 200 <= end && (
            <button onClick={() => show(offset + 200)}>Next lines</button>
          )}
        </>
      )}
    </div>
  );
}

type Props = {
  page: BundlePage;
  pages: ReadonlyMap<string, BundlePage>;
  mode: string;
  managed: boolean;
  follow: (id: string) => void;
  focus: (id: string) => void;
  accepts: (p: BundlePage) => boolean;
};

export function Connections({
  page,
  pages,
  mode,
  managed,
  follow,
  focus,
  accepts,
}: Props) {
  const incoming = [...pages.values()].filter(
    (p) => p !== page && p.links.some((l) => l.target === page.id),
  );
  const outgoing = [...new Set(page.links.map((e) => e.target))].flatMap(
    (id) => {
      const p = pages.get(id);
      return p && p !== page ? [p] : [];
    },
  );
  if (mode === "Evidence")
    return (
      <>
        <h3>Evidence chain</h3>
        <Chain
          page={page}
          pages={pages}
          path={[]}
          managed={managed}
          follow={follow}
        />
      </>
    );
  if (mode === "Graph") {
    const left = incoming.filter(accepts),
      right = outgoing.filter(accepts);
    return (
      <>
        <div className="x-graph">
          <Column label="Incoming" nodes={left} focus={focus} />
          <div className="x-node">
            <span aria-hidden="true">→</span>
            <strong>{page.title}</strong>
            <span aria-hidden="true">→</span>
          </div>
          <Column label="Outgoing" nodes={right} focus={focus} />
        </div>
        <p className="field-hint">
          Select a neighbor to center the graph. Use the filters above to narrow
          the connections.
        </p>
        <button onClick={() => follow(page.id)}>Read concept</button>
      </>
    );
  }
  return (
    <div className="x-related">
      {(
        [
          ["Backlinks", incoming],
          ["Links and sources", outgoing],
        ] as const
      ).map(([label, list]) => (
        <section key={String(label)}>
          <h3>{String(label)}</h3>
          {!list.length && <p>None</p>}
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

function Column({
  label,
  nodes,
  focus,
}: {
  label: string;
  nodes: BundlePage[];
  focus: (id: string) => void;
}) {
  return (
    <section>
      <h3>
        {label} · {nodes.length}
      </h3>
      {nodes.map((node) => (
        <button
          key={node.id}
          aria-label={node.title}
          onClick={() => focus(node.id)}
        >
          <small>{node.type}</small>
          {node.title}
          <small data-tone={node.freshness === "stale" ? "stale" : node.status}>
            {node.status} · {node.freshness}
          </small>
        </button>
      ))}
    </section>
  );
}

function Chain({
  page,
  pages,
  path,
  managed,
  follow,
}: Pick<Props, "page" | "pages" | "managed" | "follow"> & { path: string[] }) {
  const [expanded, expand] = useState(path.length === 0);
  const edges = page.links.filter(
    (e) => e.field === "citation" || e.field === "sources.resource",
  );
  if (!edges.length) return <p>No further local evidence links.</p>;
  if (path.includes(page.id)) return <p>Already shown in this chain.</p>;
  return (
    <>
      {path.length > 0 && (
        <button
          className="link-button"
          aria-expanded={expanded}
          onClick={() => expand(!expanded)}
        >
          {expanded ? "Collapse" : "Trace sources"} ({edges.length})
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
                · {target.trust} · {target.freshness}
                {managed && target.type === "Source" && e.start && e.end && (
                  <Original page={target} start={e.start} end={e.end} />
                )}
                {target !== page && (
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
