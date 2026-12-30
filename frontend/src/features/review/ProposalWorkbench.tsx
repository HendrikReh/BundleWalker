// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ReactNode } from "react";
import { useMemo, useRef, useState } from "react";

import type { WebReviewResponse } from "../../api/contracts";
import { useConcepts } from "../../api/queries";
import { ReviewDiff } from "../../components/ReviewDiff";
import type { FileDiff } from "./proposalDiff";
import { splitProposalDiff } from "./proposalDiff";
import { readProposedPage, readProposedTitle } from "./proposedPage";
import { ProposedPageView } from "./ProposedPageView";

/** BundleWalker writes these files itself, from the pages and the summary. */
const AUTOMATIC_FILE = /(?:^|\/)(?:index|log)\.md$/u;

const WHOLE_PROPOSAL = Symbol("whole proposal");
type Selection = string | typeof WHOLE_PROPOSAL;

/** The page as it is in the wiki: `null` if it is not there yet. */
type CurrentPage =
  | { readonly state: "known"; readonly text: string | null }
  | { readonly state: "loading" | "unavailable" };

interface ProposalPage {
  readonly file: FileDiff;
  readonly conceptId: string;
  readonly current: CurrentPage;
}

/** One proposal: the decision, the files that it changes, and the one that is open. */
export function ProposalWorkbench({
  review,
  actions,
  notices,
}: {
  readonly review: WebReviewResponse;
  readonly actions: ReactNode;
  readonly notices: ReactNode;
}) {
  const files = useMemo(() => splitProposalDiff(review.diff), [review.diff]);
  const pages = useProposalPages(files ?? []);
  const automatic = (files ?? []).filter(({ path }) =>
    AUTOMATIC_FILE.test(path),
  );
  const [selection, setSelection] = useState<Selection>(
    () => pages[0]?.file.path ?? files?.[0]?.path ?? WHOLE_PROPOSAL,
  );
  const [viewed, setViewed] = useState<ReadonlySet<Selection>>(
    () => new Set([selection]),
  );
  const [view, setView] = useState<"page" | "diff">("page");
  const contentRef = useRef<HTMLElement>(null);

  function select(next: Selection) {
    setSelection(next);
    setViewed((before) => new Set([...before, next]));
    // On a narrow screen the list is above what it opens, which may be out of sight.
    if (
      typeof window.matchMedia === "function" &&
      window.matchMedia("(max-width: 48rem)").matches
    )
      contentRef.current?.scrollIntoView();
  }

  const openPage = pages.find(({ file }) => file.path === selection);
  const openFile = automatic.find(({ path }) => path === selection);
  const untouched = review.changed_paths.filter(
    (path) => !pages.some(({ conceptId }) => conceptId === path),
  );

  return (
    <div className="proposal">
      <div className="proposal-head">
        <div className="proposal-summary">
          <div className="proposal-facts">
            <h1>Review proposal</h1>
            <p>
              Prepared <CreatedAt value={review.created_at} />.
              {review.status === "pending" && " The checks found no errors."}
            </p>
            {review.status === "stale" && (
              <p role="alert">
                This proposal is stale and cannot be applied. The workspace or
                staged changes could no longer be verified. Inspect the diff,
                then discard the proposal and prepare a new one.
              </p>
            )}
          </div>
          <p className="proposal-title">{review.summary}</p>
        </div>
        <div className="proposal-decision">
          {actions}
          <p>
            The decision covers the entire proposal.
            {pages.length > 0
              ? ` ${pages.filter(({ file }) => viewed.has(file.path)).length} of ${pages.length} ${pages.length === 1 ? "page" : "pages"} viewed.`
              : null}
          </p>
        </div>
      </div>
      {notices}
      <div className="proposal-columns">
        <section className="proposal-files" aria-label="Files">
          {files === null ? (
            <>
              <h2>Changed paths</h2>
              <ul className="changed-paths">
                {review.changed_paths.map((path) => (
                  <li key={path}>
                    <code>{path}</code>
                  </li>
                ))}
              </ul>
            </>
          ) : (
            <>
              {pages.length > 0 || untouched.length > 0 ? <h2>Pages</h2> : null}
              {pages.map(({ file, conceptId, current }) => {
                const { title, type } = readProposedTitle(
                  file,
                  current.state === "known" ? current.text : null,
                );
                return (
                  <FileButton
                    key={file.path}
                    current={file.path === selection}
                    onSelect={() => select(file.path)}
                  >
                    <span className="proposal-file-title">
                      {title ?? conceptId}
                    </span>
                    <span className="proposal-file-kind">
                      {type === null ? file.state : `${type}, ${file.state}`}
                    </span>
                    {viewed.has(file.path) ? (
                      <span className="proposal-file-viewed">Viewed</span>
                    ) : null}
                  </FileButton>
                );
              })}
              {untouched.map((path) => (
                <p className="proposal-files-hint" key={path}>
                  No line changes in <code>{path}</code>
                </p>
              ))}
              {automatic.length > 0 ? (
                <>
                  <h2>Written automatically</h2>
                  <p className="proposal-files-hint">
                    Index and log follow from the pages.
                  </p>
                  <div className="proposal-automatic">
                    {automatic.map(({ path }) => (
                      <FileButton
                        key={path}
                        current={path === selection}
                        onSelect={() => select(path)}
                      >
                        <code>{path}</code>
                      </FileButton>
                    ))}
                  </div>
                </>
              ) : null}
              <h2>Everything</h2>
              <FileButton
                current={selection === WHOLE_PROPOSAL}
                onSelect={() => select(WHOLE_PROPOSAL)}
              >
                Exact diff of all files
              </FileButton>
            </>
          )}
          <dl className="proposal-ids">
            <dt>Recorded kind</dt>
            <dd>{review.kind}</dd>
            <dt>Review ID</dt>
            <dd>
              <code>{review.review_id}</code>
            </dd>
            <dt>Prepared</dt>
            <dd>
              <code>{review.created_at}</code>
            </dd>
          </dl>
        </section>
        <section
          className="proposal-content"
          aria-label="Proposed change"
          ref={contentRef}
        >
          {openPage !== undefined ? (
            <OpenPage
              key={openPage.file.path}
              page={openPage}
              view={view}
              onView={setView}
            />
          ) : openFile !== undefined ? (
            <>
              <p className="proposal-path">{`wiki/${openFile.path}`}</p>
              <ReviewDiff
                key={openFile.path}
                diff={openFile.diff}
                path={`wiki/${openFile.path}`}
              />
            </>
          ) : (
            <>
              {files === null ? (
                <p className="notice notice--warning">
                  This proposal could not be split into its pages, so there is
                  only its exact diff.
                </p>
              ) : null}
              <ReviewDiff diff={review.diff} />
            </>
          )}
        </section>
      </div>
    </div>
  );
}

