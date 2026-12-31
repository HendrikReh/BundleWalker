// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { confirmReview } from "../../api/pendingReview";
import { useConcept, usePrepareRefresh, useWorkspace } from "../../api/queries";
import type { WebRefreshResponse } from "../../api/contracts";
import { Icon } from "../../components/Icon";
import { Answer } from "../../components/Answer";
import { RequestOptions } from "../../components/RequestOptions";
import { OperationProgress } from "../../components/OperationProgress";
import { PageRequestError, RequestError } from "../../components/RequestError";
import { encodeConceptRoute } from "../../routing/conceptRoute";
import { isRefreshEligibleConcept } from "./refresh";

const MAX_INSTRUCTION_CHARACTERS = 20_000;

export function RefreshPage() {
  const conceptId = useParams()["*"] ?? "";
  const [instruction, setInstruction] = useState("");
  const [currentOnly, setCurrentOnly] = useState(false);
  const [model, setModel] = useState("");
  const [prepared, setPrepared] = useState<WebRefreshResponse | null>(null);
  const [reconciliation, setReconciliation] = useState<
    "idle" | "loading" | "failed"
  >("idle");
  const concept = useConcept(conceptId);
  const refresh = usePrepareRefresh(conceptId);
  const queryClient = useQueryClient();
  const pending = useWorkspace({ refetchOnMount: false }).data?.pending_review;
  const navigate = useNavigate();

  async function reconcilePendingReview(reviewId: string) {
    if (await confirmReview(queryClient, reviewId))
      navigate(`/review/${encodeURIComponent(reviewId)}`);
    else setReconciliation("failed");
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      refresh.isPending ||
      pending ||
      prepared !== null ||
      !instruction.trim() ||
      concept.data === undefined ||
      !isRefreshEligibleConcept(concept.data)
    ) {
      return;
    }
    refresh.mutate(
      {
        instruction,
        concept_id: concept.data.concept_id,
        model: model.trim() || null,
        ...(currentOnly ? { current_only: true } : {}),
      },
      {
        onSuccess: (result) => {
          setPrepared(result);
          if (result.status === "current") return;
          setReconciliation("loading");
          void reconcilePendingReview(result.review.review_id);
        },
      },
    );
  }

  if (concept.error)
    return (
      <PageRequestError title="Refresh unavailable" error={concept.error} />
    );
  if (concept.data === undefined)
    return (
      <p className="loading-state" role="status">
        Loading page…
      </p>
    );
  if (!isRefreshEligibleConcept(concept.data)) {
    return (
      <section className="page page--narrow">
        <h1>Refresh a Synthesis</h1>
        <p className="notice notice--danger" role="alert">
          Only a Synthesis page that BundleWalker wrote can be refreshed. Use
          Edit on any other page.
        </p>
      </section>
    );
  }

  const status = refresh.isPending
    ? "Preparing refresh proposal…"
    : refresh.isError
      ? "Refresh preparation failed"
      : prepared?.status === "current"
        ? "The page is already current; no proposal was created"
        : prepared?.status === "pending"
          ? reconciliation === "loading"
            ? "Refresh proposal ready; refreshing workspace status…"
            : "Refresh proposal ready"
          : "";

  const reconciliationWarning =
    reconciliation === "failed"
      ? "Refresh preparation succeeded, but workspace and review status could not refresh. The proposal remains ready for review."
      : "";

  return (
    <section className="page page--narrow">
      <Link
        className="back-link"
        to={`/browse/${encodeConceptRoute(concept.data.concept_id)}`}
      >
        <Icon name="back" />
        Back to the page
      </Link>
      <div className="page-header">
        <h1>Refresh a Synthesis</h1>
        <p className="page-lead">
          A model rewrites <strong>{concept.data.title}</strong> from what the
          wiki says now. You review the result before it is saved.
        </p>
      </div>
      <form className="form card" onSubmit={submit}>
        <div className="field">
          <label htmlFor="refresh-instruction">What should change?</label>
          <textarea
            id="refresh-instruction"
            aria-describedby="refresh-instruction-hint"
            required
            maxLength={MAX_INSTRUCTION_CHARACTERS}
            value={instruction}
            onChange={(event) => {
              setInstruction(event.currentTarget.value);
            }}
          />
          <span className="field-hint" id="refresh-instruction-hint">
            For example: add what the newest sources say about costs.
          </span>
        </div>
        <RequestOptions
          model={model}
          onModel={setModel}
          currentOnly={currentOnly}
          onCurrentOnly={setCurrentOnly}
          error={refresh.error}
        />
        <div className="form-actions">
          <button
            className="button--primary"
            type="submit"
            disabled={refresh.isPending || !!pending || prepared !== null}
          >
            Prepare proposal
          </button>
        </div>
      </form>
      {reconciliationWarning ? (
        <p
          className="notice notice--warning"
          aria-label="Refresh reconciliation warning"
          aria-live="polite"
          role="status"
        >
          {reconciliationWarning}
        </p>
      ) : status ? (
        <OperationProgress message={status} />
      ) : null}
      {refresh.error ? <RequestError error={refresh.error} /> : null}
      {prepared ? (
        <Answer answer={prepared.answer}>
          {prepared.status === "pending" ? (
            <p>
              <Link
                className="button button--primary"
                to={`/review/${prepared.review.review_id}`}
              >
                Review the refresh proposal
              </Link>
            </p>
          ) : null}
        </Answer>
      ) : null}
    </section>
  );
}
