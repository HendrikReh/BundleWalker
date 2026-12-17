// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useImportQueue } from "./useImportQueue";

export function QueueControls() {
  const { current, paused, canCancel, items, togglePause, cancel, clear } =
    useImportQueue();
  if (!current)
    return (
      <button type="button" onClick={clear}>
        Clear queue
      </button>
    );
  if (!canCancel) return null;
  return (
    <div className="queue-controls">
      {items.some((item) => item.status === "Waiting") && (
        <button type="button" onClick={togglePause}>
          {paused ? "Resume" : "Pause"}
        </button>
      )}
      <button type="button" onClick={cancel}>
        Cancel remaining
      </button>
    </div>
  );
}
