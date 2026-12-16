// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

import { useMemo, useState } from "react";
import { Link } from "react-router";

import {
  useConceptPages,
  useConceptSearch,
  useWorkspace,
} from "../../api/queries";
import type { WebConceptSummary } from "../../api/contracts";
import { RequestError } from "../../components/RequestError";
import { TagList, TypeBadge } from "../../components/TypeBadge";
import { encodeConceptRoute } from "../../routing/conceptRoute";

const MAX_CONCEPT_TYPE_OPTIONS = 100;

export function BrowsePage() {
  const [input, setInput] = useState("");
  const [conceptType, setConceptType] = useState("");
  const [submittedQuery, setSubmittedQuery] = useState("");
  const [submittedType, setSubmittedType] = useState("");
  const workspace = useWorkspace({ refetchOnMount: false });
  const pages = useConceptPages();
  const search = useConceptSearch(submittedQuery, submittedType || undefined);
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
    <section className="page">
      <div className="page-header">
        <h1>Browse concepts</h1>
        <p className="page-lead">
          Read the compiled knowledge of this workspace, or search it by words.
        </p>
      </div>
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
        <div className="search-actions">
          <button className="button--primary" type="submit">
            Search
          </button>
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
        <p className="empty-state" role="status">
          {emptyMessage}
        </p>
      ) : null}
      {concepts.length > 0 ? (
        <>
          <p className="list-summary">{summary}</p>
          <ul className="concept-list">
            {concepts.map((concept) => (
              <li key={concept.concept_id}>
                <Link to={`/browse/${encodeConceptRoute(concept.concept_id)}`}>
                  {concept.title}
                </Link>
                <TypeBadge type={concept.type} />
                {concept.description ? <p>{concept.description}</p> : null}
                <TagList tags={concept.tags} />
              </li>
            ))}
          </ul>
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
    </section>
  );
}

function compareStrings(left: string, right: string): number {
  if (left < right) return -1;
  if (left > right) return 1;
  return 0;
}
