// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { Link, useOutletContext } from "react-router";

import { useWorkspace } from "../../api/queries";
import { Export } from "../explorer/Export";
import { typeName } from "./typeNames";

export interface LibraryContext {
  readonly showType: (type: string) => void;
}

/** What stands beside the list as long as no page is open. */
export function LibraryHome() {
  const workspace = useWorkspace({ refetchOnMount: false });
  const { showType } = useOutletContext<LibraryContext>();
  if (workspace.data === undefined) return null;
  if ("inventory" in workspace.data) {
    return (
      <div className="library-home">
        <h2>{workspace.data.display_name}</h2>
        {workspace.error ? (
          <button type="button" onClick={() => void workspace.refetch()}>
            Retry page counts
          </button>
        ) : (
          <p role="status">Counting pages…</p>
        )}
      </div>
    );
  }
  const counts = Object.entries(workspace.data.concept_counts);
  const total = counts.reduce((sum, [, count]) => sum + count, 0);
  return (
    <div className="library-home">
      <h2>{workspace.data.display_name}</h2>
      <p className="page-lead">
        {total} {total === 1 ? "page" : "pages"}. Choose one from the list to
        read it.
      </p>
      <ul className="type-counts" aria-label="Pages by type">
        {counts.map(([type, count]) => (
          <li key={type}>
            <button type="button" onClick={() => showType(type)}>
              <strong>{count}</strong> {typeName(type, count)}
            </button>
          </li>
        ))}
      </ul>
      <dl className="next-steps">
        <div>
          <dt>
            <Link to="/ask">Ask a question</Link>
          </dt>
          <dd>Get an answer that cites the pages it rests on.</dd>
        </div>
        <div>
          <dt>
            <Link to="/ingest">Add a source</Link>
          </dt>
          <dd>Turn a text into proposed pages, and decide on them.</dd>
        </div>
        <div>
          <dt>
            <Link to="/health">Check the wiki</Link>
          </dt>
          <dd>Find broken links, overdue reviews and unchecked pages.</dd>
        </div>
        <div>
          <dt>
            <Export />
          </dt>
          <dd>Take the pages along as an OKF bundle, without the originals.</dd>
        </div>
      </dl>
    </div>
  );
}

/** The Library of a workspace that has no page yet. */
export function FirstSteps() {
  return (
    <section className="page page--narrow">
      <div className="page-header">
        <h1>Library</h1>
        <p className="page-lead">
          This workspace has no pages yet. Three steps lead to the first answer.
        </p>
      </div>
      <ol className="first-steps" aria-label="First steps">
        <li>
          <strong>Add a source</strong>
          <p>
            Paste a text, or choose a file. The original is kept unchanged in
            your workspace.
          </p>
        </li>
        <li>
          <strong>Review the proposal</strong>
          <p>
            A model drafts pages from the source. You see every change before
            you apply or discard it.
          </p>
        </li>
        <li>
          <strong>Read and ask</strong>
          <p>
            Read the pages here, or ask a question and follow the citations of
            the answer.
          </p>
        </li>
      </ol>
      <p>
        <Link className="button button--primary" to="/ingest">
          Add the first source
        </Link>
      </p>
    </section>
  );
}
