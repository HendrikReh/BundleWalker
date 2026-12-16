// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

import { Link, useParams } from "react-router";

import { useConcept } from "../../api/queries";
import { Icon } from "../../components/Icon";
import { MarkdownContent } from "../../components/MarkdownContent";
import { PageRequestError } from "../../components/RequestError";
import { TagList, TypeBadge } from "../../components/TypeBadge";
import { splitFrontmatter } from "./frontmatter";
import { isRefreshEligibleConcept, refreshPathForConcept } from "./refresh";
import { metadataTimestamp } from "./timestamp";

const UPDATED_FORMAT = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

export function ConceptPage() {
  const conceptId = useParams()["*"] ?? "";
  const concept = useConcept(conceptId);

  if (concept.error)
    return (
      <PageRequestError title="Concept unavailable" error={concept.error} />
    );
  if (concept.data === undefined)
    return (
      <p className="loading-state" role="status">
        Loading concept…
      </p>
    );

  const { concept_id, description, markdown, tags, title, type } = concept.data;
  const { metadata, text } = splitFrontmatter(markdown);
  const updated = metadataTimestamp(metadata);

  return (
    <article className="page">
      <Link className="back-link" to="/browse">
        <Icon name="back" />
        All concepts
      </Link>
      <header className="concept-header">
        <h1>{title}</h1>
        {description ? <p className="page-lead">{description}</p> : null}
        <div className="concept-meta">
          <TypeBadge type={type} className="concept-type" />
          <span className="concept-id">{concept_id}</span>
          {updated ? (
            <span>
              Updated{" "}
              <time dateTime={updated.toISOString()}>
                {UPDATED_FORMAT.format(updated)}
              </time>
            </span>
          ) : null}
        </div>
        <TagList tags={tags} />
        {isRefreshEligibleConcept(concept.data) ? (
          <div className="concept-actions">
            <Link className="button" to={refreshPathForConcept(concept_id)}>
              <Icon name="refresh" />
              Prepare refresh
            </Link>
          </div>
        ) : null}
      </header>
      {metadata === null ? null : (
        <details key={concept_id} className="page-metadata">
          <summary>Metadata</summary>
          <pre>{metadata}</pre>
        </details>
      )}
      <MarkdownContent markdown={text} repeatedTitle={title} />
    </article>
  );
}
