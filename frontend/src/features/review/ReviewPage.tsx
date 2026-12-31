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
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { Icon } from "../../components/Icon";
import { PageRequestError, RequestError } from "../../components/RequestError";
import type { Decision } from "./DecisionNotice";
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
  // The question belongs to one proposal. Another one that takes its place is not decided by it.
  const [asking, setAsking] = useState<{
    readonly resolution: Resolution;
    readonly reviewId: string;
  } | null>(null);
  const [reconciling, setReconciling] = useState(false);
  const [returnToQueue, setReturnToQueue] = useState(false);
  const [announcement, setAnnouncement] = useState<string | null>(null);
  const [reconciliationError, setReconciliationError] = useState<unknown>(null);
  const review = reviewQuery.data;
  const stale = review?.status === "stale";
  // A refetch can invalidate a proposal even when its ID stays the same.
  if (
    asking &&
    (asking.reviewId !== review?.review_id ||
      (stale && asking.resolution === "apply"))
  ) {
    setAsking(null);
  }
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
      (stale && resolution === "apply") ||
      reconciling ||
      reconciliationError !== null
    ) {
      return;
    }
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
          "neighborhood",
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
        const made: Decision = {
          status: decision.status,
          summary: review.summary,
          pages: review.changed_paths,
        };
        navigate("/browse", { state: { decision: made } });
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
        Loading proposal…
      </p>
    );
  if (review === null) {
    return (
      <section className="page page--narrow">
        <h1>Nothing to review</h1>
        <ReviewStateNotices
          announcement={announcement}
          reconciliationError={reconciliationError}
        />
        <div className="empty-state">
          <Icon name="inbox" />
          <p>No proposal is waiting for a decision.</p>
          <p>
            A proposal appears here when you add a source, draft a page from an
            answer, or change a page.
          </p>
          <div className="empty-state-actions">
            <Link className="button" to="/ingest">
              {imports.current ? "Return to import queue" : "Add a source"}
            </Link>
            <Link className="button" to="/ask">
              Ask a question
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
  const progress = apply.isPending
    ? "Applying the proposal…"
    : discard.isPending
      ? "Discarding the proposal…"
      : reconciling
        ? "Updating the workspace…"
        : null;
  const { review_id } = review;
  const pageCount = review.changed_paths.length;
  const everyPage =
    pageCount === 1 ? "its page" : `all ${pageCount} of its pages`;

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
            onClick={() =>
              setAsking({ resolution: "discard", reviewId: review_id })
            }
          >
            Discard proposal
          </button>
          <button
            className="button--primary"
            type="button"
            disabled={busy || stale}
            onClick={() =>
              setAsking({ resolution: "apply", reviewId: review_id })
            }
          >
            Apply proposal
          </button>
          {asking?.reviewId === review_id ? (
            <ConfirmDialog
              title={
                asking.resolution === "apply"
                  ? "Apply this proposal?"
                  : "Discard this proposal?"
              }
              confirmLabel={asking.resolution === "apply" ? "Apply" : "Discard"}
              onCancel={() => setAsking(null)}
              onConfirm={() => {
                setAsking(null);
                void resolve(asking.resolution);
              }}
            >
              <p>
                <strong>{review.summary}</strong>
              </p>
              <p>
                {asking.resolution === "apply"
                  ? `The entire proposal goes into the wiki, with ${everyPage}.`
                  : `The entire proposal is deleted, with ${everyPage}. The wiki stays as it is. You cannot bring the proposal back.`}
              </p>
            </ConfirmDialog>
          ) : null}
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
          {progress === null ? null : (
            <p className="loading-state" role="status">
              {progress}
            </p>
          )}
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
            The state of the workspace could not be read again, so nothing can
            be decided here. Reload the page to see whether a proposal is still
            waiting.
          </p>
          <RequestError error={reconciliationError} />
        </>
      ) : null}
    </>
  );
}
