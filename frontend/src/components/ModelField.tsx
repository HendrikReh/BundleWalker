// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useId } from "react";

const MAX_MODEL_CHARACTERS = 255;

interface ModelFieldProps {
  readonly value: string;
  readonly onChange: (model: string) => void;
  readonly disabled?: boolean;
  /** Said before the hint about the default model. */
  readonly note?: string;
}

/** The optional name of the model that one request uses. */
export function ModelField({
  value,
  onChange,
  disabled = false,
  note,
}: ModelFieldProps) {
  const id = useId();
  const hintId = `${id}-hint`;
  return (
    <div className="field field--compact">
      <label htmlFor={id}>Model (optional)</label>
      <input
        id={id}
        value={value}
        disabled={disabled}
        maxLength={MAX_MODEL_CHARACTERS}
        aria-describedby={hintId}
        onChange={(event) => {
          onChange(event.currentTarget.value);
        }}
      />
      <span className="field-hint" id={hintId}>
        {note ? `${note} ` : null}Leave empty to use{" "}
        <code>BUNDLEWALKER_MODEL</code>.
      </span>
    </div>
  );
}
