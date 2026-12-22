// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { BundleIssue, BundlePage } from "../../api/contracts";
import { problemText } from "../health/lintCodes";
import { Original } from "./Connections";

/** Who checked a page, and whether the check still covers what it says now. */
export function Verification({
  page,
  managed,
  issues,
}: {
  readonly page: BundlePage;
  readonly managed: boolean;
  /** What the validation found in the file of this page. */
  readonly issues: readonly BundleIssue[];
}) {
  return (
    <section>
      <h2>Checks of this page</h2>
      <p>{coverage(page)}</p>
      {page.deadline ? <p>Review again by {page.deadline}.</p> : null}
      {page.verifications.length === 0 ? null : (
        <ul>
          {page.verifications.map((entry, index) => (
            <li key={index}>{entry}</li>
          ))}
        </ul>
      )}
      {issues.map(({ code, message }, index) => (
        <p key={index} className="notice notice--warning">
          {problemText(code, message)} ({code})
        </p>
      ))}
      {page.sources.length === 0 ? null : (
        <details>
          <summary>Source references in the metadata</summary>
          <ul>
            {page.sources.map((entry, index) => (
              <li key={index}>{entry}</li>
            ))}
          </ul>
        </details>
      )}
      {managed && page.type === "Source" ? (
        <Original page={page} start={1} />
      ) : null}
    </section>
  );
}

function coverage({ bound, current, historical }: BundlePage): string {
  if (bound) return "The last check covers exactly this text.";
  if (current > 0)
    return "There is a check with a time only. Verify the page to tie the check to this text.";
  if (historical > 0)
    return "The page changed after its last check. Compare it with its sources again.";
  return "Nobody has checked this page yet.";
}
