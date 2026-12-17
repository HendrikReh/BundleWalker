// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0
import { Evidence } from "../../components/Evidence";

import { useState } from "react";
import type { FormEvent } from "react";

import { useAsk } from "../../api/queries";
import { MarkdownContent } from "../../components/MarkdownContent";
import { OperationProgress } from "../../components/OperationProgress";
import { RequestError } from "../../components/RequestError";
import { SynthesisAction } from "./SynthesisAction";

const MAX_QUESTION_CHARACTERS = 20_000;
const MAX_MODEL_CHARACTERS = 255;

export function AskPage() {
  const [question, setQuestion] = useState("");
  const [currentOnly, setCurrentOnly] = useState(false);
  const [model, setModel] = useState("");
  const ask = useAsk();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (ask.isPending) return;
    ask.mutate({
      question,
      model: model.trim() || null,
      ...(currentOnly ? { current_only: true } : {}),
    });
  }

  const status = ask.isPending
    ? "Asking the knowledge base…"
    : ask.isError
      ? "Ask failed"
      : ask.data
        ? "Answer ready"
        : "";

  return (
    <section className="page page--narrow knowledge-workbench">
      <div className="page-header">
        <h1>Ask</h1>
        <p className="page-lead">
          Ask one read-only question and receive a cited answer.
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
        <div className="field field--compact">
          <label htmlFor="ask-model">Model (optional)</label>
          <input
            id="ask-model"
            value={model}
            maxLength={MAX_MODEL_CHARACTERS}
            aria-describedby="ask-model-help"
            onChange={(event) => {
              setModel(event.currentTarget.value);
            }}
          />
          <span className="field-hint" id="ask-model-help">
            Leave empty to use <code>BUNDLEWALKER_MODEL</code>.
          </span>
        </div>
        <p className="field-hint">
          Asking only reads. Preparing a synthesis also drafts a Synthesis page
          from the answer and opens it for review.
        </p>
        <div className="form-actions">
          <button
            className="button--primary"
            type="submit"
            disabled={ask.isPending}
          >
            Ask
          </button>
          <SynthesisAction
            currentOnly={currentOnly}
            question={question}
            model={model}
          />
        </div>
      </form>
      {status ? <OperationProgress message={status} /> : null}
      {ask.error ? <RequestError error={ask.error} /> : null}
      {ask.data ? (
        <article className="answer" aria-labelledby="ask-answer-title">
          <h2 id="ask-answer-title">{ask.data.title}</h2>
          <Evidence ids={ask.data.citations.map((c) => c.concept_id)} />
          <MarkdownContent
            markdown={ask.data.markdown}
            repeatedTitle={ask.data.title}
          />
        </article>
      ) : null}
    </section>
  );
}
