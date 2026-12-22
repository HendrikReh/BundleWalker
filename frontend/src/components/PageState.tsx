// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ReactNode } from "react";

import { stateTone, stateWord } from "./stateWords";

/** Whether a page was checked, when its review is due, and whether it is still in use. */
export function PageState({
  trust,
  freshness,
  status,
  replacement,
}: {
  readonly trust: string;
  readonly freshness: string;
  readonly status: string;
  /** The page that took the place of this one, as a link or a button. */
  readonly replacement?: ReactNode;
}) {
  return (
    <ul className="page-state" aria-label="State of this page">
      <li data-tone={stateTone(trust)}>{stateWord("trust", trust)}</li>
      <li data-tone={stateTone(freshness)}>
        {stateWord("freshness", freshness)}
      </li>
      {status === "stable" ? null : (
        <li data-tone={stateTone(status)}>
          {replacement ? (
            <>Replaced by {replacement}</>
          ) : (
            stateWord("status", status)
          )}
        </li>
      )}
    </ul>
  );
}
