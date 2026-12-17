// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";
import type { BundlePage, WebBundleResponse } from "../../api/contracts";
import { apiClient } from "../../api/queries";
import { MarkdownContent } from "../../components/MarkdownContent";
import { RequestError } from "../../components/RequestError";
import { Connections, Original } from "./Connections";
import { Export } from "./Export";
import { Maintenance } from "./Maintenance";
import "./explorer.css";

export default function Explorer({ onClose }: { onClose?: () => void }) {
  const [folder, setFolder] = useState("");
  const [path, setPath] = useState<string>();
  const picker = useMutation({
    mutationFn: () => apiClient.pickDirectory(),
    onSuccess: ({ path }) => {
      if (path) setFolder(path);
    },
  });
  const managed = onClose === undefined;
  const query = useQuery({
    queryKey: ["explorer", managed, path],
    queryFn: () => apiClient.explore(path),
    enabled: managed || !!path,
    refetchOnWindowFocus: false,
    retry: false,
    gcTime: 0,
  });
  return (
    <section className="explorer">
      {onClose && (
        <div className="x-actions">
          <button className="link-button" onClick={onClose}>
            ← Workspaces
          </button>
          {path && (
            <button onClick={() => setPath(undefined)}>Change folder</button>
          )}
        </div>
      )}
      {!managed && !query.data && (
        <form
          className="page page--narrow form card"
          onSubmit={(e) => {
            e.preventDefault();
            if (folder === path) void query.refetch();
            else setPath(folder);
          }}
        >
          <h1>Open OKF bundle</h1>
          <p>
            Browse a local folder without creating a workspace. The folder stays
            read-only and no model is used.
          </p>
          <label className="field">
            Bundle folder
            <input
              required
              value={folder}
              placeholder="/path/to/your/bundle"
              onChange={(e) => setFolder(e.target.value)}
            />
          </label>
          <div className="x-actions">
            <button
              type="button"
              disabled={picker.isPending}
              onClick={() => picker.mutate()}
            >
              Browse…
            </button>
            <button
              className="button--primary"
              disabled={!folder || query.isFetching || picker.isPending}
            >
              Explore folder
            </button>
          </div>
          {picker.error && <RequestError error={picker.error} />}
        </form>
      )}
      {query.error && <RequestError error={query.error} />}
      {query.isFetching && <p role="status">Reading and validating bundle…</p>}
      {query.data && (
        <View
          data={query.data}
          managed={managed}
          reload={() => void query.refetch()}
        />
      )}
    </section>
  );
}

const modes = ["Reader", "Graph", "Evidence", "Health"] as const;
type Mode = (typeof modes)[number];
type Filter = "type" | "trust" | "freshness" | "status";
type Metric = { label: string; ids: Set<string> };

function metrics({ pages, issues }: WebBundleResponse): Metric[] {
  const rows: Metric[] = [];
  function count(label: string, match: (page: BundlePage) => boolean) {
    rows.push({ label, ids: new Set(pages.filter(match).map((p) => p.id)) });
  }
  count("All concepts", () => true);
  count("Sources", (p) => p.type === "Source");
  count("Human-reviewed", (p) => p.trust === "human-reviewed");
  count("Stale", (p) => p.freshness === "stale");
  count("Unverified", (p) => p.trust === "unverified");
  count("Deprecated", (p) => p.status === "deprecated");
  for (const [label, code] of [
    ["Broken links", "LINK001"],
    ["Orphans", "ORPHAN001"],
  ] as const) {
    rows.push({
      label,
      ids: new Set(
        issues
          .filter((i) => i.code === code)
          .map((i) => i.path.replace(/\.md$/u, "")),
      ),
    });
  }
  return rows;
}

