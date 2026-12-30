// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useEffect, useRef } from "react";
import { Link, Outlet, useLocation } from "react-router";

import { useWorkspace } from "../api/queries";
import { About } from "../features/about/About";
import { useImportQueueController } from "../features/ingestion/useImportQueue";
import { WorkspaceSwitcher } from "../features/workspaces/WorkspaceSwitcher";
import { BrandMark, Icon } from "../components/Icon";
import { DecisionNotice } from "../features/review/DecisionNotice";
import { PageRequestError, RequestError } from "../components/RequestError";

function InvalidDocumentsNotice({ count }: { readonly count: number }) {
  if (count <= 0) return null;
  const one = count === 1;
  return (
    <p className="workspace-notice" role="status">
      {one
        ? "1 wiki file cannot be read as a page and is left out."
        : `${count} wiki files cannot be read as pages and are left out.`}{" "}
      <Link to="/health">See {one ? "it" : "them"} in Health</Link>
    </p>
  );
}

function NavItem({
  to,
  label,
  active,
  waiting = false,
}: {
  readonly to: string;
  readonly label: string;
  readonly active: boolean;
  /** Whether something behind this link waits for a decision. */
  readonly waiting?: boolean;
}) {
  return (
    <Link
      className="nav-link"
      to={to}
      aria-current={active ? "page" : undefined}
    >
      {label}
      {waiting ? (
        <>
          {" "}
          <span className="nav-waiting">
            1 <span className="nav-waiting-word">waiting</span>
          </span>
        </>
      ) : null}
    </Link>
  );
}

function isSection(pathname: string, section: string): boolean {
  return pathname === section || pathname.startsWith(`${section}/`);
}

export function App() {
  const location = useLocation();
  const startup = location.pathname === "/" || location.pathname === "/browse";
  const workspace = useWorkspace({ refetchOnMount: true, startup });
  const pendingReview = workspace.data?.pending_review;
  const { data, refetch } = workspace;
  // Library requests its counts after its first page. Other destinations
  // (including a redirect to Review) can finish loading status immediately.
  useEffect(() => {
    if (!startup && data && "inventory" in data)
      void refetch({ cancelRefetch: false });
  }, [startup, data, refetch]);
  const mainRef = useRef<HTMLElement>(null);
  const onImportPage = isSection(location.pathname, "/ingest");
  const imports = useImportQueueController(
    onImportPage,
    !!pendingReview || !workspace.data,
  );
  const hasQueue = imports.items.length > 0;
  const queueShowsReview =
    onImportPage &&
    imports.current?.status === "Awaiting review" &&
    imports.current.verified &&
    imports.current.id === pendingReview?.review_id;
  const preparesChange =
    onImportPage ||
    isSection(location.pathname, "/ask") ||
    isSection(location.pathname, "/refresh");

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
  }, [location.pathname, hasQueue]);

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
        <header className="app-header" aria-label="Workspace">
          <Link className="brand" to="/browse">
            <BrandMark />
            <strong>BundleWalker</strong>
          </Link>
          <nav className="app-nav" aria-label="Cockpit">
            <NavItem
              to="/browse"
              label="Library"
              active={
                isSection(location.pathname, "/browse") ||
                isSection(location.pathname, "/refresh")
              }
            />
            <NavItem
              to="/ask"
              label="Ask"
              active={isSection(location.pathname, "/ask")}
            />
            <NavItem
              to="/health"
              label="Health"
              active={isSection(location.pathname, "/health")}
            />
            <NavItem
              to={
                pendingReview
                  ? `/review/${pendingReview.review_id}`
                  : "/review/unavailable"
              }
              label="Review"
              waiting={Boolean(pendingReview)}
              active={isSection(location.pathname, "/review")}
            />
          </nav>
          <Link
            className="button nav-add"
            to="/ingest"
            aria-current={onImportPage ? "page" : undefined}
          >
            <Icon name="plus" />
            <span className="nav-add-label">Add source</span>
          </Link>
          {workspace.data ? (
            <WorkspaceSwitcher name={workspace.data.display_name} />
          ) : null}
          <About />
          {workspace.data && workspace.error ? (
            <RequestError error={workspace.error} />
          ) : null}
          {workspace.data && "invalid_documents" in workspace.data ? (
            <InvalidDocumentsNotice count={workspace.data.invalid_documents} />
          ) : null}
        </header>
        <main id="main-content" ref={mainRef} tabIndex={-1}>
          <DecisionNotice />
          {pendingReview && preparesChange && !queueShowsReview ? (
            <div className="review-banner">
              <p>
                A proposal is waiting for a decision. Apply or discard it before
                preparing another change.
              </p>
              <Link
                className="button"
                to={`/review/${pendingReview.review_id}`}
              >
                Open the proposal
              </Link>
            </div>
          ) : null}
          {workspace.data ? (
            <Outlet context={imports} />
          ) : workspace.error ? (
            <PageRequestError
              title="Workspace unavailable"
              error={workspace.error}
            />
          ) : (
            <p className="loading-state" role="status">
              Loading workspace…
            </p>
          )}
        </main>
      </div>
    </>
  );
}
