// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import type { WebBookmark } from "../../api/contracts";
import { apiClient } from "../../api/queries";
import { RequestError } from "../../components/RequestError";
import { useOpenWorkspace } from "./useBookmarks";

export function WorkspaceSearch({ items }: { items: readonly WebBookmark[] }) {
  const [selected, setSelected] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const launch = useOpenWorkspace();
  const search = useMutation({
    mutationFn: () => apiClient.searchWorkspaces({ ids: selected, query }),
    gcTime: 0,
  });
  const result = search.data;
  const error = launch.error ?? search.error;
  return (
    <details className="workspace-lookup">
      <summary>Search the pages of several workspaces</summary>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (selected.length && query.trim() && !search.isPending)
            search.mutate();
        }}
      >
        <fieldset disabled={search.isPending}>
          <legend>Choose up to 16 workspaces</legend>
          {items.map((item) => (
            <label key={item.id} title={item.path}>
              <input
                type="checkbox"
                checked={selected.includes(item.id)}
                disabled={
                  !item.available ||
                  (!selected.includes(item.id) && selected.length >= 16)
                }
                onChange={(event) => {
                  search.reset();
                  setSelected(
                    event.target.checked
                      ? [...selected, item.id]
                      : selected.filter((id) => id !== item.id),
                  );
                }}
              />
              {item.name}
              {!item.available && " · unavailable"}
            </label>
          ))}
        </fieldset>
        <div className="workspace-actions">
          <input
            type="search"
            aria-label="Search pages in the chosen workspaces"
            placeholder="Title, path, type or text"
            disabled={search.isPending}
            value={query}
            maxLength={256}
            onChange={(e) => {
              search.reset();
              setQuery(e.target.value);
            }}
          />
          <button
            disabled={!selected.length || !query.trim() || search.isPending}
          >
            {search.isPending ? "Searching…" : "Search pages"}
          </button>
        </div>
      </form>
      {error && <RequestError error={error} />}
      {result && (
        <>
          <p role="status">
            {result.hits.length}{" "}
            {result.hits.length === 1 ? "match" : "matches"}
            {result.truncated && " · first 50 per workspace shown"}
            {result.unavailable.length > 0 &&
              " · " + result.unavailable.length + " unavailable"}
          </p>
          {items.map((item) => {
            const hits = result.hits.filter((h) => h.bookmark === item.id);
            if (!hits.length) return null;
            return (
              <section key={item.id}>
                <h2>{item.name}</h2>
                {hits.map((hit) => (
                  <div key={hit.id}>
                    <button
                      className="link-button"
                      disabled={launch.pending}
                      onClick={() => launch.open(item, hit.id)}
                    >
                      {hit.title}
                    </button>{" "}
                    <small>
                      {hit.type} · {hit.id}
                    </small>
                    <p>{hit.excerpt}</p>
                  </div>
                ))}
              </section>
            );
          })}
        </>
      )}
    </details>
  );
}
