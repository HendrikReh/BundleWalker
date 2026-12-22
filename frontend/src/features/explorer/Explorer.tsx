// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";
import type { WebBundleResponse } from "../../api/contracts";
import { apiClient } from "../../api/queries";
import { RequestError } from "../../components/RequestError";
import { ConceptFilters, ConceptList } from "./ConceptList";
import { CopyBundle } from "./CopyBundle";
import { Export } from "./Export";
import { Health } from "./Health";
import { metrics } from "./metrics";
import { Reader, type Citation } from "./Reader";
import { useConceptFilter } from "./useConceptFilter";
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
          {path && query.data && <CopyBundle key={path} path={path} />}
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
  const [mode, setMode] = useState<Mode>(
    params.get("mode") === "evidence" ? "Evidence" : "Reader",
  );
  const [citation, trace] = useState<Citation>();
  const [selected, select] = useState(params.get("concept") ?? "");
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
    setMode("Reader");
  }
  function choose(label: string) {
    follow("");
    filter.setMetric(label);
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
          {data.pages.length} {data.pages.length === 1 ? "concept" : "concepts"}{" "}
          · {errors} {errors === 1 ? "error" : "errors"} ·{" "}
          {data.issues.length - errors}{" "}
          {data.issues.length - errors === 1 ? "advisory" : "advisories"}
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
                managed={managed}
                mode={mode}
                citation={citation}
                trace={trace}
                follow={follow}
                focus={focus}
                accepts={filter.accepts}
              />
            ) : (
              <div>
                <h2>No matching concepts</h2>
                <p>Clear the filters or check Health for unreadable files.</p>
              </div>
            )}
          </div>
        </>
      )}
    </>
  );
}
