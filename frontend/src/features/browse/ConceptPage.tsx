// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0
import { Evidence } from "../../components/Evidence";

import { useMemo } from "react";
import { Link, useParams } from "react-router";

import { useQuery } from "@tanstack/react-query";
import { encodeConceptRoute } from "../../routing/conceptRoute";
import { apiClient, useConcept } from "../../api/queries";
import type { Citation } from "../../components/citations";
import { citationId, readCitations } from "../../components/citations";
import { Icon } from "../../components/Icon";
import { MarkdownContent, SafeLink } from "../../components/MarkdownContent";
import type { ConceptLink } from "../../components/markdownLinks";
import { conceptLinks } from "../../components/markdownLinks";
import { PageRequestError } from "../../components/RequestError";
import { splitFrontmatter } from "./frontmatter";
import { isRefreshEligibleConcept, refreshPathForConcept } from "./refresh";
import { metadataTimestamp } from "./timestamp";

const UPDATED_FORMAT = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
});

export function ConceptPage() {
  const conceptId = useParams()["*"] ?? "";
  const concept = useConcept(conceptId);
  const markdown = concept.data?.markdown ?? "";
  const relationships = useQuery({
    queryKey: ["relationships", conceptId, concept.data?.digest],
    queryFn: () => apiClient.relationships(conceptId),
    enabled: !!concept.data,
    retry: false,
  });
  const related =
    relationships.data?.digest === concept.data?.digest
      ? relationships.data?.items
      : undefined;
  const { metadata, text, citations, links, targets } = useMemo(() => {
    const targets = relationships.data ? new Map<string, string>() : undefined;
    for (const edge of related ?? []) {
      if (edge.href)
        targets?.set(
          edge.href,
          "/" +
            encodeConceptRoute(edge.target) +
            ".md" +
            (edge.fragment ? "#" + edge.fragment : ""),
        );
    }
    const page = splitFrontmatter(markdown);
    const cited = readCitations(page.text);
    return {
      metadata: page.metadata,
      ...cited,
      links: conceptLinks(cited.text, targets),
      targets,
    };
  }, [markdown, relationships.data, related]);

  if (concept.error)
    return (
      <div className="reader-text">
        <AllConceptsLink />
        <PageRequestError title="Concept unavailable" error={concept.error} />
      </div>
    );
  if (concept.data === undefined)
    return (
      <p className="loading-state" role="status">
        Loading concept…
      </p>
    );

  const { concept_id, description, tags, title, type } = concept.data;
  const updated = metadataTimestamp(metadata);

  return (
    <>
      <article className="reader-text">
        <AllConceptsLink />
        <header className="concept-header">
          <p className="concept-kind">
            {type}
            {updated ? (
              <>
                , updated{" "}
                <time dateTime={updated.toISOString()}>
                  {UPDATED_FORMAT.format(updated)}
                </time>
              </>
            ) : null}
          </p>
          <h1>{title}</h1>
          <Evidence ids={[concept_id]} expectedDigest={concept.data.digest} />
          <Link to={"/explore?concept=" + encodeURIComponent(concept_id)}>
            Explore graph and evidence
          </Link>
          {description ? <p className="page-lead">{description}</p> : null}
        </header>
        <MarkdownContent
          markdown={text}
          {...(targets ? { targets } : {})}
          repeatedTitle={title}
          cited={citations.map(({ number }) => number)}
        />
        {isRefreshEligibleConcept(concept.data) ? (
          <Link
            className="button button--strong"
            to={refreshPathForConcept(concept_id)}
          >
            Prepare refresh
          </Link>
        ) : null}
      </article>
      <aside className="reader-margin" aria-label="About this page">
        <Citations citations={citations} />
        {related?.some((edge) => edge.label) ? (
          <section>
            <h2>Sources</h2>
            <ul className="citation-list">
              {related
                .filter((edge) => edge.label)
                .map((edge) => (
                  <li key={edge.label}>
                    <span>{edge.label}</span>
                    <Link to={"/browse/" + encodeConceptRoute(edge.target)}>
                      {edge.title}
                    </Link>
                    {edge.start !== null ? (
                      <span>
                        raw lines {edge.start}–{edge.end}
                      </span>
                    ) : null}
                  </li>
                ))}
            </ul>
          </section>
        ) : null}
        <LinksOnThisPage links={links} />
        {tags.length === 0 ? null : (
          <section>
            <h2>Tags</h2>
            <ul className="tag-list" aria-label="Tags">
              {tags.map((tag) => (
                <li key={tag}>{tag}</li>
              ))}
            </ul>
          </section>
        )}
        <p className="concept-id">{concept_id}</p>
        {metadata === null ? null : (
          <details key={concept_id} className="page-metadata">
            <summary>Metadata</summary>
            <pre>{metadata}</pre>
          </details>
        )}
      </aside>
    </>
  );
}

/** The way back to the list where the screen has no room for both. */
function AllConceptsLink() {
  return (
    <Link className="back-link back-link--narrow" to="/browse">
      <Icon name="back" />
      All concepts
    </Link>
  );
}

function Citations({ citations }: { readonly citations: readonly Citation[] }) {
  if (citations.length === 0) return null;
  return (
    <section>
      <h2>Citations</h2>
      <ul className="citation-list">
        {citations.map(({ number, title, href, lines }) => (
          <li key={number} id={citationId(number)}>
            <span className="citation-number">{number}</span>
            <span>
              <SafeLink href={href}>{title}</SafeLink>
              {lines === null ? null : (
                <span className="citation-lines">raw lines {lines}</span>
              )}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function LinksOnThisPage({
  links,
}: {
  readonly links: readonly ConceptLink[];
}) {
  if (links.length === 0) return null;
  return (
    <section>
      <h2>Links on this page</h2>
      <ul className="link-list">
        {links.map(({ href, text }) => (
          <li key={href}>
            <SafeLink href={href}>{text}</SafeLink>
          </li>
        ))}
      </ul>
    </section>
  );
}
