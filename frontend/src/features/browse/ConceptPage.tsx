// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useMemo } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { useQuery } from "@tanstack/react-query";
import { encodeConceptRoute } from "../../routing/conceptRoute";
import { apiClient, evidenceQuery, useConcept } from "../../api/queries";
import type { WebConceptResponse } from "../../api/contracts";
import type { Citation } from "../../components/citations";
import { citationId, readCitations } from "../../components/citations";
import { Icon } from "../../components/Icon";
import { MarkdownContent, SafeLink } from "../../components/MarkdownContent";
import type { ConceptLink } from "../../components/markdownLinks";
import { conceptLinks } from "../../components/markdownLinks";
import { PageState } from "../../components/PageState";
import { PageRequestError } from "../../components/RequestError";
import { Evidence, Graph } from "../explorer/Connections";
import { Verification } from "../explorer/Verification";
import { splitFrontmatter } from "./frontmatter";
import { PageActions } from "./PageActions";
import { metadataTimestamp } from "./timestamp";
import { WithNeighborhood } from "./WithNeighborhood";

const UPDATED_FORMAT = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
});

const VIEWS = [
  ["", "Read"],
  ["connections", "Connections"],
  ["evidence", "Evidence"],
] as const;

export function ConceptPage() {
  const conceptId = useParams()["*"] ?? "";
  const [params] = useSearchParams();
  const view = params.get("view") ?? "";
  const concept = useConcept(conceptId);

  if (concept.error)
    return (
      <div className="reader-text">
        <AllPagesLink />
        <PageRequestError title="Page unavailable" error={concept.error} />
      </div>
    );
  if (concept.data === undefined)
    return (
      <p className="loading-state" role="status">
        Loading page…
      </p>
    );
  if (view === "connections" || view === "evidence")
    return (
      <article className="reader-wide">
        <PageHeader concept={concept.data} view={view} />
        {view === "connections" ? (
          <ConnectionsView concept={concept.data} />
        ) : (
          <EvidenceView concept={concept.data} />
        )}
      </article>
    );
  return <ReadView concept={concept.data} />;
}

function PageHeader({
  concept,
  view,
}: {
  readonly concept: WebConceptResponse;
  readonly view: string;
}) {
  const { concept_id, description, digest, title, type } = concept;
  const updated = useMemo(
    () => metadataTimestamp(splitFrontmatter(concept.markdown).metadata),
    [concept.markdown],
  );
  const address = `/browse/${encodeConceptRoute(concept_id)}`;
  return (
    <header className="concept-header">
      <AllPagesLink />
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
      {description ? <p className="page-lead">{description}</p> : null}
      <CurrentState id={concept_id} digest={digest} />
      <PageActions key={concept_id} concept={concept} />
      <nav className="view-tabs" aria-label="Views of this page">
        {VIEWS.map(([value, label]) => (
          <Link
            key={value}
            to={value === "" ? address : `${address}?view=${value}`}
            aria-current={value === view ? "page" : undefined}
          >
            {label}
          </Link>
        ))}
      </nav>
    </header>
  );
}

function CurrentState({
  id,
  digest,
}: {
  readonly id: string;
  readonly digest: string;
}) {
  const evidence = useQuery(evidenceQuery([id], digest));
  const state = evidence.data?.items[0];
  if (state === undefined) return null;
  if (state.digest !== digest)
    return evidence.isFetching ? null : (
      <p role="status">
        This page has changed since you opened it. Reload to see its state.
      </p>
    );
  return (
    <>
      <PageState
        {...state}
        replacement={
          state.successor ? (
            <Link to={`/browse/${encodeConceptRoute(state.successor)}`}>
              {state.successor}
            </Link>
          ) : null
        }
      />
      {state.support === "changed" && (
        <p role="status">
          Supporting evidence has changed. Check this page again.
        </p>
      )}
      {state.support === "unknown" && state.trust === "human-reviewed" && (
        <p>Earlier checks have no confirmed evidence history.</p>
      )}
      {state.current_reason && (
        <p>
          Excluded from current results (
          {state.current_reason.replaceAll("_", " ")}).{" "}
          {state.failure_path?.join(" → ")}
        </p>
      )}
      {state.trusted_reason && !state.current_reason && (
        <p>
          Trusted access unavailable (
          {state.trusted_reason.replaceAll("_", " ")}).{" "}
          {state.failure_path?.join(" → ")}
        </p>
      )}
      {state.warnings?.includes("missing_deadline") && (
        <p>A review date is missing in the evidence chain.</p>
      )}
      {state.warnings?.includes("uncited") && (
        <p>The evidence chain includes a note without citations.</p>
      )}
    </>
  );
}

function ReadView({ concept }: { readonly concept: WebConceptResponse }) {
  const { concept_id: conceptId, digest, markdown, tags, title } = concept;
  const relationships = useQuery({
    queryKey: ["relationships", conceptId, digest],
    queryFn: () => apiClient.relationships(conceptId),
    retry: false,
  });
  const related =
    relationships.data?.digest === digest
      ? relationships.data.items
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
  const footnotes = (related ?? []).filter((edge) => edge.label);

  return (
    <>
      <article className="reader-text">
        <PageHeader concept={concept} view="" />
        <MarkdownContent
          markdown={text}
          {...(targets ? { targets } : {})}
          repeatedTitle={title}
          cited={citations.map(({ number }) => number)}
        />
      </article>
      <aside className="reader-margin" aria-label="About this page">
        <Citations citations={citations} />
        {footnotes.length === 0 ? null : (
          <section>
            <h2>Sources</h2>
            <ul className="citation-list">
              {footnotes.map((edge) => (
                <li key={edge.label}>
                  <span>{edge.label}</span>
                  <span>
                    <Link to={"/browse/" + encodeConceptRoute(edge.target)}>
                      {edge.title}
                    </Link>
                    {edge.start === null ? null : (
                      <span className="citation-lines">
                        raw lines {edge.start}–{edge.end}
                      </span>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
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
        <section>
          <h2>File</h2>
          <p className="concept-id">{conceptId}</p>
          {metadata === null ? null : (
            <details key={conceptId} className="page-metadata">
              <summary>Metadata</summary>
              <pre>{metadata}</pre>
            </details>
          )}
        </section>
      </aside>
    </>
  );
}

function ConnectionsView({
  concept: { concept_id, digest },
}: {
  readonly concept: WebConceptResponse;
}) {
  const navigate = useNavigate();
  return (
    <WithNeighborhood view="connections" id={concept_id} digest={digest}>
      {(page, pages) => (
        <Graph
          key={page.id}
          page={page}
          pages={pages}
          focus={(id) =>
            navigate(`/browse/${encodeConceptRoute(id)}?view=connections`)
          }
        />
      )}
    </WithNeighborhood>
  );
}

function EvidenceView({
  concept: { concept_id, digest },
}: {
  readonly concept: WebConceptResponse;
}) {
  const navigate = useNavigate();
  return (
    <WithNeighborhood view="evidence" id={concept_id} digest={digest}>
      {(page, pages, issues) => (
        <div className="evidence-view" key={page.id}>
          <Verification
            page={page}
            managed
            issues={issues.filter(({ path }) => path === `${page.id}.md`)}
          />
          <Evidence
            page={page}
            pages={pages}
            managed
            follow={(id) => navigate(`/browse/${encodeConceptRoute(id)}`)}
          />
        </div>
      )}
    </WithNeighborhood>
  );
}

/** The way back to the list where the screen has no room for both. */
function AllPagesLink() {
  return (
    <Link className="back-link back-link--narrow" to="/browse">
      <Icon name="back" />
      All pages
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
