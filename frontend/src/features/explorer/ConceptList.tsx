// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { BundlePage } from "../../api/contracts";
import { FILTERS, type ConceptFilter } from "./useConceptFilter";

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
        Search bundle
        <input
          type="search"
          value={filter.query}
          onChange={(e) => filter.setQuery(e.target.value)}
          placeholder="Title, path or full text"
        />
      </label>
      {FILTERS.map((field) => (
        <label key={field}>
          {field[0]?.toUpperCase() + field.slice(1)}
          <select
            value={filter.filters[field] ?? ""}
            onChange={(e) => filter.setFilter(field, e.target.value)}
          >
            <option value="">All</option>
            {[...new Set(pages.map((p) => p[field]))].sort().map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </label>
      ))}
      <button onClick={reset}>Reset</button>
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
    <aside aria-label="Concepts">
      <strong>
        {filter.metric || "Concepts"} · {filter.results.length}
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
