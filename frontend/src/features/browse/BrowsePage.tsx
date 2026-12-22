// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useMemo, useState } from "react";
import { Link, Outlet, useMatch, useSearchParams } from "react-router";

import {
  useBundle,
  useConceptPages,
  useConceptSearch,
  useWorkspace,
} from "../../api/queries";
import type { BundlePage, WebConceptSummary } from "../../api/contracts";
import { Icon } from "../../components/Icon";
import { RequestError } from "../../components/RequestError";
import type { StateField } from "../../components/stateWords";
import { STATE_WORDS, stateSummary } from "../../components/stateWords";
import { encodeConceptRoute } from "../../routing/conceptRoute";
import { metrics } from "../explorer/metrics";
import type { LibraryContext } from "./LibraryHome";
import { FirstSteps } from "./LibraryHome";
import type { StateFilter } from "./libraryFilter";
import {
  filterPages,
  isNarrowed,
  NO_FILTER,
  searchPages,
} from "./libraryFilter";
import { typeName } from "./typeNames";

const MAX_TYPE_OPTIONS = 100;
/** The server answers a search with its best pages and never with more than these. */
const SEARCH_LIMIT = 10;
const ROWS_AT_ONCE = 100;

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
    show: params.get("show") ?? "",
  }));
  const [moreFilters, setMoreFilters] = useState(false);
  const [everyMatch, setEveryMatch] = useState(false);
  const [currentOnly, setCurrentOnly] = useState(false);
  const [limit, setLimit] = useState(ROWS_AT_ONCE);
  const openId = useMatch("/browse/*")?.params["*"] ?? "";

  const workspace = useWorkspace({ refetchOnMount: false });
  const counts = useMemo(
    () => workspace.data?.concept_counts ?? {},
    [workspace.data?.concept_counts],
  );
  const types = useMemo(
    () => Object.entries(counts).sort().slice(0, MAX_TYPE_OPTIONS),
    [counts],
  );
  const total = Object.values(counts).reduce((sum, count) => sum + count, 0);
  const type = Object.hasOwn(counts, chosenType) ? chosenType : "";

  // The small requests are enough for all pages in their order and for the best matches.
  // Everything else looks at each page, for which the list needs the snapshot.
  const fromSnapshot =
    isNarrowed(filter) || everyMatch || (type !== "" && query === "");
  const isSearch = !fromSnapshot && query !== "";
  const pages = useConceptPages();
  const search = useConceptSearch(
    isSearch ? query : "",
    type || undefined,
    currentOnly,
  );
  const bundle = useBundle(fromSnapshot);
  const metric = useMemo(
    () =>
      bundle.data && filter.show
        ? metrics(bundle.data).find(({ key }) => key === filter.show)
        : undefined,
    [bundle.data, filter.show],
  );
  const rows = useMemo((): readonly Row[] => {
    if (fromSnapshot)
      return searchPages(
        filterPages(bundle.data?.pages ?? [], type, filter, metric),
        query,
      ).map(snapshotRow);
    const found = isSearch
      ? search.data?.items
      : pages.data?.pages.flatMap((page) => page.items);
    const unique = new Map((found ?? []).map((c) => [c.concept_id, c]));
    return [...unique.values()].map((c) => summaryRow(c, isSearch));
  }, [
    bundle.data,
    filter,
    fromSnapshot,
    isSearch,
    metric,
    pages.data,
    query,
    search.data,
    type,
  ]);

  const source = fromSnapshot ? bundle : isSearch ? search : pages;
  const isWhole = !fromSnapshot && !isSearch;
  const atLimit = isSearch && rows.length >= SEARCH_LIMIT;

  function submit() {
    setQuery(input.trim());
    setEveryMatch(false);
    setLimit(ROWS_AT_ONCE);
  }
  function narrow(change: Partial<StateFilter>) {
    setFilter({ ...filter, ...change });
    setLimit(ROWS_AT_ONCE);
  }
  function showAll() {
    setInput("");
    setQuery("");
    setChosenType("");
    setFilter(NO_FILTER);
    setEveryMatch(false);
    setLimit(ROWS_AT_ONCE);
    if (params.has("show")) setParams({}, { replace: true });
  }

  const context: LibraryContext = { showType: setChosenType };

  if (
    openId === "" &&
    total === 0 &&
    isWhole &&
    pages.data !== undefined &&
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
                  setEveryMatch(false);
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
              value={type}
              onChange={(event) => {
                setChosenType(event.target.value);
                setLimit(ROWS_AT_ONCE);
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
        {source.error ? <RequestError error={source.error} /> : null}
        {source.isPending ? (
          <p className="loading-state" role="status">
            {isWhole
              ? "Loading pages…"
              : isSearch
                ? "Searching pages…"
                : "Filtering pages…"}
          </p>
        ) : null}
        {source.data === undefined ? null : (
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
                onClick={() => setEveryMatch(true)}
              >
                Show every match
              </button>
            ) : null}
            {isWhole ? null : (
              <button type="button" className="link-button" onClick={showAll}>
                Show all pages
              </button>
            )}
          </div>
        )}
        {isSearch ? (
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
          groupByType(rows.slice(0, isWhole ? undefined : limit)).map(
            ([name, group]) => (
              <section key={name}>
                <h2>{typeName(name)}</h2>
                <PageList rows={group} openId={openId} />
              </section>
            ),
          )
        ) : (
          <PageList rows={rows.slice(0, limit)} openId={openId} />
        )}
        {isWhole && pages.hasNextPage ? (
          <button
            className="load-more"
            type="button"
            disabled={pages.isFetchingNextPage}
            onClick={() => void pages.fetchNextPage()}
          >
            {pages.isFetchingNextPage ? "Loading…" : "Load more"}
          </button>
        ) : null}
        {!isWhole && rows.length > limit ? (
          <button
            className="load-more"
            type="button"
            onClick={() => setLimit(limit + ROWS_AT_ONCE)}
          >
            Load more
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

function snapshotRow(page: BundlePage): Row {
  return {
    id: page.id,
    title: page.title,
    type: page.type,
    about: stateSummary(page),
  };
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
