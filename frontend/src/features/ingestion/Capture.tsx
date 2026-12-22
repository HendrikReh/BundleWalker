// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { apiClient } from "../../api/queries";
import { RequestError } from "../../components/RequestError";

async function encodeFile(file: File) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  const blocks = [];
  for (let i = 0; i < bytes.length; i += 24576)
    blocks.push(btoa(String.fromCharCode(...bytes.subarray(i, i + 24576))));
  return blocks.join("");
}

export function Capture({
  disabled,
  onPreview,
}: {
  disabled: boolean;
  onPreview: (name: string, content: string) => void;
}) {
  const [file, setFile] = useState<File>();
  const [url, setUrl] = useState("");
  const [web, setWeb] = useState(false);
  const preview = useMutation({
    mutationFn: async () => {
      if (web) return apiClient.capture({ kind: "url", data: url.trim() });
      if (!file) throw new Error();
      return apiClient.capture({
        kind: /\.pdf$/i.test(file.name) ? "pdf" : "html",
        data: await encodeFile(file),
      });
    },
    gcTime: 0,
  });
  const invalid =
    file &&
    (!/\.(pdf|html?)$/i.test(file.name) ||
      file.size > 3_000_000 ||
      file.size === 0);
  return (
    <div className="capture">
      <form
        className="form"
        onSubmit={(e) => {
          e.preventDefault();
          if (!disabled && !preview.isPending) preview.mutate();
        }}
      >
        <fieldset disabled={disabled || preview.isPending}>
          <legend className="visually-hidden">Where is it?</legend>
          <label>
            <input
              type="radio"
              name="capture"
              checked={!web}
              onChange={() => {
                setWeb(false);
                preview.reset();
              }}
            />
            A PDF or HTML file
          </label>
          <label>
            <input
              type="radio"
              name="capture"
              checked={web}
              onChange={() => {
                setWeb(true);
                preview.reset();
              }}
            />
            A public web page
          </label>
          {web ? (
            <div className="field">
              <label htmlFor="capture-url">Web address</label>
              <input
                id="capture-url"
                type="url"
                required
                maxLength={2048}
                placeholder="https://example.org/article"
                value={url}
                onChange={(e) => {
                  setUrl(e.target.value);
                  preview.reset();
                }}
              />
              <p className="field-hint">
                BundleWalker opens this HTTPS address itself and writes it into
                the text, so do not use a secret link. Pages that redirect or
                need a sign-in do not work.
              </p>
            </div>
          ) : (
            <div className="field">
              <label htmlFor="capture-file">File</label>
              <input
                type="file"
                id="capture-file"
                required
                accept=".pdf,.htm,.html"
                onChange={(e) => {
                  setFile(e.currentTarget.files?.[0]);
                  preview.reset();
                }}
              />
              <p className="field-hint">
                Up to 3 MB. A PDF needs text that you can select, since scans
                are not read, and at most 200 pages. HTML must be UTF-8.
              </p>
              {invalid && (
                <p role="alert">
                  Choose a nonempty PDF or HTML file up to 3 MB.
                </p>
              )}
            </div>
          )}
          <button type="submit" disabled={web ? !url.trim() : !file || invalid}>
            {preview.isPending ? "Extracting…" : "Extract text"}
          </button>
        </fieldset>
      </form>
      {preview.error && <RequestError error={preview.error} />}
      {preview.data && (
        <>
          <label htmlFor="capture-preview">Extracted text</label>
          <textarea
            id="capture-preview"
            readOnly
            value={preview.data.content}
            rows={8}
          />
          <p>
            Check it for missing text, private details and unwanted
            instructions. No model has read it yet.
          </p>
          <button
            type="button"
            disabled={disabled}
            onClick={() => {
              const name = web
                ? "web-page"
                : file?.name.replace(/\.[^.]+$/, "").slice(0, 120) ||
                  "document";
              onPreview(name + ".txt", preview.data.content);
              preview.reset();
            }}
          >
            Use this text
          </button>
        </>
      )}
    </div>
  );
}