function OpenPage({
  page: { file, conceptId, current },
  view,
  onView,
}: {
  readonly page: ProposalPage;
  readonly view: "page" | "diff";
  readonly onView: (view: "page" | "diff") => void;
}) {
  const path = `wiki/${file.path}`;
  const text = current.state === "known" ? current.text : undefined;
  const proposed = useMemo(
    () => (text === undefined ? null : readProposedPage(file, text)),
    [file, text],
  );
  return (
    <>
      <div className="proposal-toolbar">
        <p className="proposal-path">{path}</p>
        {proposed === null ? null : (
          <fieldset className="segmented">
            <legend>View</legend>
            {(
              [
                ["page", "As a page"],
                ["diff", "Exact diff"],
              ] as const
            ).map(([value, label]) => (
              <label key={value}>
                <input
                  type="radio"
                  name="proposal-view"
                  value={value}
                  checked={view === value}
                  onChange={() => onView(value)}
                />
                {label}
              </label>
            ))}
          </fieldset>
        )}
      </div>
      {current.state === "loading" ? (
        <p className="loading-state" role="status">
          Loading the current page…
        </p>
      ) : proposed !== null && view === "page" ? (
        <ProposedPageView
          page={proposed}
          conceptId={conceptId}
          isNew={file.state === "new"}
          onShowDiff={() => onView("diff")}
        />
      ) : (
        <>
          {proposed === null ? (
            <p className="notice notice--warning">
              This page is shown only as its exact diff, because{" "}
              {current.state === "unavailable"
                ? "the current page could not be loaded."
                : "the diff does not fit the current text."}
            </p>
          ) : null}
          <ReviewDiff diff={file.diff} path={path} />
        </>
      )}
    </>
  );
}

function FileButton({
  current,
  onSelect,
  children,
}: {
  readonly current: boolean;
  readonly onSelect: () => void;
  readonly children: ReactNode;
}) {
  return (
    <button
      type="button"
      className="proposal-file"
      aria-current={current ? "true" : undefined}
      onClick={onSelect}
    >
      {children}
    </button>
  );
}

/** Find the pages of a proposal, with the current text of those that exist already. */
function useProposalPages(files: readonly FileDiff[]): readonly ProposalPage[] {
  const pages = files
    .filter(({ path }) => !AUTOMATIC_FILE.test(path))
    .map((file) => ({ file, conceptId: file.path.replace(/\.md$/u, "") }));
  const existing = pages.filter(({ file }) => file.state !== "new");
  const answers = useConcepts(existing.map(({ conceptId }) => conceptId));
  return pages.map((page) => {
    const answer = answers[existing.indexOf(page)];
    if (answer === undefined)
      return { ...page, current: { state: "known", text: null } };
    if (answer.data !== undefined)
      return {
        ...page,
        current: { state: "known", text: answer.data.markdown },
      };
    return {
      ...page,
      current: { state: answer.error === null ? "loading" : "unavailable" },
    };
  });
}

const CREATED_FORMAT = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

function CreatedAt({ value }: { readonly value: string }) {
  const parsed = new Date(value);
  return (
    <time dateTime={value}>
      {Number.isNaN(parsed.getTime()) ? value : CREATED_FORMAT.format(parsed)}
    </time>
  );
}