function View({
  data,
  managed,
  reload,
}: {
  data: WebBundleResponse;
  managed: boolean;
  reload: () => void;
}) {
  const [params] = useSearchParams();
  const [mode, setMode] = useState<Mode>("Reader");
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<Partial<Record<Filter, string>>>({});
  const [selected, select] = useState(params.get("concept") ?? "");
  const [metric, setMetric] = useState("");
  const [limit, setLimit] = useState(100);
  const pages = useMemo(
    () => new Map(data.pages.map((p) => [p.id, p])),
    [data],
  );
  const rows = useMemo(() => metrics(data), [data]);
  const matches = rows.find((m) => m.label === metric);
  const term = query.trim().toLocaleLowerCase();
  const accepts = (p: BundlePage) =>
    Object.entries(filters).every(([key, v]) => !v || p[key as Filter] === v);
  const results = data.pages.filter(
    (p) =>
      (!matches || matches.ids.has(p.id)) &&
      accepts(p) &&
      (!term ||
        [p.id, p.title, p.body, p.metadata].some((t) =>
          t.toLocaleLowerCase().includes(term),
        )),
  );
  const current = results.find((p) => p.id === selected) ?? results[0];
  function reset() {
    setQuery("");
    setFilters({});
    setLimit(100);
    setMetric("");
  }
  function follow(id: string) {
    reset();
    select(id);
    setMode("Reader");
  }
  function show(next: Mode) {
    if (current) select(current.id);
    setQuery("");
    setMetric("");
    setMode(next);
    if (next === "Health") reset();
  }
  const errors = data.issues.filter((i) => i.severity === "error").length;
  return (
    <>
      <header className="x-heading">
        <div>
          <div className="x-meta">
            OKF {data.version ?? "· version undeclared"} ·{" "}
            {managed ? "Workspace" : "Read-only"}
            {data.license && " · " + data.license}
          </div>
          <h1>{data.title}</h1>
          {data.description && <p>{data.description}</p>}
        </div>
        <div className="x-actions">
          {managed && <Export />}
          <button onClick={reload}>Reload</button>
        </div>
      </header>
      <div className="x-modes">
        {modes.map((m) => (
          <button key={m} aria-pressed={mode === m} onClick={() => show(m)}>
            {m}
          </button>
        ))}
        <span className="x-meta">
          {data.pages.length} concepts · {errors} errors ·{" "}
          {data.issues.length - errors} advisories
        </span>
      </div>
      {mode === "Health" ? (
        <>
          <h2>Knowledge health</h2>
          <p>Choose a count to see the affected concepts.</p>
          <div className="x-metrics">
            {rows.map((row) => (
              <button
                key={row.label}
                onClick={() => {
                  reset();
                  setMetric(row.label);
                  select("");
                  setMode("Reader");
                }}
              >
                {row.label}
                <strong>{row.ids.size}</strong>
              </button>
            ))}
          </div>
          <h2>OKF validation</h2>
          {data.issues.length === 0 && <p>No findings.</p>}
          <ol className="x-issues">
            {[...data.issues]
              .sort((a, b) => a.severity.localeCompare(b.severity))
              .map((issue, i) => {
                const id = issue.path.replace(/\.md$/u, "");
                return (
                  <li key={i}>
                    <strong data-tone={issue.severity}>
                      {issue.severity} · {issue.code}
                    </strong>{" "}
                    {pages.has(id) ? (
                      <button
                        className="link-button"
                        onClick={() => follow(id)}
                      >
                        {issue.path}
                      </button>
                    ) : (
                      issue.path
                    )}
                    <p>{issue.message}</p>
                  </li>
                );
              })}
          </ol>
        </>
      ) : (
        <>
          <div className="x-filters">
            <label>
              Search bundle
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Title, path or full text"
              />
            </label>
            {(["type", "trust", "freshness", "status"] as const).map(
              (field) => (
                <label key={field}>
                  {field}
                  <select
                    value={filters[field] ?? ""}
                    onChange={(e) =>
                      setFilters({ ...filters, [field]: e.target.value })
                    }
                  >
                    <option value="">All</option>
                    {[...new Set(data.pages.map((p) => p[field]))]
                      .sort()
                      .map((v) => (
                        <option key={v}>{v}</option>
                      ))}
                  </select>
                </label>
              ),
            )}
            <button onClick={reset}>Reset</button>
          </div>
          <div className="x-grid">
            <aside aria-label="Concepts">
              <strong>
                {metric || "Concepts"} · {results.length}
              </strong>
              <ol className="x-list">
                {results.slice(0, limit).map((p) => (
                  <li key={p.id}>
                    <button
                      aria-label={p.title}
                      aria-current={p === current ? "page" : undefined}
                      onClick={() => select(p.id)}
                    >
                      <small>{p.type}</small>
                      <strong>{p.title}</strong>
                      <small>{p.id}.md</small>
                    </button>
                  </li>
                ))}
              </ol>
              {results.length > limit && (
                <button onClick={() => setLimit(limit + 100)}>Show more</button>
              )}
            </aside>
            {!current ? (
              <div>
                <h2>No matching concepts</h2>
                <p>Clear the filters or check Health for unreadable files.</p>
              </div>
            ) : (
              <article key={current.id + current.digest}>
                <div className="x-meta">
                  {current.type} · {current.id}.md
                </div>
                <h2>{current.title}</h2>
                <div className="x-flags">
                  {[current.trust, current.freshness, current.status].map(
                    (s, i) => (
                      <span key={i} data-tone={s}>
                        {s}
                      </span>
                    ),
                  )}
                </div>
                {managed && mode === "Reader" && (
                  <Maintenance
                    page={current}
                    pages={data.pages}
                    follow={follow}
                  />
                )}
                {mode === "Reader" && (
                  <>
                    <MarkdownContent
                      markdown={current.body}
                      repeatedTitle={current.title}
                      onFollow={follow}
                      targets={
                        new Map(current.links.map((e) => [e.href, e.target]))
                      }
                    />
                    <details>
                      <summary>Metadata</summary>
                      <pre>{current.metadata}</pre>
                    </details>
                    {data.issues
                      .filter((i) => i.path === current.id + ".md")
                      .map((i, n) => (
                        <p key={n} className="notice notice--warning">
                          {i.code} · {i.message}
                        </p>
                      ))}
                  </>
                )}
                {mode === "Evidence" && (
                  <>
                    <h3>Verification history</h3>
                    <p>
                      {current.current} current · {current.historical} past{" "}
                      {current.deadline && " · Review by " + current.deadline}
                    </p>
                    <ul>
                      {current.verifications.map((v, i) => (
                        <li key={i}>{v}</li>
                      ))}
                    </ul>
                    {current.sources.length > 0 && (
                      <details>
                        <summary>Source references</summary>
                        <ul>
                          {current.sources.map((v, i) => (
                            <li key={i}>{v}</li>
                          ))}
                        </ul>
                      </details>
                    )}
                    {managed && current.type === "Source" && (
                      <Original page={current} start={1} end={1} />
                    )}
                  </>
                )}
                <Connections
                  page={current}
                  pages={pages}
                  managed={managed}
                  mode={mode}
                  follow={follow}
                  focus={(id) => {
                    reset();
                    select(id);
                  }}
                  accepts={accepts}
                />
              </article>
            )}
          </div>
        </>
      )}
    </>
  );
}
