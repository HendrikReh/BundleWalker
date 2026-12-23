// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { lazy, Suspense, useEffect, useRef, useState } from "react";
import type { WebBookmark } from "../../api/contracts";
import { apiClient } from "../../api/queries";
import { BrandMark, Icon } from "../../components/Icon";
import { RequestError } from "../../components/RequestError";
import { About } from "../about/About";
import { WorkspaceSearch } from "./WorkspaceSearch";
import { WorkspaceEditor, type WorkspaceEditorTarget } from "./WorkspaceEditor";
import {
  useBookmarks,
  useChangeBookmarks,
  useOpenWorkspace,
  workspaceGroups,
} from "./useBookmarks";

const Explorer = lazy(() => import("../explorer/Explorer"));
const dateFormat = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

export default function WorkspaceManager() {
  const [exploring, setExploring] = useState(false);
  const bookmarks = useBookmarks();
  const launch = useOpenWorkspace();
  const change = useChangeBookmarks();
  const [query, setQuery] = useState("");
  const [editor, setEditor] = useState<WorkspaceEditorTarget | null>(null);
  const [notice, setNotice] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const term = query.trim().toLocaleLowerCase();
  const items = bookmarks.data?.items ?? [];
  const matches = items.filter((item) =>
    [item.name, item.path].some((field) =>
      field.toLocaleLowerCase().includes(term),
    ),
  );
  const error = bookmarks.error ?? launch.error ?? change.error;

  useEffect(() => {
    document.title = "Workspaces · BundleWalker";
    heading.current?.focus();
  }, []);

  function toggleFavorite(item: WebBookmark) {
    setNotice("");
    change.mutate(
      () =>
        apiClient.editBookmark({
          id: item.id,
          name: item.name,
          favorite: !item.favorite,
        }),
      {
        onSuccess: () =>
          setNotice(
            item.favorite
              ? `Removed ${item.name} from favorites.`
              : `Added ${item.name} to favorites.`,
          ),
      },
    );
  }

  if (exploring)
    return (
      <main>
        <Suspense fallback={<p role="status">Loading the reader…</p>}>
          <Explorer onClose={() => setExploring(false)} />
        </Suspense>
      </main>
    );
  return (
    <>
      <header className="app-header">
        <div className="brand">
          <BrandMark />
          <strong>BundleWalker</strong>
        </div>
        <About />
      </header>
      <main>
        <div className="page manager">
          <div className="manager-heading">
            <h1 tabIndex={-1} ref={heading}>
              Workspaces
            </h1>
            <div className="workspace-actions">
              <button
                disabled={!bookmarks.data}
                onClick={() => setExploring(true)}
              >
                Read a folder
              </button>
              <button
                disabled={!bookmarks.data}
                onClick={() => setEditor("add")}
              >
                <Icon name="folder" /> Add workspace
              </button>
              <button
                className="button--primary"
                disabled={!bookmarks.data}
                onClick={() => setEditor("create")}
              >
                <span aria-hidden="true">+</span> New workspace
              </button>
            </div>
          </div>
          <p className="page-lead">
            Each workspace is a folder on this computer with its own wiki. Read
            a folder to look into an OKF bundle without adding it.
          </p>
          <div className="manager-search">
            <svg
              aria-hidden="true"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
            >
              <circle cx="10" cy="10" r="6.5" />
              <path d="m15 15 6 6" />
            </svg>
            <input
              type="search"
              aria-label="Search workspaces"
              placeholder="Search workspaces by name or path"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </div>
          <div role="status" className="visually-hidden">
            {notice}
          </div>
          {error && <RequestError error={error} />}
          {bookmarks.isPending && <p role="status">Loading workspaces…</p>}
          {bookmarks.data && items.length === 0 && (
            <section className="manager-empty">
              <h2>Start your first workspace</h2>
              <p>
                Choose <strong>New workspace</strong> to create a local wiki
                from a template.
              </p>
              <p>
                Already have one? Choose <strong>Add workspace</strong> and
                browse to the folder containing <code>bundlewalker.toml</code>.
              </p>
            </section>
          )}
          {items.length > 0 && matches.length === 0 && (
            <p role="status">No matching workspaces.</p>
          )}
          {workspaceGroups(matches).map(
            ({ title, entries }) =>
              entries.length > 0 && (
                <section key={title} className="workspace-group">
                  <h2>{title}</h2>
                  <ul>
                    {entries.map((item) => (
                      <li key={item.id}>
                        <button
                          type="button"
                          className="favorite"
                          aria-label={`Favorite ${item.name}`}
                          aria-pressed={item.favorite}
                          disabled={change.isPending}
                          onClick={() => toggleFavorite(item)}
                        >
                          <svg
                            aria-hidden="true"
                            viewBox="0 0 24 24"
                            fill={item.favorite ? "currentColor" : "none"}
                            stroke="currentColor"
                            strokeLinejoin="round"
                            strokeWidth="1.75"
                          >
                            <path d="m12 2 3.1 6.35 7 .99-5.06 4.93 1.2 6.96L12 18l-6.24 3.23 1.2-6.96L1.9 9.34l7-.99Z" />
                          </svg>
                        </button>
                        <div className="workspace-location">
                          <strong>{item.name}</strong>
                          <span>{item.path}</span>
                          {!item.available && (
                            <span className="unavailable">
                              Unavailable · Check the folder or reconnect the
                              drive.
                            </span>
                          )}
                        </div>
                        {item.last_opened && (
                          <time dateTime={item.last_opened}>
                            Opened{" "}
                            {dateFormat.format(new Date(item.last_opened))}
                          </time>
                        )}
                        <div className="workspace-actions">
                          <button
                            onClick={() => setEditor(item)}
                            aria-label={`${item.saved ? "Edit" : "Save"} ${item.name}`}
                          >
                            {item.saved ? "Edit" : "Save"}
                          </button>
                          <button
                            disabled={!item.available || launch.pending}
                            aria-label={`Open ${item.name}`}
                            onClick={() => launch.open(item)}
                          >
                            Open <span aria-hidden="true">↗</span>
                          </button>
                        </div>
                      </li>
                    ))}
                  </ul>
                </section>
              ),
          )}
          {items.length > 0 && <WorkspaceSearch items={items} />}
          {editor && (
            <WorkspaceEditor
              editor={editor}
              open={launch.open}
              close={(message) => {
                setEditor(null);
                if (message) {
                  setQuery("");
                  setNotice(message);
                }
              }}
            />
          )}
        </div>
      </main>
    </>
  );
}
