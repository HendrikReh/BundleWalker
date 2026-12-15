// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

import { Link, useParams } from "react-router";

import { useConcept } from "../../api/queries";
import { MarkdownContent } from "../../components/MarkdownContent";
import { PageRequestError } from "../../components/RequestError";
import { splitFrontmatter } from "./frontmatter";
import { isRefreshEligibleConcept, refreshPathForConcept } from "./refresh";

export function ConceptPage() {
  const conceptId = useParams()["*"] ?? "";
  const concept = useConcept(conceptId);

  if (concept.error)
    return (
      <PageRequestError title="Concept unavailable" error={concept.error} />
    );
  if (concept.data === undefined) return <p role="status">Loading concept…</p>;

  const { description, markdown, tags, title, type } = concept.data;
  const { metadata, text } = splitFrontmatter(markdown);

  return (
    <article>
      <h1>{title}</h1>
      <p className="concept-type">{type}</p>
      {description ? <p>{description}</p> : null}
      {tags.length > 0 ? <p>Tags: {tags.join(", ")}</p> : null}
      {isRefreshEligibleConcept(concept.data) ? (
        <p>
          <Link to={refreshPathForConcept(concept.data.concept_id)}>
            Prepare refresh
          </Link>
        </p>
      ) : null}
      {metadata === null ? null : (
        <details key={concept.data.concept_id} className="page-metadata">
          <summary>Metadata</summary>
          <pre>{metadata}</pre>
        </details>
      )}
      <MarkdownContent markdown={text} />
    </article>
  );
}
