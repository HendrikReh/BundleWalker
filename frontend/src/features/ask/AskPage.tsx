// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

import type { WebSynthesisResponse } from "../../api/contracts";
import { confirmReview } from "../../api/pendingReview";
import { useAsk, usePrepareSynthesis, useWorkspace } from "../../api/queries";
import { Answer } from "../../components/Answer";
import { OperationProgress } from "../../components/OperationProgress";
import { RequestError } from "../../components/RequestError";
import { RequestOptions } from "../../components/RequestOptions";

const MAX_QUESTION_CHARACTERS = 20_000;

/** Ask the wiki. An answer is only read, or it becomes the draft of a page. */
export function AskPage() {
  const queryClient = useQueryClient();
  const pending = useWorkspace({ refetchOnMount: false }).data?.pending_review;
  const [question, setQuestion] = useState("");
  const [currentOnly, setCurrentOnly] = useState(false);
  const [model, setModel] = useState("");
  const [latest, setLatest] = useState<"answer" | "draft">("answer");
  const [prepared, setPrepared] = useState<WebSynthesisResponse | null>(null);
  const [confirmation, setConfirmation] = useState<
    "idle" | "loading" | "complete" | "failed"
  >("idle");
  const ask = useAsk();
  const draft = usePrepareSynthesis();
  const busy = ask.isPending || draft.isPending;

  function request() {
    return {
      question,
      model: model.trim() || null,
      ...(currentOnly ? { current_only: true } : {}),
    };
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setLatest("answer");
    ask.mutate(request());
  }

  function prepareDraft() {
    if (busy || pending || prepared !== null || !question.trim()) return;
    setLatest("draft");
    draft.mutate(request(), {
      onSuccess: (result) => {
        setPrepared(result);
        setConfirmation("loading");
        void confirmReview(queryClient, result.review.review_id).then(
          (confirmed) => setConfirmation(confirmed ? "complete" : "failed"),
        );
      },
    });
  }

  const operation = latest === "answer" ? ask : draft;
  const status =
    latest === "answer"
      ? ask.isPending
        ? "Asking the wiki…"
        : ask.isError
          ? "Ask failed"
          : ask.data
            ? "Answer ready"
            : ""
      : draft.isPending
        ? "Asking the wiki and drafting a page…"
        : draft.isError
          ? "Drafting failed"
          : confirmation === "loading"
            ? "Draft ready; refreshing workspace status…"
            : prepared
              ? "Draft ready for review"
              : "";

  return (
    <section className="page page--narrow">
      <div className="page-header">
        <h1>Ask</h1>
        <p className="page-lead">
          The answer comes from your wiki and cites the pages it rests on.
        </p>
      </div>
      <form className="form card" onSubmit={submit}>
        <div className="field">
          <label htmlFor="ask-question">Question</label>
          <textarea
            id="ask-question"
            value={question}
            required
            maxLength={MAX_QUESTION_CHARACTERS}
            onChange={(event) => {
              setQuestion(event.currentTarget.value);
            }}
          />
        </div>
        <RequestOptions
          model={model}
          onModel={setModel}
          currentOnly={currentOnly}
          onCurrentOnly={setCurrentOnly}
          error={operation.error}
        />
        <div className="form-actions">
          <button className="button--primary" type="submit" disabled={busy}>
            Ask
          </button>
          <button
            type="button"
            disabled={
              busy || !!pending || prepared !== null || !question.trim()
            }
            onClick={prepareDraft}
          >
            Ask and draft a page
          </button>
        </div>
        <p className="field-hint">
          <strong>Ask</strong> changes nothing.{" "}
          <strong>Ask and draft a page</strong> also proposes the answer as a
          Synthesis page, which you review before it is saved.
        </p>
      </form>
      {latest === "draft" && confirmation === "failed" ? (
        <p
          className="notice notice--warning"
          aria-label="Draft status warning"
          aria-live="polite"
          role="status"
        >
          The draft was prepared, but its review could not be confirmed. The
          answer is kept here. Reload the page to see whether the proposal is
          waiting in Review.
        </p>
      ) : status ? (
        <OperationProgress message={status} />
      ) : null}
      {operation.error ? <RequestError error={operation.error} /> : null}
      {latest === "answer" && ask.data ? <Answer answer={ask.data} /> : null}
      {latest === "draft" && prepared ? (
        <Answer answer={prepared.answer}>
          {confirmation === "complete" ? (
            <p>
              <Link
                className="button button--primary"
                to={`/review/${prepared.review.review_id}`}
              >
                Review the drafted page
              </Link>
            </p>
          ) : null}
        </Answer>
      ) : null}
    </section>
  );
}
