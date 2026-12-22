// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";

import { ApiError } from "../api/client";
import { ModelField } from "./ModelField";

/** What a request to a model can be given besides its text. Most requests need none of it. */
export function RequestOptions({
  model,
  onModel,
  currentOnly,
  onCurrentOnly,
  error,
}: {
  readonly model: string;
  readonly onModel: (model: string) => void;
  readonly currentOnly?: boolean;
  readonly onCurrentOnly?: (currentOnly: boolean) => void;
  /** Why the last request failed. */
  readonly error?: unknown;
}) {
  const [open, setOpen] = useState(false);
  const needsModel =
    error instanceof ApiError && error.code === "configuration_error";
  return (
    <details
      className="options"
      open={open || needsModel}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        Options{" "}
        <span className="options-summary">
          {model.trim() ? `Model ${model.trim()}` : "Default model"}
          {currentOnly ? ", current sources only" : null}
        </span>
      </summary>
      <div className="options-body">
        <ModelField value={model} onChange={onModel} />
        {onCurrentOnly === undefined ? null : (
          <div className="field">
            <label className="choice">
              <input
                type="checkbox"
                checked={currentOnly ?? false}
                onChange={(event) => onCurrentOnly(event.target.checked)}
              />
              Use current sources only
            </label>
            <span className="field-hint">
              Leaves out retired pages and reads the pages that replaced them.
            </span>
          </div>
        )}
      </div>
    </details>
  );
}
