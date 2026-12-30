// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";
import { Link, useNavigate } from "react-router";

import type { WebConceptResponse, WebEditRequest } from "../../api/contracts";
import { useWorkspace } from "../../api/queries";
import { encodeConceptRoute } from "../../routing/conceptRoute";
import { ChangeForm } from "./ChangeForm";
import { isRefreshEligibleConcept, refreshPathForConcept } from "./refresh";
import { WithNeighborhood } from "./WithNeighborhood";

type Action = WebEditRequest["action"];

const ACTIONS: readonly (readonly [Action, string])[] = [
  ["verify", "Verify"],
  ["edit", "Edit"],
  ["lifecycle", "Status and review date"],
  ["version", "Add new version"],
];

/** The types that BundleWalker writes itself and therefore may change. */
const OWN_TYPES = new Set(["Source", "Topic", "Entity", "Synthesis"]);

/** What can be proposed for one page. Nothing here changes the page itself. */
export function PageActions({
  concept,
}: {
  readonly concept: WebConceptResponse;
}) {
  const { concept_id, digest, type } = concept;
  const pending = useWorkspace({ refetchOnMount: false }).data?.pending_review;
  const [active, setActive] = useState<Action | null>(null);
  const navigate = useNavigate();
  if (!OWN_TYPES.has(type)) return null;
  if (pending)
    return (
      <p className="page-actions-blocked">
        One proposal at a time.{" "}
        <Link to={`/review/${pending.review_id}`}>
          Decide on the waiting proposal
        </Link>{" "}
        before you change this page.
      </p>
    );
  return (
    <>
      <div className="page-actions" role="group" aria-label="Change this page">
        {ACTIONS.map(([action, label]) =>
          action === "version" && type !== "Source" ? null : (
            <button
              key={action}
              type="button"
              aria-expanded={active === action}
              onClick={() => setActive(active === action ? null : action)}
            >
              {label}
            </button>
          ),
        )}
        {isRefreshEligibleConcept(concept) ? (
          <Link className="button" to={refreshPathForConcept(concept_id)}>
            Refresh
          </Link>
        ) : null}
      </div>
      {active === null ? null : (
        <WithNeighborhood view={active} id={concept_id} digest={digest}>
          {(page, pages) =>
            active === "version" && page.status === "deprecated" ? (
              <p className="notice notice--info">
                This source is retired. Add the new version to the page that
                replaced it.
              </p>
            ) : (
              <ChangeForm
                key={active}
                action={active}
                page={page}
                pages={[...pages.values()]}
                close={() => setActive(null)}
                follow={(id) => navigate(`/browse/${encodeConceptRoute(id)}`)}
              />
            )
          }
        </WithNeighborhood>
      )}
    </>
  );
}
