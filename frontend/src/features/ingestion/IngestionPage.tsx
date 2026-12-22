// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { DragEvent, FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { confirmReview } from "../../api/pendingReview";
import { usePrepareIngestion } from "../../api/queries";
import type { WebIngestionResponse } from "../../api/contracts";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { OperationProgress } from "../../components/OperationProgress";
import { RequestError } from "../../components/RequestError";
import { RequestOptions } from "../../components/RequestOptions";

import {
  MAX_SOURCE_CHARACTERS,
  MAX_SOURCE_NAME_CHARACTERS,
  readSourceFile,
  validateSource,
} from "./source";
import { useImportQueue } from "./useImportQueue";
import { Capture } from "./Capture";
import { ImportQueuePage } from "./ImportQueuePage";

type SourceMode = "paste" | "file" | "convert";

const SOURCE_MODES: readonly (readonly [SourceMode, string])[] = [
  ["paste", "Paste text"],
  ["file", "Choose files"],
  ["convert", "PDF or web page"],
];

export default function IngestionPage() {
  const imports = useImportQueue();
  if (imports.items.length) return <ImportQueuePage />;
  return <IngestionForm />;
}

interface ExtractedText {
  readonly name: string;
  readonly content: string;
}

function IngestionForm() {
  const imports = useImportQueue();
  const [mode, setMode] = useState<SourceMode>("paste");
  const [sourceName, setSourceName] = useState("pasted-notes.md");
  const [content, setContent] = useState("");
  const [files, setFiles] = useState<readonly File[]>([]);
  const [reading, setReading] = useState(false);
  const multiple = mode === "file" && files.length > 1;
  const [model, setModel] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [prepared, setPrepared] = useState<WebIngestionResponse | null>(null);
  const [reconciliation, setReconciliation] = useState<
    "idle" | "loading" | "failed"
  >("idle");
  // A text that waits for the answer whether it may take the place of the draft.
  const [replacement, setReplacement] = useState<ExtractedText | null>(null);
  const validationErrorRef = useRef<HTMLParagraphElement>(null);
  const prepare = usePrepareIngestion();
  const queryClient = useQueryClient();
  const navigate = useNavigate();

  useEffect(() => {
    if (validationError !== null) validationErrorRef.current?.focus();
  }, [validationError]);

  function chooseMode(nextMode: SourceMode) {
    setMode(nextMode);
    setValidationError(null);
    prepare.reset();
  }

  function takeText({ name, content }: ExtractedText) {
    setReplacement(null);
    chooseMode("paste");
    setFiles([]);
    setSourceName(name);
    setContent(content);
  }

  function addFiles(files: FileList | readonly File[]) {
    if (files.length === 0 || busy) return;
    const added = Array.from(files);
    setFiles((previous) => [...previous, ...added]);
    setValidationError(null);
    prepare.reset();
  }

  const busy = reading || prepare.isPending || prepared?.status === "pending";

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setValidationError(null);

    if (multiple) {
      imports.start(files, model.trim() || null);
      return;
    }

    let activeName = sourceName;
    let activeContent = content;
    if (mode === "file") {
      const file = files[0];
      if (!file) {
        setValidationError("Choose one or more Markdown or text files.");
        return;
      }
      setReading(true);
      const source = await readSourceFile(file);
      setReading(false);
      if ("error" in source) {
        setValidationError(source.error);
        return;
      }
      activeName = file.name;
      activeContent = source.content;
    } else {
      const inputError = validateSource(activeName, activeContent);
      if (inputError !== null) {
        setValidationError(inputError);
        return;
      }
    }

    let result: WebIngestionResponse;
    try {
      result = await prepare.mutateAsync({
        source_name: activeName,
        content: activeContent,
        model: model.trim() || null,
      });
    } catch {
      return;
    }
    if (result.status === "pending") {
      setPrepared(result);
      setReconciliation("loading");
      const id = result.review.review_id;
      if (await confirmReview(queryClient, id)) navigate(`/review/${id}`);
      else setReconciliation("failed");
    }
  }

  function dropFile(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    addFiles(event.dataTransfer.files);
  }

  const draft = content !== "";
  const status = prepare.isPending
    ? "The model is reading the source and drafting pages…"
    : prepare.isError
      ? "No proposal was prepared"
      : reconciliation === "loading"
        ? "Proposal ready; opening it…"
        : prepare.data?.status === "duplicate"
          ? "No changes prepared"
          : "";

  const reconciliationWarning =
    reconciliation === "failed"
      ? "The proposal was prepared, but its state could not be confirmed. It stays ready for review."
      : "";

  return (
    <section className="page page--narrow">
      <div className="page-header">
        <h1>Add source</h1>
        <p className="page-lead">
          A model drafts pages from your text. You review the proposal, and
          nothing is saved until you apply it.
        </p>
      </div>
      <div className="form card">
        <fieldset className="segmented" disabled={busy}>
          <legend>What do you have?</legend>
          {SOURCE_MODES.map(([value, label]) => (
            <label key={value}>
              <input
                type="radio"
                name="source-mode"
                checked={mode === value}
                onChange={() => chooseMode(value)}
              />
              {label}
            </label>
          ))}
        </fieldset>
        {mode === "convert" ? (
          <Capture
            disabled={busy}
            onPreview={(name, content) => {
              if (draft || files.length > 0) setReplacement({ name, content });
              else takeText({ name, content });
            }}
          />
        ) : (
          <form className="form" onSubmit={(event) => void submit(event)}>
            {mode === "paste" ? (
              <>
                <div className="field">
                  <label htmlFor="ingestion-content">Text</label>
                  <textarea
                    id="ingestion-content"
                    value={content}
                    required
                    maxLength={MAX_SOURCE_CHARACTERS}
                    aria-describedby="ingestion-content-help"
                    onChange={(event) => {
                      setContent(event.currentTarget.value);
                    }}
                  />
                  <span className="field-hint" id="ingestion-content-help">
                    Up to 1,000,000 characters.
                  </span>
                </div>
                <div className="field field--compact">
                  <label htmlFor="ingestion-source-name">File name</label>
                  <input
                    id="ingestion-source-name"
                    value={sourceName}
                    required
                    maxLength={MAX_SOURCE_NAME_CHARACTERS}
                    aria-describedby="ingestion-name-help"
                    onChange={(event) => {
                      setSourceName(event.currentTarget.value);
                    }}
                  />
                  <span className="field-hint" id="ingestion-name-help">
                    The original is kept under this name. It ends in .md or
                    .txt.
                  </span>
                </div>
              </>
            ) : (
              <div
                className="file-drop-target"
                data-testid="file-drop-target"
                onDragOver={(event) => {
                  event.preventDefault();
                }}
                onDrop={dropFile}
              >
                <div className="file-picker">
                  <label className="button" htmlFor="ingestion-file">
                    Add files
                  </label>
                  <input
                    className="visually-hidden"
                    id="ingestion-file"
                    type="file"
                    multiple
                    accept=".md,.txt"
                    disabled={busy}
                    onChange={(event) => {
                      addFiles(event.currentTarget.files ?? []);
                      event.currentTarget.value = "";
                    }}
                  />
                  <span role="status">
                    {files.length === 0
                      ? "Or drop files here"
                      : files.length === 1
                        ? "1 file selected"
                        : files.length + " files selected"}
                  </span>
                </div>
                <p className="field-hint">
                  Markdown or text files in UTF-8 (.md, .txt), up to 4 MB each.
                  Several files become one proposal each, in this order.
                </p>
                {files.length > 0 && (
                  <>
                    <ol
                      className="import-selection"
                      aria-label="Selected files"
                    >
                      {files.map((file, index) => (
                        <li key={index}>
                          <span>
                            {files.length === 1
                              ? "Selected: " + file.name
                              : file.name}
                          </span>
                          <button
                            className="link-button"
                            type="button"
                            disabled={busy}
                            aria-label={"Remove " + file.name}
                            onClick={() => {
                              setFiles(files.filter((_, i) => i !== index));
                              setValidationError(null);
                              prepare.reset();
                            }}
                          >
                            Remove
                          </button>
                        </li>
                      ))}
                    </ol>
                  </>
                )}
              </div>
            )}

            <RequestOptions
              model={model}
              onModel={setModel}
              error={prepare.error}
            />
            {multiple ? (
              <p className="field-hint">
                Each new file asks your model once. You decide on each proposal
                before the next file starts. Keep this tab open until the end.
              </p>
            ) : null}
            <div className="form-actions">
              <button
                className="button--primary"
                type="submit"
                disabled={busy || (multiple && imports.blocked)}
              >
                {multiple ? "Start import" : "Prepare proposal"}
              </button>
            </div>
          </form>
        )}
      </div>
      {replacement === null ? null : (
        <ConfirmDialog
          title="Replace your draft?"
          confirmLabel="Replace"
          onCancel={() => setReplacement(null)}
          onConfirm={() => takeText(replacement)}
        >
          <p>
            The extracted text takes the place of the text and the files that
            you entered here.
          </p>
        </ConfirmDialog>
      )}

      {reconciliationWarning ? (
        <p
          className="notice notice--warning"
          aria-label="Ingestion reconciliation warning"
          aria-live="polite"
          role="status"
        >
          {reconciliationWarning}
        </p>
      ) : (
        <OperationProgress message={status} />
      )}
      {validationError ? (
        <p
          className="notice notice--danger"
          ref={validationErrorRef}
          role="alert"
          tabIndex={-1}
        >
          {validationError}
        </p>
      ) : null}
      {prepare.error ? <RequestError error={prepare.error} /> : null}
      {prepare.data?.status === "duplicate" ? (
        <p className="notice notice--info">
          This source is already in the wiki. Nothing was changed.
        </p>
      ) : null}
      {prepared?.status === "pending" && reconciliation === "failed" ? (
        <>
          <p>{prepared.review.summary}</p>
          <p>
            <Link
              className="button button--primary"
              to={`/review/${prepared.review.review_id}`}
            >
              Review the proposal
            </Link>
          </p>
        </>
      ) : null}
    </section>
  );
}
