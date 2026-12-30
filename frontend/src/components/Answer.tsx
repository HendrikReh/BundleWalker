// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { useId, useMemo } from "react";
import { Link } from "react-router";

import type { WebAnswerResponse } from "../api/contracts";
import { evidenceQuery } from "../api/queries";
import { encodeConceptRoute } from "../routing/conceptRoute";
import { citationId, readCitations } from "./citations";
import { MarkdownContent, SafeLink } from "./MarkdownContent";
import { stateSummary } from "./stateWords";

/** An answer of the model, with the state of each page that it cites. */
export function Answer({
  answer,
  children,
}: {
  readonly answer: WebAnswerResponse;
  /** What can be done with the answer. */
  readonly children?: ReactNode;
}) {
  const headingId = useId();
  const { text, citations } = useMemo(
    () => readCitations(answer.markdown),
    [answer.markdown],
  );
  const ids = [...new Set(answer.citations.map((c) => c.concept_id))];
  const evidence = useQuery({
    ...evidenceQuery(ids),
    enabled: ids.length > 0,
  });
  return (
    <article className="answer" aria-labelledby={headingId}>
      <h2 id={headingId}>{answer.title}</h2>
      <MarkdownContent
        markdown={text}
        repeatedTitle={answer.title}
        cited={citations.map(({ number }) => number)}
      />
      {answer.citations.length === 0 ? null : (
        <section className="answer-sources">
          <h3>Sources of this answer</h3>
          <p>
            Page status is checked separately. These revisions may differ from
            the pages used for this answer.
          </p>
          <ul className="citation-list">
            {answer.citations.map(({ number, concept_id }) => {
              const cited = citations.find((c) => c.number === number);
              const item = evidence.data?.items.find(
                (e) => e.concept_id === concept_id,
              );
              const page = `/browse/${encodeConceptRoute(concept_id)}`;
              return (
                <li key={number} id={citationId(number)}>
                  <span className="citation-number">{number}</span>
                  <span>
                    {cited ? (
                      <SafeLink href={cited.href}>{cited.title}</SafeLink>
                    ) : (
                      <Link to={page}>{concept_id}</Link>
                    )}
                    <span className="citation-lines">
                      {item ? (
                        <>
                          {stateSummary(item)}
                          {" · "}
                          <span title={item.digest}>
                            Revision {item.digest.slice(0, 12)} · checked at{" "}
                            {item.as_of}
                          </span>
                        </>
                      ) : null}
                      {evidence.isPending ? "Reading its state…" : null}
                      {evidence.error ? "State unavailable" : null}
                      {item?.successor ? (
                        <>
                          {" · replaced by "}
                          <Link
                            to={`/browse/${encodeConceptRoute(item.successor)}`}
                          >
                            {item.successor}
                          </Link>
                        </>
                      ) : null}
                      {" · "}
                      <Link to={`${page}?view=evidence`}>
                        Evidence
                        <span className="visually-hidden">
                          {" "}
                          of {cited?.title ?? concept_id}
                        </span>
                      </Link>
                    </span>
                  </span>
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {children}
    </article>
  );
}
