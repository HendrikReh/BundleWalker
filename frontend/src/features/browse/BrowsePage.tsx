// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useEffect, useMemo, useState } from "react";
import { Link, Outlet, useMatch, useSearchParams } from "react-router";

import { useLibrary, useWorkspace } from "../../api/queries";
import type { WebConceptSummary } from "../../api/contracts";
import { Icon } from "../../components/Icon";
import { RequestError } from "../../components/RequestError";
import type { StateField } from "../../components/stateWords";
import { STATE_WORDS } from "../../components/stateWords";
import { encodeConceptRoute } from "../../routing/conceptRoute";
import { upkeepLabels } from "../explorer/metrics";
import type { LibraryContext } from "./LibraryHome";
import { FirstSteps } from "./LibraryHome";
import type { StateFilter } from "./libraryFilter";
import { isNarrowed, NO_FILTER } from "./libraryFilter";
import { typeName } from "./typeNames";

const MAX_TYPE_OPTIONS = 100;
const FILTER_LABELS: readonly (readonly [StateField, string])[] = [
  ["trust", "Checked"],
  ["freshness", "Review date"],
  ["status", "Status"],
];

interface Row {
  readonly id: string;
  readonly title: string;
  readonly type: string;
  readonly about: string;
}

/** The list of pages beside the one that is open. */
export function BrowsePage() {
  const [params, setParams] = useSearchParams();
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  const [chosenType, setChosenType] = useState("");
  const [filter, setFilter] = useState<StateFilter>(() => ({
    ...NO_FILTER,
    show: upkeepLabels.find((m) => m.key === params.get("show"))?.key ?? "",
  }));
  const [moreFilters, setMoreFilters] = useState(false);
  const [currentOnly, setCurrentOnly] = useState(false);
  const openId = useMatch("/browse/*")?.params["*"] ?? "";

  const workspace = useWorkspace({ refetchOnMount: false });
  const { data, refetch } = workspace;
  const deferred = data !== undefined && "inventory" in data;
  const counts = useMemo(
    () => (data && "concept_counts" in data ? data.concept_counts : {}),
    [data],
  );
  const types = useMemo(
    () => Object.entries(counts).sort().slice(0, MAX_TYPE_OPTIONS),
    [counts],
  );
  const total = Object.values(counts).reduce((sum, count) => sum + count, 0);
  const type = Object.hasOwn(counts, chosenType) ? chosenType : "";

  const isSearch = query !== "";
  const isWhole = !isSearch && !type && !isNarrowed(filter);
  const metric = upkeepLabels.find((m) => m.key === filter.show);
  const source = useLibrary({
    query,
    type,
    current_only: isSearch && currentOnly,
    ...filter,
  });
  // Full reads take turns on the server. Queue the inventory only once
  // the first Library response has arrived, so it cannot block the list.
  const ready = source.isSuccess || source.isError;
  useEffect(() => {
    if (deferred && ready) void refetch({ cancelRefetch: false });
  }, [deferred, ready, refetch]);
  const rows = useMemo(() => {
    const unique = new Map<string, Row>();
    if (!source.expired)
      for (const page of source.data?.pages ?? [])
        for (const item of page.items)
          unique.set(item.concept_id, summaryRow(item, isSearch));
    return [...unique.values()];
  }, [source.expired, source.data, isSearch]);
  const atLimit =
    isSearch && source.hasNextPage && source.data?.pages.length === 1;

  function submit() {
    setQuery(input.trim());
  }
  function narrow(change: Partial<StateFilter>) {
    setFilter({ ...filter, ...change });
  }
  function showAll() {
    setInput("");
    setQuery("");
    setChosenType("");
    setFilter(NO_FILTER);
    if (params.has("show")) setParams({}, { replace: true });
  }

  const context: LibraryContext = { showType: setChosenType };

  if (
    openId === "" &&
    !deferred &&
    total === 0 &&
    isWhole &&
    source.data !== undefined &&
    !source.expired &&
    rows.length === 0
  )
    return <FirstSteps />;

  return (
    <div className="reader" data-open={openId === "" ? "list" : "concept"}>
      <nav className="reader-list" aria-label="Pages">
        {openId === "" ? (
          <h1 className="reader-list-title">Library</h1>
        ) : (
          <p className="reader-list-title">Library</p>
        )}
        <form
          role="search"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          <div className="search-field">
            <input
              type="search"
              aria-label="Search pages"
              placeholder="Search pages"
              value={input}
              onChange={(event) => {
                setInput(event.target.value);
                if (event.target.value === "") {
                  setQuery("");
                }
              }}
            />
            <button type="submit" aria-label="Search">
              <Icon name="search" />
            </button>
          </div>
          <div className="filter-row">
            <select
              aria-label="Type"
              disabled={deferred}
              value={type}
              onChange={(event) => {
                setChosenType(event.target.value);
              }}
            >
              <option value="">All types</option>
              {types.map(([name, count]) => (
                <option key={name} value={name}>
                  {typeName(name)} ({count})
                </option>
              ))}
            </select>
            <button
              type="button"
              aria-expanded={moreFilters}
              onClick={() => setMoreFilters(!moreFilters)}
            >
              {moreFilters ? "Fewer filters" : "More filters"}
            </button>
          </div>
          {moreFilters ? (
            <div className="more-filters">
              {FILTER_LABELS.map(([field, label]) => (
                <label key={field}>
                  {label}
                  <select
                    value={filter[field]}
                    onChange={(event) =>
                      narrow({ [field]: event.target.value })
                    }
                  >
                    <option value="">All</option>
                    {[...STATE_WORDS[field]].map(([value, word]) => (
                      <option key={value} value={value}>
                        {word}
                      </option>
                    ))}
                  </select>
                </label>
              ))}
            </div>
          ) : null}
        </form>
        {source.expired ? (
          <div role="alert">
            The Library changed or this list expired.{" "}
            <button
              type="button"
              onClick={() => {
                void workspace.refetch();
                void source.restart();
              }}
            >
              Restart results
            </button>
          </div>
        ) : source.error ? (
          <RequestError error={source.error} />
        ) : null}
        {source.isPending ? (
          <p className="loading-state" role="status">
            {isWhole
              ? "Loading pages…"
              : isSearch
                ? "Searching pages…"
                : "Filtering pages…"}
          </p>
        ) : null}
        {source.data === undefined ||
        source.expired ||
        (deferred && !rows.length && isWhole) ? null : (
          <div className="list-summary">
            <p role={rows.length === 0 ? "status" : undefined}>
              {summaryOf({
                shown: rows.length,
                total,
                query,
                type,
                isWhole,
                atLimit,
                filterName: metric?.label,
              })}
            </p>
            {atLimit ? (
              <button
                type="button"
                className="link-button"
                disabled={source.isFetchingNextPage}
                onClick={() => void source.fetchNextPage()}
              >
                Show more matches
              </button>
            ) : null}
            {isWhole ? null : (
              <button type="button" className="link-button" onClick={showAll}>
                Show all pages
              </button>
            )}
          </div>
        )}
        {query !== "" ? (
          <label className="choice list-choice">
            <input
              type="checkbox"
              checked={currentOnly}
              onChange={(event) => setCurrentOnly(event.target.checked)}
            />
            Use current sources only
          </label>
        ) : null}
        {query === "" ? (
          groupByType(rows).map(([name, group]) => (
            <section key={name}>
              <h2>{typeName(name)}</h2>
              <PageList rows={group} openId={openId} />
            </section>
          ))
        ) : (
          <PageList rows={rows} openId={openId} />
        )}
        {source.hasNextPage && !atLimit && !source.expired ? (
          <button
            className="load-more"
            type="button"
            disabled={source.isFetchingNextPage}
            onClick={() => void source.fetchNextPage()}
          >
            {source.isFetchingNextPage ? "Loading…" : "Load more"}
          </button>
        ) : null}
      </nav>
      <div className="reader-page">
        <Outlet context={context} />
      </div>
    </div>
  );
}

