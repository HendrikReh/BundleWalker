// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import type { WebBundleResponse } from "../../api/contracts";
import { apiClient } from "../../api/queries";
import { RequestError } from "../../components/RequestError";
import { ConceptFilters, ConceptList } from "./ConceptList";
import { CopyBundle } from "./CopyBundle";
import { Health } from "./Health";
import { metrics } from "./metrics";
import { Reader, type Citation, type PageView } from "./Reader";
import { useConceptFilter } from "./useConceptFilter";
import "./explorer.css";

/** Read a folder that is no workspace. The folder stays as it is. */
export default function Explorer({ onClose }: { onClose: () => void }) {
  const [folder, setFolder] = useState("");
  const [path, setPath] = useState<string>();
  const picker = useMutation({
    mutationFn: () => apiClient.pickDirectory(),
    onSuccess: ({ path }) => {
      if (path) setFolder(path);
    },
  });
  const query = useQuery({
    queryKey: ["folder", path],
    queryFn: () => apiClient.explore(path ?? ""),
    enabled: !!path,
    refetchOnWindowFocus: false,
    retry: false,
    gcTime: 0,
  });
  return (
    <section className="explorer">
      <div className="x-actions x-toolbar">
        <button className="link-button" onClick={onClose}>
          ← Workspaces
        </button>
        {path && query.data && <CopyBundle key={path} path={path} />}
        {path && (
          <button onClick={() => setPath(undefined)}>Change folder</button>
        )}
      </div>
      {!query.data && (
        <form
          className="page page--narrow form card"
          onSubmit={(e) => {
            e.preventDefault();
            if (folder === path) void query.refetch();
            else setPath(folder);
          }}
        >
          <h1>Read a folder</h1>
          <p>
            Look into an OKF bundle on this computer without making it a
            workspace. Nothing in the folder changes, and no model is used.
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
              Read folder
            </button>
          </div>
          {picker.error && <RequestError error={picker.error} />}
        </form>
      )}
      {query.error && <RequestError error={query.error} />}
      {query.isFetching && <p role="status">Reading and validating bundle…</p>}
      {query.data && (
        <View data={query.data} reload={() => void query.refetch()} />
      )}
    </section>
  );
}

const modes = ["Read", "Connections", "Evidence", "Health"] as const;
type Mode = PageView | "Health";

function View({
  data,
  reload,
}: {
  data: WebBundleResponse;
  reload: () => void;
}) {
  const [mode, setMode] = useState<Mode>("Read");
  const [citation, trace] = useState<Citation>();
  const [selected, select] = useState("");
  const pages = useMemo(
    () => new Map(data.pages.map((p) => [p.id, p])),
    [data],
  );
  const rows = useMemo(() => metrics(data), [data]);
  const filter = useConceptFilter(data, rows);
  const current =
    filter.results.find((p) => p.id === selected) ?? filter.results[0];
  function reset() {
    filter.reset();
    trace(undefined);
  }
  function focus(id: string) {
    reset();
    select(id);
  }
  function follow(id: string) {
    focus(id);
    setMode("Read");
  }
  function choose(key: string) {
    follow("");
    filter.setMetric(key);
  }
  function show(next: Mode) {
    if (current) select(current.id);
    filter.setQuery("");
    filter.setMetric("");
    setMode(next);
    if (next === "Health") reset();
  }
  const errors = data.issues.filter((i) => i.severity === "error").length;
  return (
    <>
      <header className="x-heading">
        <div>
          <div className="x-meta">
            OKF {data.version ?? "· version undeclared"} · Read-only folder
            {data.license && " · " + data.license}
          </div>
          <h1>{data.title}</h1>
          {data.description && <p>{data.description}</p>}
        </div>
        <div className="x-actions">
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
          {data.pages.length} {data.pages.length === 1 ? "page" : "pages"} ·{" "}
          {errors} {errors === 1 ? "error" : "errors"} ·{" "}
          {data.issues.length - errors}{" "}
          {data.issues.length - errors === 1 ? "warning" : "warnings"}
        </span>
      </div>
      {mode === "Health" ? (
        <Health
          data={data}
          pages={pages}
          rows={rows}
          choose={choose}
          follow={follow}
        />
      ) : (
        <>
          <ConceptFilters filter={filter} pages={data.pages} reset={reset} />
          <div className="x-grid">
            <ConceptList filter={filter} current={current} select={select} />
            {current ? (
              <Reader
                key={current.id + current.digest}
                data={data}
                page={current}
                pages={pages}
                view={mode}
                citation={citation}
                trace={trace}
                follow={follow}
                focus={focus}
                accepts={filter.accepts}
              />
            ) : (
              <div>
                <h2>No matching pages</h2>
                <p>
                  Choose Show all pages, or look in Health for files that cannot
                  be read.
                </p>
              </div>
            )}
          </div>
        </>
      )}
    </>
  );
}
