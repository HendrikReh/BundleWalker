// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { Link, useLocation } from "react-router";

import { useConcepts } from "../../api/queries";
import { encodeConceptRoute } from "../../routing/conceptRoute";

const MAX_NAMED_PAGES = 5;

/** A decision that was just made, as Review hands it to the next page. */
export interface Decision {
  readonly status: "applied" | "discarded";
  readonly summary: string;
  /** The IDs of the pages that the proposal was about. */
  readonly pages: readonly string[];
}

function decisionOf(state: unknown): Decision | null {
  if (typeof state !== "object" || state === null || !("decision" in state))
    return null;
  return state.decision as Decision;
}

/** Say what became of the proposal, on the page that follows the decision. */
export function DecisionNotice() {
  const decision = decisionOf(useLocation().state);
  const named =
    decision?.status === "applied"
      ? decision.pages.slice(0, MAX_NAMED_PAGES)
      : [];
  const read = useConcepts(named);
  if (decision === null) return null;
  const { status, summary, pages } = decision;
  return (
    <div className="decision-notice" role="status" data-status={status}>
      <p>
        <strong>{status === "applied" ? "Applied" : "Discarded"}</strong>{" "}
        {summary}
      </p>
      {status === "discarded" ? (
        <p>The wiki did not change.</p>
      ) : named.length === 0 ? null : (
        <p>
          Read the result:{" "}
          {named.map((id, index) => (
            <span key={id}>
              {index === 0 ? null : ", "}
              <Link to={`/browse/${encodeConceptRoute(id)}`}>
                {read[index]?.data?.title ?? id}
              </Link>
            </span>
          ))}
          {pages.length > named.length
            ? ` and ${pages.length - named.length} more`
            : null}
        </p>
      )}
    </div>
  );
}
