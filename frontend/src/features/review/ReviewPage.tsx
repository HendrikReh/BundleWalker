// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { ApiError } from "../../api/client";
import {
  apiClient,
  queryKeys,
  useApplyReview,
  useDiscardReview,
  useReview,
} from "../../api/queries";
import type { WebReviewResponse } from "../../api/contracts";
import { Icon } from "../../components/Icon";
import { PageRequestError, RequestError } from "../../components/RequestError";
import { ReviewDiff } from "../../components/ReviewDiff";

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
  const [announcement, setAnnouncement] = useState<string | null>(null);
  const [reconciliationError, setReconciliationError] = useState<unknown>(null);
  const review = reviewQuery.data;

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
    try {
      await mutation.mutateAsync(review.review_id);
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
          { queryKey: queryKeys.review },
          { throwOnError: true },
        ),
        queryClient.invalidateQueries(
          { queryKey: queryKeys.concepts },
          { throwOnError: true },
        ),
        queryClient.invalidateQueries(
          { queryKey: queryKeys.lint },
          { throwOnError: true },
        ),
      ]);
      navigate("/browse");
    } catch (error) {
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
              Add a source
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
    apply.isPending ||
    discard.isPending ||
    reconciling ||
    reconciliationError !== null;
  const mutationError = apply.error ?? discard.error;

  return (
    <section className="page page--wide review-workbench">
      <div className="page-header">
        <h1>Review proposal</h1>
        <p className="page-lead">{review.summary}</p>
      </div>
      <ReviewStateNotices
        announcement={announcement}
        reconciliationError={reconciliationError}
      />
      <dl className="review-metadata">
        <div>
          <dt>Kind</dt>
          <dd>{review.kind}</dd>
        </div>
        <div>
          <dt>Status</dt>
          <dd>{review.status}</dd>
        </div>
        <div>
          <dt>Review ID</dt>
          <dd>
            <code>{review.review_id}</code>
          </dd>
        </div>
        <div>
          <dt>Created</dt>
          <dd>
            <CreatedAt value={review.created_at} />
          </dd>
        </div>
      </dl>
      <section
        className="review-section"
        aria-labelledby="changed-paths-heading"
      >
        <h2 id="changed-paths-heading">Changed paths</h2>
        <ul className="changed-paths">
          {review.changed_paths.map((path) => (
            <li key={path}>
              <Icon name="file" />
              <code>{path}</code>
            </li>
          ))}
        </ul>
      </section>
      <ReviewDiff diff={review.diff} />
      <div className="review-actions" aria-label="Resolve whole proposal">
        <button
          className="button--primary"
          type="button"
          disabled={busy}
          onClick={() => void resolve("apply")}
        >
          Apply proposal
        </button>
        <button
          className="button--danger"
          type="button"
          disabled={busy}
          onClick={() => void resolve("discard")}
        >
          Discard proposal
        </button>
        <span className="review-actions-hint">
          The decision covers the entire proposal.
        </span>
      </div>
      {busy ? (
        <p className="loading-state" role="status">
          Reconciling authoritative workspace state…
        </p>
      ) : null}
      {mutationError ? <RequestError error={mutationError} /> : null}
    </section>
  );
}

const CREATED_FORMAT = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

function CreatedAt({ value }: { readonly value: string }) {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return <>{value}</>;
  return (
    <>
      {CREATED_FORMAT.format(parsed)}
      <time className="review-created-exact" dateTime={value}>
        {value}
      </time>
    </>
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
