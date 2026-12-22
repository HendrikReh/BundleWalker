// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { stateWord } from "../../components/stateWords";
import type { BundlePage } from "../../api/contracts";
import { FILTERS, type ConceptFilter } from "./useConceptFilter";

const FILTER_NAMES = {
  type: "Type",
  trust: "Checked",
  freshness: "Review date",
  status: "Status",
} as const;

export function ConceptFilters({
  filter,
  pages,
  reset,
}: {
  filter: ConceptFilter;
  pages: readonly BundlePage[];
  reset: () => void;
}) {
  return (
    <div className="x-filters">
      <label>
        Search pages
        <input
          type="search"
          value={filter.query}
          onChange={(e) => filter.setQuery(e.target.value)}
          placeholder="Title, path or text"
        />
      </label>
      {FILTERS.map((field) => (
        <label key={field}>
          {FILTER_NAMES[field]}
          <select
            value={filter.filters[field] ?? ""}
            onChange={(e) => filter.setFilter(field, e.target.value)}
          >
            <option value="">All</option>
            {[...new Set(pages.map((p) => p[field]))].sort().map((v) => (
              <option key={v} value={v}>
                {field === "type" ? v : stateWord(field, v)}
              </option>
            ))}
          </select>
        </label>
      ))}
      <button onClick={reset}>Show all pages</button>
    </div>
  );
}

export function ConceptList({
  filter,
  current,
  select,
}: {
  filter: ConceptFilter;
  current: BundlePage | undefined;
  select: (id: string) => void;
}) {
  return (
    <aside aria-label="Pages">
      <strong>
        {filter.metricLabel ?? "Pages"} · {filter.results.length}
      </strong>
      <ol className="x-list">
        {filter.results.slice(0, filter.limit).map((p) => (
          <li key={p.id}>
            <button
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
      {filter.results.length > filter.limit && (
        <button onClick={() => filter.setLimit(filter.limit + 100)}>
          Show more
        </button>
      )}
    </aside>
  );
}
