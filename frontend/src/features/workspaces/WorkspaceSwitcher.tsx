// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useEffect, useRef, useState } from "react";
import { RequestError } from "../../components/RequestError";
import {
  useBookmarks,
  useOpenWorkspace,
  workspaceGroups,
} from "./useBookmarks";

export function WorkspaceSwitcher({ name }: { readonly name: string }) {
  const [expanded, setExpanded] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!expanded) return;
    function closeOutside(event: PointerEvent) {
      if (
        event.target instanceof Node &&
        !container.current?.contains(event.target)
      )
        setExpanded(false);
    }
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [expanded]);

  return (
    <div
      ref={container}
      className="workspace-name"
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          setExpanded(false);
          trigger.current?.focus();
        }
      }}
      onBlur={(event) => {
        if (
          event.relatedTarget instanceof Node &&
          !event.currentTarget.contains(event.relatedTarget)
        )
          setExpanded(false);
      }}
    >
      <button
        className="switch-trigger"
        ref={trigger}
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        <span className="visually-hidden">Workspace </span>
        <span>{name}</span>
        <svg viewBox="0 0 20 20" aria-hidden="true">
          <path
            d="m5 7 5 5 5-5"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.75"
          />
        </svg>
      </button>
      {expanded && <QuickOpen />}
    </div>
  );
}

function QuickOpen() {
  const bookmarks = useBookmarks();
  const launch = useOpenWorkspace();
  return (
    <div className="workspace-popover">
      <a href="/workspaces" target="_blank" rel="noopener noreferrer">
        Manage workspaces
      </a>
      {bookmarks.isPending && <p role="status">Loading workspaces…</p>}
      {(bookmarks.error || launch.error) && (
        <RequestError error={bookmarks.error ?? launch.error} />
      )}
      {workspaceGroups(bookmarks.data?.items ?? []).map(
        ({ title, entries }) =>
          entries.length > 0 && (
            <section key={title}>
              <h2>{title}</h2>
              {entries.slice(0, 6).map((item) => (
                <button
                  key={item.id}
                  title={item.path}
                  disabled={!item.available || launch.pending}
                  onClick={() => launch.open(item)}
                >
                  {item.name}
                  {!item.available && " (unavailable)"}
                </button>
              ))}
            </section>
          ),
      )}
    </div>
  );
}
