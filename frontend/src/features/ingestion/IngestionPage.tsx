// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { DragEvent, FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { usePrepareIngestion } from "../../api/queries";
import type { WebIngestionResponse } from "../../api/contracts";
import { OperationProgress } from "../../components/OperationProgress";
import { RequestError } from "../../components/RequestError";

import {
  MAX_SOURCE_CHARACTERS,
  MAX_SOURCE_NAME_CHARACTERS,
  readSourceFile,
  refreshReview,
  validateSource,
} from "./source";
import { useImportQueue } from "./useImportQueue";
import { Capture } from "./Capture";
import { ImportQueuePage } from "./ImportQueuePage";

const MAX_MODEL_CHARACTERS = 255;

type SourceMode = "paste" | "file";

export default function IngestionPage() {
  const imports = useImportQueue();
  if (imports.items.length) return <ImportQueuePage />;
  return <IngestionForm />;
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
      try {
        if ((await refreshReview(queryClient)) !== result.review.review_id) {
          setReconciliation("failed");
          return;
        }
        navigate(`/review/${result.review.review_id}`);
      } catch {
        setReconciliation("failed");
      }
    }
  }

  function dropFile(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    addFiles(event.dataTransfer.files);
  }

  const status = prepare.isPending
    ? "Preparing ingestion…"
    : prepare.isError
      ? "Ingestion preparation failed"
      : reconciliation === "loading"
        ? "Ingestion proposal ready; refreshing workspace and review status…"
        : prepare.data?.status === "duplicate"
          ? "No changes prepared"
          : "";

  const reconciliationWarning =
    reconciliation === "failed"
      ? "Ingestion preparation succeeded, but workspace and review status could not refresh. The proposal remains ready for review."
      : "";

  return (
    <section className="page page--narrow knowledge-workbench ingestion-workbench">
      <div className="page-header">
        <h1>New ingestion</h1>
        <p className="page-lead">
          Paste text or choose UTF-8 <code>.md</code> or <code>.txt</code>{" "}
          files. Each source is limited to 1,000,000 characters and 4,000,000
          UTF-8 bytes.
        </p>
      </div>
      <Capture
        disabled={busy}
        onPreview={(name, text) => {
          if (
            (content || files.length) &&
            !window.confirm(
              "Replace your current ingestion draft with the extracted text?",
            )
          )
            return;
          chooseMode("paste");
          setFiles([]);
          setSourceName(name);
          setContent(text);
          document.getElementById("ingestion-source-name")?.focus();
        }}
      />
      <form className="form card" onSubmit={(event) => void submit(event)}>
        <fieldset className="segmented" disabled={busy}>
          <legend>Source input</legend>
          <label>
            <input
              type="radio"
              name="source-mode"
              checked={mode === "paste"}
              onChange={() => {
                chooseMode("paste");
              }}
            />
            Paste text
          </label>
          <label>
            <input
              type="radio"
              name="source-mode"
              checked={mode === "file"}
              onChange={() => {
                chooseMode("file");
              }}
            />
            Choose files
          </label>
        </fieldset>

        {mode === "paste" ? (
          <>
            <div className="field field--compact">
              <label htmlFor="ingestion-source-name">Source filename</label>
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
                Use one simple filename ending in .md or .txt.
              </span>
            </div>
            <div className="field">
              <label htmlFor="ingestion-content">Content</label>
              <textarea
                id="ingestion-content"
                value={content}
                required
                maxLength={MAX_SOURCE_CHARACTERS}
                onChange={(event) => {
                  setContent(event.currentTarget.value);
                }}
              />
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
            {files.length > 0 && (
              <>
                <p>Choose or drop more files to append them in order.</p>
                <ol className="import-selection" aria-label="Selected files">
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

        <div className="field field--compact">
          <label htmlFor="ingestion-model">Model (optional)</label>
          <input
            id="ingestion-model"
            value={model}
            maxLength={MAX_MODEL_CHARACTERS}
            aria-describedby="ingestion-model-help"
            onChange={(event) => {
              setModel(event.currentTarget.value);
            }}
          />
          <span className="field-hint" id="ingestion-model-help">
            Leave empty to use <code>BUNDLEWALKER_MODEL</code>.
          </span>
        </div>
        <p className="field-hint">
          {multiple
            ? "Each new file may use your model. Review each proposal before the next file starts. Keep this tab open to retain the queue."
            : "Review the proposal before it changes the knowledge bundle."}
        </p>
        <div className="form-actions">
          <button
            className="button--primary"
            type="submit"
            disabled={busy || (multiple && imports.blocked)}
          >
            {multiple ? "Start import" : "Prepare ingestion"}
          </button>
        </div>
      </form>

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
          This source is already in the knowledge base.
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
              Review the ingestion proposal
            </Link>
          </p>
        </>
      ) : null}
    </section>
  );
}
