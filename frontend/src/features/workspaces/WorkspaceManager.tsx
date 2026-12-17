// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useEffect, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import type { WebBookmark } from "../../api/contracts";
import { apiClient } from "../../api/queries";
import { BrandMark, Icon } from "../../components/Icon";
import { RequestError } from "../../components/RequestError";
import {
  useBookmarks,
  useChangeBookmarks,
  useOpenWorkspace,
  workspaceGroups,
} from "./useBookmarks";

const dateFormat = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

export default function WorkspaceManager() {
  const bookmarks = useBookmarks();
  const launch = useOpenWorkspace();
  const change = useChangeBookmarks();
  const [query, setQuery] = useState("");
  const [editor, setEditor] = useState<WebBookmark | "add" | null>(null);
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

  return (
    <>
      <header className="app-header">
        <div className="brand">
          <BrandMark />
          <strong>BundleWalker</strong>
        </div>
      </header>
      <main>
        <div className="page manager">
          <div className="manager-heading">
            <h1 tabIndex={-1} ref={heading}>
              Workspaces
            </h1>
            <button
              className="button--primary"
              disabled={!bookmarks.data}
              onClick={() => setEditor("add")}
            >
              <span aria-hidden="true">+</span> Add workspace
            </button>
          </div>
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
              <h2>Open your first workspace</h2>
              <p>
                Choose <strong>Add workspace</strong> and browse to the folder
                containing <code>bundlewalker.toml</code>.
              </p>
              <p>
                To create a workspace, run{" "}
                <code>bundlewalker init my-knowledge</code> in a terminal.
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
          {editor && (
            <BookmarkEditor
              item={editor === "add" ? null : editor}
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

function BookmarkEditor({
  item,
  close,
}: {
  readonly item: WebBookmark | null;
  readonly close: (message?: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const change = useChangeBookmarks();
  const [path, setPath] = useState(item?.path ?? "");
  const [name, setName] = useState(item?.name ?? "");
  const [favorite, setFavorite] = useState(item?.favorite ?? false);
  const directory = useRef<HTMLInputElement>(null);
  const picker = useMutation({
    mutationFn: () => apiClient.pickDirectory(),
    retry: false,
    gcTime: 0,
    onSuccess: ({ path }) => {
      if (path !== null) setPath(path);
    },
    onSettled: () => directory.current?.focus(),
  });
  const busy = change.isPending || picker.isPending;

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  function save() {
    if (busy) return;
    picker.reset();
    const label = name.trim();
    change.mutate(
      () =>
        item
          ? apiClient.editBookmark({ id: item.id, name: label, favorite })
          : apiClient.addBookmark({ path, name: label || null, favorite }),
      { onSuccess: () => close("Workspace saved.") },
    );
  }
  function forget(item: WebBookmark) {
    change.mutate(() => apiClient.removeBookmark({ id: item.id }), {
      onSuccess: () => close(`Removed ${item.name} from the list.`),
    });
  }

  return (
    <dialog
      className="bookmark-editor"
      ref={dialog}
      aria-labelledby="editor-heading"
      onCancel={(event) => {
        event.preventDefault();
        if (!change.isPending) close();
      }}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save();
        }}
      >
        <h2 id="editor-heading">
          {item ? "Edit workspace bookmark" : "Add workspace"}
        </h2>
        {item ? (
          <p>{item.path}</p>
        ) : (
          <div className="workspace-directory">
            <label htmlFor="workspace-directory">Workspace directory</label>
            <div className="directory-controls">
              <input
                ref={directory}
                id="workspace-directory"
                aria-describedby="directory-hint"
                required
                maxLength={4096}
                placeholder="/path/to/workspace"
                pattern="/.*"
                title="Enter an absolute directory path"
                readOnly={busy}
                value={path}
                onChange={(event) => {
                  setPath(event.target.value);
                  if (picker.error) picker.reset();
                  if (change.error) change.reset();
                }}
              />
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  change.reset();
                  picker.mutate();
                }}
              >
                <Icon name="folder" />
                Browse…
              </button>
            </div>
            <small id="directory-hint" role="status">
              {picker.isPending
                ? "Choose a folder in the desktop dialog or cancel to return."
                : "Choose the folder containing bundlewalker.toml or enter its full path."}
            </small>
            {picker.error && <RequestError error={picker.error} />}
          </div>
        )}
        <label>
          Display name
          <input
            required={!!item}
            maxLength={128}
            placeholder="Use the folder name"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </label>
        <label className="favorite-option">
          <input
            type="checkbox"
            checked={favorite}
            onChange={(event) => setFavorite(event.target.checked)}
          />{" "}
          Add to favorites
        </label>
        {change.error && <RequestError error={change.error} />}
        <div className="workspace-actions">
          <button
            type="button"
            disabled={change.isPending}
            onClick={() => close()}
          >
            Cancel
          </button>
          <button type="submit" className="button--primary" disabled={busy}>
            Save workspace
          </button>
        </div>
        {item && (
          <div className="forget-workspace">
            <button
              type="button"
              className="link-button"
              disabled={change.isPending}
              onClick={() => forget(item)}
            >
              Remove from list
            </button>
            <small>All workspace files stay on disk.</small>
          </div>
        )}
      </form>
    </dialog>
  );
}
