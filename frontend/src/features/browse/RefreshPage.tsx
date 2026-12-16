// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0
import { Evidence } from "../../components/Evidence";

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { queryKeys, useConcept, usePrepareRefresh } from "../../api/queries";
import type { WebRefreshResponse } from "../../api/contracts";
import { Icon } from "../../components/Icon";
import { MarkdownContent } from "../../components/MarkdownContent";
import { OperationProgress } from "../../components/OperationProgress";
import { PageRequestError, RequestError } from "../../components/RequestError";
import { encodeConceptRoute } from "../../routing/conceptRoute";
import { isRefreshEligibleConcept } from "./refresh";

const MAX_INSTRUCTION_CHARACTERS = 20_000;
const MAX_MODEL_CHARACTERS = 255;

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
  const navigate = useNavigate();

  async function reconcilePendingReview(reviewId: string) {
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
      ]);
      navigate(`/review/${encodeURIComponent(reviewId)}`);
    } catch {
      setReconciliation("failed");
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      refresh.isPending ||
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
        Loading concept…
      </p>
    );
  if (!isRefreshEligibleConcept(concept.data)) {
    return (
      <section className="page page--narrow">
        <h1>Prepare refresh</h1>
        <p className="notice notice--danger" role="alert">
          Only generated Synthesis concepts with canonical IDs can be refreshed.
        </p>
      </section>
    );
  }

  const status = refresh.isPending
    ? "Preparing refresh proposal…"
    : refresh.isError
      ? "Refresh preparation failed"
      : prepared?.status === "current"
        ? "Synthesis is already current; no review was created"
        : prepared?.status === "pending"
          ? reconciliation === "loading"
            ? "Refresh proposal ready; refreshing workspace status…"
            : "Refresh proposal ready"
          : "";

  const reconciliationWarning =
    reconciliation === "failed"
      ? "Refresh preparation succeeded, but workspace status could not refresh. The proposal remains ready for review."
      : "";

  return (
    <section className="page page--narrow knowledge-workbench">
      <Link
        className="back-link"
        to={`/browse/${encodeConceptRoute(concept.data.concept_id)}`}
      >
        <Icon name="back" />
        Back to the concept
      </Link>
      <div className="page-header">
        <h1>Prepare refresh</h1>
        <p className="page-lead">
          Update <strong>{concept.data.title}</strong> using current knowledge.
        </p>
      </div>
      <form className="form card" onSubmit={submit}>
        <label>
          <input
            type="checkbox"
            checked={currentOnly}
            onChange={(event) => setCurrentOnly(event.target.checked)}
          />{" "}
          Current sources only (follow replacements)
        </label>
        <div className="field">
          <label htmlFor="refresh-instruction">Refresh instruction</label>
          <textarea
            id="refresh-instruction"
            required
            maxLength={MAX_INSTRUCTION_CHARACTERS}
            value={instruction}
            onChange={(event) => {
              setInstruction(event.currentTarget.value);
            }}
          />
        </div>
        <div className="field field--compact">
          <label htmlFor="refresh-model">Model (optional)</label>
          <input
            id="refresh-model"
            maxLength={MAX_MODEL_CHARACTERS}
            value={model}
            aria-describedby="refresh-model-help"
            onChange={(event) => {
              setModel(event.currentTarget.value);
            }}
          />
          <span className="field-hint" id="refresh-model-help">
            Leave empty to use <code>BUNDLEWALKER_MODEL</code>.
          </span>
        </div>
        <div className="form-actions">
          <button
            className="button--primary"
            type="submit"
            disabled={refresh.isPending || prepared !== null}
          >
            Prepare refresh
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
        <article className="answer" aria-labelledby="refresh-answer-title">
          <h2 id="refresh-answer-title">{prepared.answer.title}</h2>
          <Evidence ids={prepared.answer.citations.map((c) => c.concept_id)} />
          <MarkdownContent
            markdown={prepared.answer.markdown}
            repeatedTitle={prepared.answer.title}
          />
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
        </article>
      ) : null}
    </section>
  );
}
