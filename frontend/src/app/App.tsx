// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

import { useEffect, useRef } from "react";
import { Link, Outlet, useLocation } from "react-router";

import { useWorkspace } from "../api/queries";
import { PageRequestError, RequestError } from "../components/RequestError";

function InvalidDocumentsNotice({ count }: { readonly count: number }) {
  if (count <= 0) return null;
  const one = count === 1;
  return (
    <p className="workspace-notice" role="status">
      {one
        ? "1 wiki file is not a valid OKF document and is left out."
        : `${count} wiki files are not valid OKF documents and are left out.`}{" "}
      <Link to="/lint">Run lint to find {one ? "it" : "them"}.</Link>
    </p>
  );
}

export function App() {
  const workspace = useWorkspace();
  const pendingReview = workspace.data?.pending_review;
  const location = useLocation();
  const mainRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const main = mainRef.current;
    if (main === null) return;

    function focusPageHeading(): boolean {
      const heading = main?.querySelector("h1");
      if (!(heading instanceof HTMLHeadingElement)) return false;
      heading.tabIndex = -1;
      heading.focus();
      document.title = `${heading.textContent ?? "BundleWalker"} · BundleWalker`;
      return true;
    }

    if (focusPageHeading()) return;
    const observer = new MutationObserver(() => {
      if (focusPageHeading()) observer.disconnect();
    });
    observer.observe(main, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [location.pathname]);

  return (
    <>
      <a
        className="skip-link"
        href="#main-content"
        onClick={(event) => {
          event.preventDefault();
          mainRef.current?.focus();
        }}
      >
        Skip to main content
      </a>
      <div className="app-shell">
        <aside aria-label="Workspace">
          <header className="workspace-header">
            <strong>BundleWalker</strong>
            {workspace.data ? <p>{workspace.data.display_name}</p> : null}
          </header>
          {workspace.data && workspace.error ? (
            <RequestError error={workspace.error} />
          ) : null}
          {workspace.data ? (
            <InvalidDocumentsNotice count={workspace.data.invalid_documents} />
          ) : null}
          <nav aria-label="Explorer">
            <Link to="/browse">Browse</Link>
            <Link to="/ask">Ask</Link>
            <Link to="/lint">Lint</Link>
            <Link
              to={
                pendingReview
                  ? `/review/${pendingReview.review_id}`
                  : "/review/unavailable"
              }
            >
              Review{pendingReview ? " (1)" : ""}
            </Link>
            <Link to="/ingest">New ingestion</Link>
          </nav>
        </aside>
        <main id="main-content" ref={mainRef} tabIndex={-1}>
          {workspace.data ? (
            <Outlet />
          ) : workspace.error ? (
            <PageRequestError
              title="Workspace unavailable"
              error={workspace.error}
            />
          ) : (
            <p role="status">Loading workspace…</p>
          )}
        </main>
      </div>
    </>
  );
}
