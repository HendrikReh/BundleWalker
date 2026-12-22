// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useCallback, useDeferredValue, useMemo, useState } from "react";
import type { BundlePage, WebBundleResponse } from "../../api/contracts";
import type { Metric } from "./metrics";

export const FILTERS = ["type", "trust", "freshness", "status"] as const;
export type Filter = (typeof FILTERS)[number];

/** What the concept list is narrowed to, and the concepts that are left. */
export function useConceptFilter(
  data: WebBundleResponse,
  rows: readonly Metric[],
) {
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<Partial<Record<Filter, string>>>({});
  const [metric, setMetric] = useState("");
  const [limit, setLimit] = useState(100);
  const accepts = useCallback(
    (p: BundlePage) =>
      Object.entries(filters).every(([key, v]) => !v || p[key as Filter] === v),
    [filters],
  );
  // Searching all texts takes long in a large bundle. Typing does not wait for it. An empty
  // field needs no search, so a page that is opened by clearing it shows at once.
  const typed = query.trim().toLocaleLowerCase();
  const deferred = useDeferredValue(typed);
  const term = typed && deferred;
  const results = useMemo(() => {
    const matches = rows.find((m) => m.key === metric);
    return data.pages.filter(
      (p) =>
        (!matches || matches.ids.has(p.id)) &&
        accepts(p) &&
        (!term ||
          [p.id, p.title, p.body, p.metadata].some((t) =>
            t.toLocaleLowerCase().includes(term),
          )),
    );
  }, [data, rows, metric, accepts, term]);
  return {
    query,
    setQuery,
    filters,
    setFilter: (field: Filter, value: string) =>
      setFilters({ ...filters, [field]: value }),
    /** What the chosen metric is called, if one is chosen. */
    metricLabel: rows.find((m) => m.key === metric)?.label,
    setMetric,
    limit,
    setLimit,
    accepts,
    results,
    reset: () => {
      setQuery("");
      setFilters({});
      setLimit(100);
      setMetric("");
    },
  };
}

export type ConceptFilter = ReturnType<typeof useConceptFilter>;
