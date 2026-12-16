// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

import { useEffect, useRef } from "react";
import { Link, Outlet, useLocation } from "react-router";

import { useWorkspace } from "../api/queries";
import { BrandMark, Icon } from "../components/Icon";
import type { IconName } from "../components/Icon";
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

function NavItem({
  to,
  icon,
  label,
  count = 0,
  active,
}: {
  readonly to: string;
  readonly icon: IconName;
  readonly label: string;
  readonly count?: number;
  readonly active: boolean;
}) {
  return (
    <Link
      className="nav-link"
      to={to}
      aria-current={active ? "page" : undefined}
    >
      <Icon name={icon} />
      <span className="nav-link-label">
        {label}
        {count > 0 ? (
          <span className="visually-hidden">{` (${count})`}</span>
        ) : null}
      </span>
      {count > 0 ? (
        <span className="nav-count" aria-hidden="true">
          {count}
        </span>
      ) : null}
    </Link>
  );
}

function ConceptStats({
  counts,
}: {
  readonly counts: Readonly<Record<string, number>>;
}) {
  const entries = Object.entries(counts)
    .filter(([, count]) => count > 0)
    .sort(([left], [right]) => (left < right ? -1 : left > right ? 1 : 0))
    .slice(0, 8);
  if (entries.length === 0) return null;
  return (
    <div className="sidebar-footer">
      <span className="eyebrow">Knowledge bundle</span>
      <dl className="concept-stats">
        {entries.map(([type, count]) => (
          <div key={type}>
            <dt>
              <span className="type-dot" data-type={type} />
              {type}
            </dt>
            <dd>{count}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function isSection(pathname: string, section: string): boolean {
  return pathname === section || pathname.startsWith(`${section}/`);
}

export function App() {
  const workspace = useWorkspace();
  const pendingReview = workspace.data?.pending_review;
  const location = useLocation();
  const mainRef = useRef<HTMLElement>(null);
  const onReview = isSection(location.pathname, "/review");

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
        <aside className="sidebar" aria-label="Workspace">
          <header className="workspace-header">
            <div className="brand">
              <BrandMark />
              <strong>BundleWalker</strong>
            </div>
            {workspace.data ? (
              <div className="workspace-name">
                <span className="workspace-name-label">Workspace</span>
                <p>{workspace.data.display_name}</p>
              </div>
            ) : null}
          </header>
          {workspace.data && workspace.error ? (
            <RequestError error={workspace.error} />
          ) : null}
          {workspace.data ? (
            <InvalidDocumentsNotice count={workspace.data.invalid_documents} />
          ) : null}
          <nav className="sidebar-nav" aria-label="Explorer">
            <NavItem
              to="/browse"
              icon="browse"
              label="Browse"
              active={
                isSection(location.pathname, "/browse") ||
                isSection(location.pathname, "/refresh")
              }
            />
            <NavItem
              to="/ask"
              icon="ask"
              label="Ask"
              active={isSection(location.pathname, "/ask")}
            />
            <NavItem
              to="/lint"
              icon="lint"
              label="Lint"
              active={isSection(location.pathname, "/lint")}
            />
            <NavItem
              to={
                pendingReview
                  ? `/review/${pendingReview.review_id}`
                  : "/review/unavailable"
              }
              icon="review"
              label="Review"
              count={pendingReview ? 1 : 0}
              active={onReview}
            />
            <NavItem
              to="/ingest"
              icon="ingest"
              label="New ingestion"
              active={isSection(location.pathname, "/ingest")}
            />
          </nav>
          {workspace.data ? (
            <ConceptStats counts={workspace.data.concept_counts} />
          ) : null}
        </aside>
        <main id="main-content" ref={mainRef} tabIndex={-1}>
          {pendingReview && !onReview ? (
            <div className="review-banner">
              <Icon name="alert" />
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
            <Outlet />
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
