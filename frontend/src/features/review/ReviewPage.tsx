// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router";

import { ApiError } from "../../api/client";
import {
  apiClient,
  queryKeys,
  useApplyReview,
  useDiscardReview,
  useReview,
} from "../../api/queries";
import type {
  WebReviewResponse,
  WebWorkspaceResponse,
} from "../../api/contracts";
import { Icon } from "../../components/Icon";
import { PageRequestError, RequestError } from "../../components/RequestError";
import { ProposalWorkbench } from "./ProposalWorkbench";
import { useImportQueue } from "../ingestion/useImportQueue";
import { QueueControls } from "../ingestion/QueueControls";

type Resolution = "apply" | "discard";

const REVIEW_CONFLICTS = new Set([
  "review_id_mismatch",
  "review_not_found",
  "review_stale",
]);

export function ReviewPage() {
  const routeReviewId = useParams().reviewId;
  const reviewQuery = useReview();
  const apply = useApplyReview();
  const discard = useDiscardReview();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [reconciling, setReconciling] = useState(false);
  const [returnToQueue, setReturnToQueue] = useState(false);
  const [announcement, setAnnouncement] = useState<string | null>(null);
  const [reconciliationError, setReconciliationError] = useState<unknown>(null);
  const review = reviewQuery.data;
  const imports = useImportQueue();
  const queued =
    imports.current?.status === "Awaiting review" &&
    imports.current.id === review?.review_id
      ? imports.current
      : null;

  useEffect(() => {
    if (
      review !== undefined &&
      review !== null &&
      routeReviewId !== review.review_id &&
      !reconciling
    ) {
      navigate(`/review/${review.review_id}`, { replace: true });
    }
  }, [navigate, reconciling, review, routeReviewId]);

  async function resolve(resolution: Resolution) {
    if (
      review === undefined ||
      review === null ||
      reconciling ||
      reconciliationError !== null
    ) {
      return;
    }
    const confirmed = window.confirm(
      `${resolution === "apply" ? "Apply" : "Discard"} the entire proposal?`,
    );
    if (!confirmed) return;

    const mutation = resolution === "apply" ? apply : discard;
    let decision;
    try {
      decision = await mutation.mutateAsync(review.review_id);
      if (decision.review_id !== review.review_id) {
        await reconcileConflict();
        return;
      }
    } catch (error) {
      if (!(error instanceof ApiError) || !REVIEW_CONFLICTS.has(error.code)) {
        return;
      }
      mutation.reset();
      await reconcileConflict();
      return;
    }

    setReconciling(true);
    try {
      await Promise.all([
        queryClient.invalidateQueries(
          { queryKey: queryKeys.workspace },
          { throwOnError: true },
        ),
        queryClient.invalidateQueries(
          // A queued decision can finish after the user has left Review.
          {
            queryKey: queryKeys.review,
            refetchType: queued ? "all" : "active",
          },
          { throwOnError: true },
        ),
        queryClient.invalidateQueries(
          { queryKey: queryKeys.concepts },
          { throwOnError: true },
        ),
        ...[
          "concept",
          "concept-search",
          "concept-evidence",
          "relationships",
          "explorer",
        ].map((key) => queryClient.invalidateQueries({ queryKey: [key] })),
        queryClient.invalidateQueries(
          { queryKey: queryKeys.lint },
          { throwOnError: true },
        ),
      ]);
      if (queued) {
        // A successful POST alone does not mean the review slot is free.
        const workspace = queryClient.getQueryData<WebWorkspaceResponse>(
          queryKeys.workspace,
        );
        const pending = queryClient.getQueryData<WebReviewResponse | null>(
          queryKeys.review,
        );
        if (workspace?.pending_review !== null || pending !== null) {
          throw new Error("Cannot confirm that the previous review is clear.");
        }
        imports.recordDecision(decision, "complete");
        setReturnToQueue(true);
      } else {
        navigate("/browse");
      }
    } catch (error) {
      if (queued) imports.recordDecision(decision, "uncertain");
      setReconciliationError(error);
    } finally {
      setReconciling(false);
    }
  }

  async function reconcileConflict() {
    setReconciling(true);
    try {
      await Promise.all([
        queryClient.invalidateQueries(
          { queryKey: queryKeys.workspace },
          { throwOnError: true },
        ),
        queryClient.invalidateQueries({
          queryKey: queryKeys.review,
          refetchType: "none",
        }),
      ]);
      const current = await queryClient.fetchQuery<WebReviewResponse | null>({
        queryKey: queryKeys.review,
        queryFn: () => apiClient.review(),
        staleTime: 0,
      });
      if (current === null) {
        setAnnouncement("The proposal is no longer pending.");
      } else {
        setAnnouncement(`Current proposal: ${current.summary}`);
        navigate(`/review/${current.review_id}`, { replace: true });
      }
    } catch (error) {
      setReconciliationError(error);
    } finally {
      setReconciling(false);
    }
  }

  if (returnToQueue) return <Navigate to="/ingest" replace />;
  if (reviewQuery.error && reconciliationError === null) {
    return (
      <PageRequestError title="Review unavailable" error={reviewQuery.error} />
    );
  }
  if (review === undefined)
    return (
      <p className="loading-state" role="status">
        Loading review…
      </p>
    );
  if (review === null) {
    return (
      <section className="page page--narrow">
        <h1>No pending review</h1>
        <ReviewStateNotices
          announcement={announcement}
          reconciliationError={reconciliationError}
        />
        <div className="empty-state">
          <Icon name="inbox" />
          <p>The workspace does not currently have a proposal to resolve.</p>
          <p>
            Proposals appear here after you add a source, draft a synthesis, or
            refresh one.
          </p>
          <div className="empty-state-actions">
            <Link className="button" to="/ingest">
              {imports.current ? "Return to import queue" : "Add a source"}
            </Link>
            <Link className="button" to="/ask">
              Draft a synthesis
            </Link>
          </div>
        </div>
      </section>
    );
  }

  const busy =
    !!queued?.decision ||
    apply.isPending ||
    discard.isPending ||
    reconciling ||
    reconciliationError !== null;
  const mutationError = apply.error ?? discard.error;

  return (
    <ProposalWorkbench
      key={review.review_id}
      review={review}
      actions={
        <div
          className="review-actions"
          role="group"
          aria-label="Resolve whole proposal"
        >
          <button
            type="button"
            disabled={busy}
            onClick={() => void resolve("discard")}
          >
            Discard proposal
          </button>
          <button
            className="button--primary"
            type="button"
            disabled={busy}
            onClick={() => void resolve("apply")}
          >
            Apply proposal
          </button>
        </div>
      }
      notices={
        <div className="proposal-notices">
          {queued && (
            <div className="queue-review">
              <Link to="/ingest">Import queue</Link>
              <strong>{queued.file.name}</strong>
              <span>
                {imports.items.indexOf(queued) + 1} of {imports.items.length}
              </span>
              <QueueControls />
            </div>
          )}
          <ReviewStateNotices
            announcement={announcement}
            reconciliationError={reconciliationError}
          />
          {busy ? (
            <p className="loading-state" role="status">
              Reconciling authoritative workspace state…
            </p>
          ) : null}
          {mutationError ? <RequestError error={mutationError} /> : null}
        </div>
      }
    />
  );
}

function ReviewStateNotices({
  announcement,
  reconciliationError,
}: {
  readonly announcement: string | null;
  readonly reconciliationError: unknown;
}) {
  return (
    <>
      {announcement ? (
        <p
          className="notice notice--info"
          role="status"
          aria-label="Review state changed"
        >
          {announcement}
        </p>
      ) : null}
      {reconciliationError !== null ? (
        <>
          <p
            className="notice notice--danger"
            role="status"
            aria-label="Review reconciliation failed"
          >
            Authoritative reconciliation failed. Resolution controls remain
            unavailable.
          </p>
          <RequestError error={reconciliationError} />
        </>
      ) : null}
    </>
  );
}
