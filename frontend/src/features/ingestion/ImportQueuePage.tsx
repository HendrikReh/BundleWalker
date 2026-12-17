// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { finished, useImportQueue } from "./useImportQueue";
import { QueueControls } from "./QueueControls";

export function ImportQueuePage() {
  const { items, current, paused, blocked, retry, skip, checkReview } =
    useImportQueue();
  const [checking, setChecking] = useState(false);
  const completed = items.filter(finished).length;
  const active = useRef<HTMLLIElement>(null);

  useEffect(() => {
    active.current?.scrollIntoView?.({ block: "nearest" });
  }, [current]);

  function heading() {
    if (!current)
      return items.some((item) => item.status === "Cancelled")
        ? "Import stopped"
        : "Import complete";
    if (current.status === "Failed") return "File needs attention";
    if (paused) return "Queue paused";
    if (current.status === "Awaiting review") return "Awaiting your decision";
    if (blocked && current.status === "Waiting") return "Waiting for review";
    return "Importing files";
  }

  return (
    <section className="page page--narrow import-queue">
      <div className="page-header">
        <h1>Import queue</h1>
        {current && (
          <p className="page-lead">
            Review each new source in turn. Reloading this tab clears the queue.
          </p>
        )}
      </div>
      <div className="card">
        <div className="queue-heading" role="status">
          <h2>{heading()}</h2>
          <span>
            {completed} of {items.length} finished
          </span>
        </div>
        <progress
          value={completed}
          max={items.length}
          aria-label="Files finished"
        />
        <ol className="queue-list" aria-label="Import files" tabIndex={0}>
          {items.map((item, index) => (
            <li
              key={index}
              ref={item === current ? active : null}
              aria-current={item === current ? "step" : undefined}
            >
              <span className="queue-number">{index + 1}</span>
              <span className="queue-name">{item.file.name}</span>
              <span className="queue-state" data-state={item.status}>
                {item.status}
              </span>
            </li>
          ))}
        </ol>
        {current?.status === "Failed" && (
          <div className="queue-attention">
            <p role="alert">
              {current.file.name} — {current.message}
            </p>
            <div className="queue-controls">
              <button
                type="button"
                className="button--primary"
                disabled={blocked}
                onClick={retry}
              >
                Retry
              </button>
              <button type="button" onClick={skip}>
                Skip
              </button>
            </div>
          </div>
        )}
        {current?.status === "Awaiting review" && (
          <div className="queue-attention">
            {!current.verified && (
              <p role="alert">
                {current.decision
                  ? "Your decision was received. Check the review status before resuming."
                  : "A proposal was prepared, but its status could not be confirmed. Check before continuing."}
              </p>
            )}
            <div className="queue-controls">
              {current.verified && (
                <Link
                  className="button button--primary"
                  to={"/review/" + current.id}
                >
                  Review proposal
                </Link>
              )}
              <button
                type="button"
                disabled={checking}
                onClick={async () => {
                  setChecking(true);
                  try {
                    await checkReview();
                  } finally {
                    setChecking(false);
                  }
                }}
              >
                {checking ? "Checking…" : "Check review status"}
              </button>
            </div>
          </div>
        )}
        <div className="queue-footer">
          {current && (
            <span className="field-hint">
              Pause and cancel leave the current request and any open proposal
              intact.
            </span>
          )}
          <QueueControls />
        </div>
      </div>
    </section>
  );
}
