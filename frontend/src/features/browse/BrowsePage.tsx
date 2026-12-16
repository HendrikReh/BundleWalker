// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useMemo, useState } from "react";
import { Link, Outlet, useMatch } from "react-router";

import {
  useConceptPages,
  useConceptSearch,
  useWorkspace,
} from "../../api/queries";
import type { WebConceptSummary } from "../../api/contracts";
import { RequestError } from "../../components/RequestError";
import { encodeConceptRoute } from "../../routing/conceptRoute";

const MAX_CONCEPT_TYPE_OPTIONS = 100;

const GROUP_NAMES: ReadonlyMap<string, string> = new Map([
  ["Entity", "Entities"],
  ["Source", "Sources"],
  ["Synthesis", "Syntheses"],
  ["Topic", "Topics"],
]);

/** The list of concepts beside the one that is open. */
export function BrowsePage() {
  const [currentOnly, setCurrentOnly] = useState(false);
  const [input, setInput] = useState("");
  const [conceptType, setConceptType] = useState("");
  const [submittedQuery, setSubmittedQuery] = useState("");
  const [submittedType, setSubmittedType] = useState("");
  const openId = useMatch("/browse/*")?.params["*"] ?? "";
  const workspace = useWorkspace({ refetchOnMount: false });
  const pages = useConceptPages();
  const search = useConceptSearch(
    submittedQuery,
    submittedType || undefined,
    currentOnly,
  );
  const isSearch = submittedQuery.length > 0;
  const conceptTypes = useMemo(
    () =>
      Object.entries(workspace.data?.concept_counts ?? {})
        .sort(([left], [right]) => compareStrings(left, right))
        .slice(0, MAX_CONCEPT_TYPE_OPTIONS),
    [workspace.data?.concept_counts],
  );
  const availableConceptType = conceptTypes.some(
    ([type]) => type === conceptType,
  )
    ? conceptType
    : "";
  const concepts = useMemo(() => {
    const source = isSearch
      ? search.data?.items
      : pages.data?.pages.flatMap((page) => page.items);
    const unique = new Map<string, WebConceptSummary>();
    for (const concept of source ?? []) unique.set(concept.concept_id, concept);
    return [...unique.values()];
  }, [isSearch, pages.data, search.data]);
  const error = isSearch ? search.error : pages.error;
  const isLoading = isSearch ? search.isPending : pages.isPending;
  const emptyMessage = isSearch
    ? "No concepts match your search."
    : "This workspace has no concepts yet.";

  const totalConcepts = Object.values(
    workspace.data?.concept_counts ?? {},
  ).reduce((total, count) => total + count, 0);
  const summary = isSearch
    ? `${concepts.length} ${concepts.length === 1 ? "match" : "matches"} for “${submittedQuery}”${submittedType ? ` in ${submittedType}` : ""}`
    : totalConcepts > concepts.length
      ? `Showing ${concepts.length} of ${totalConcepts} concepts`
      : `${concepts.length} ${concepts.length === 1 ? "concept" : "concepts"}`;

  return (
    <div className="reader" data-open={openId === "" ? "list" : "concept"}>
      <nav className="reader-list" aria-label="Concepts">
        {openId === "" ? (
          <h1 className="reader-list-title">Browse concepts</h1>
        ) : (
          <p className="reader-list-title">Browse concepts</p>
        )}
        <form
          role="search"
          onSubmit={(event) => {
            event.preventDefault();
            const query = input.trim();
            setSubmittedQuery(query);
            setSubmittedType(query.length > 0 ? availableConceptType : "");
          }}
        >
          <label>
            Search concepts
            <input
              type="search"
              value={input}
              onChange={(event) => setInput(event.target.value)}
            />
          </label>
          <label>
            Concept type (search only)
            <select
              value={availableConceptType}
              onChange={(event) => setConceptType(event.target.value)}
            >
              <option value="">All types</option>
              {conceptTypes.map(([type, count]) => (
                <option key={type} value={type}>
                  {type} ({count})
                </option>
              ))}
            </select>
          </label>
          <label>
            <input
              type="checkbox"
              checked={currentOnly}
              onChange={(event) => setCurrentOnly(event.target.checked)}
            />{" "}
            Current sources only (follow replacements)
          </label>
          <div className="search-actions">
            <button type="submit">Search</button>
            {isSearch ? (
              <button
                type="button"
                onClick={() => {
                  setInput("");
                  setSubmittedQuery("");
                  setSubmittedType("");
                }}
              >
                Show all
              </button>
            ) : null}
          </div>
        </form>
        {error ? <RequestError error={error} /> : null}
        {isLoading ? (
          <p className="loading-state" role="status">
            {isSearch ? "Searching concepts…" : "Loading concepts…"}
          </p>
        ) : null}
        {!isLoading && !error && concepts.length === 0 ? (
          <p className="list-summary" role="status">
            {emptyMessage}
          </p>
        ) : null}
        {concepts.length > 0 ? (
          <>
            <p className="list-summary">{summary}</p>
            {isSearch ? (
              <ConceptList concepts={concepts} openId={openId} withType />
            ) : (
              groupByType(concepts).map(([type, group]) => (
                <section key={type}>
                  <h2>{GROUP_NAMES.get(type) ?? type}</h2>
                  <ConceptList concepts={group} openId={openId} />
                </section>
              ))
            )}
          </>
        ) : null}
        {!isSearch && pages.hasNextPage ? (
          <button
            className="load-more"
            type="button"
            disabled={pages.isFetchingNextPage}
            onClick={() => void pages.fetchNextPage()}
          >
            {pages.isFetchingNextPage ? "Loading…" : "Load more"}
          </button>
        ) : null}
      </nav>
      <div className="reader-page">
        <Outlet />
      </div>
    </div>
  );
}

/** What stands beside the list as long as no concept is open. */
export function NoOpenConcept() {
  return (
    <p className="reader-hint">Choose a concept from the list to read it.</p>
  );
}

function ConceptList({
  concepts,
  openId,
  withType = false,
}: {
  readonly concepts: readonly WebConceptSummary[];
  readonly openId: string;
  readonly withType?: boolean;
}) {
  return (
    <ul className="concept-list">
      {concepts.map(({ concept_id, title, type, description }) => {
        const about = [withType ? `${type}.` : "", description]
          .filter(Boolean)
          .join(" ");
        return (
          <li key={concept_id}>
            <Link
              to={`/browse/${encodeConceptRoute(concept_id)}`}
              aria-current={concept_id === openId ? "page" : undefined}
            >
              {title}
            </Link>
            {about === "" ? null : <p>{about}</p>}
          </li>
        );
      })}
    </ul>
  );
}

function groupByType(
  concepts: readonly WebConceptSummary[],
): readonly (readonly [string, readonly WebConceptSummary[]])[] {
  const groups = new Map<string, WebConceptSummary[]>();
  for (const concept of concepts) {
    const group = groups.get(concept.type);
    if (group === undefined) groups.set(concept.type, [concept]);
    else group.push(concept);
  }
  return [...groups];
}

function compareStrings(left: string, right: string): number {
  if (left < right) return -1;
  if (left > right) return 1;
  return 0;
}