function summaryOf({
  shown,
  total,
  query,
  type,
  isWhole,
  atLimit,
  filterName,
}: {
  readonly shown: number;
  readonly total: number;
  readonly query: string;
  readonly type: string;
  readonly isWhole: boolean;
  readonly atLimit: boolean;
  readonly filterName: string | undefined;
}): string {
  const inType = type === "" ? "" : ` in ${typeName(type)}`;
  if (query !== "") {
    if (shown === 0) return `No pages match “${query}”${inType}.`;
    if (atLimit) return `The ${shown} best matches for “${query}”${inType}`;
    return `${shown} ${shown === 1 ? "match" : "matches"} for “${query}”${inType}`;
  }
  const pages = `${shown} ${shown === 1 ? "page" : "pages"}`;
  if (filterName !== undefined) return `${pages}: ${filterName}`;
  if (shown === 0) return "No pages match these filters.";
  return total > shown
    ? `${isWhole ? "Showing " : ""}${shown} of ${total} pages`
    : pages;
}

function summaryRow(concept: WebConceptSummary, withType: boolean): Row {
  const { concept_id: id, title, type, description } = concept;
  const about = [withType ? `${type}.` : "", description].filter(Boolean);
  return { id, title, type, about: about.join(" ") };
}

function PageList({
  rows,
  openId,
}: {
  readonly rows: readonly Row[];
  readonly openId: string;
}) {
  if (rows.length === 0) return null;
  return (
    <ul className="concept-list">
      {rows.map(({ id, title, about }) => (
        <li key={id}>
          <Link
            to={`/browse/${encodeConceptRoute(id)}`}
            aria-current={id === openId ? "page" : undefined}
          >
            {title}
          </Link>
          {about === "" ? null : <p>{about}</p>}
        </li>
      ))}
    </ul>
  );
}

function groupByType(
  rows: readonly Row[],
): readonly (readonly [string, readonly Row[]])[] {
  const groups = new Map<string, Row[]>();
  for (const row of rows) {
    const group = groups.get(row.type);
    if (group === undefined) groups.set(row.type, [row]);
    else group.push(row);
  }
  return [...groups];
}
