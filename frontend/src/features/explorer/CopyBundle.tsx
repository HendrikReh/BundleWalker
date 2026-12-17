// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "../../api/queries";
import { RequestError } from "../../components/RequestError";
import { useOpenWorkspace } from "../workspaces/useBookmarks";

export function CopyBundle({ path }: { path: string }) {
  const client = useQueryClient();
  const launch = useOpenWorkspace();
  const [parent, setParent] = useState("");
  const [name, setName] = useState("");
  const preview = useMutation({
    mutationFn: () => apiClient.previewCopy(path),
    gcTime: 0,
  });
  const picker = useMutation({
    mutationFn: () => apiClient.pickDirectory(),
    onSuccess: (result) => {
      if (result.path) setParent(result.path);
    },
  });
  const create = useMutation({
    mutationFn: (digest: string) =>
      apiClient.copyBundle({ path, digest, parent, name: name.trim() }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["bookmarks"] });
    },
  });
  const error = preview.error ?? picker.error ?? create.error ?? launch.error;
  const manifest = preview.data;
  const created = create.data;
  return (
    <>
      {!created && (
        <button
          disabled={preview.isPending || create.isPending}
          onClick={() => {
            create.reset();
            preview.mutate();
          }}
        >
          {preview.isPending ? "Checking files…" : "Preview workspace copy"}
        </button>
      )}
      {error && <RequestError error={error} />}
      {created ? (
        <div role="status">
          Workspace created.{" "}
          <button
            disabled={launch.pending}
            onClick={() => launch.open(created)}
          >
            Open copy
          </button>
        </div>
      ) : (
        manifest && (
          <form
            className="card form x-copy"
            onSubmit={(e) => {
              e.preventDefault();
              if (!create.isPending) create.mutate(manifest.digest);
            }}
          >
            <h2>Create a separate workspace</h2>
            <p>
              The original stays unchanged. Check all {manifest.files.length}{" "}
              files ({manifest.size.toLocaleString()} bytes), including scripts
              and assets. Only copy material you trust. Hidden files and
              original sources outside the bundle stay behind. The new workspace
              adds an initialization log and maintains generated indexes.
            </p>
            <ul>
              {manifest.files.map((file) => (
                <li key={file}>
                  <code>{file}</code>
                </li>
              ))}
            </ul>
            <label className="field">
              Workspace name
              <input
                required
                value={name}
                maxLength={128}
                disabled={create.isPending}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <label className="field">
              Parent folder
              <input
                required
                value={parent}
                disabled={create.isPending}
                onChange={(e) => setParent(e.target.value)}
              />
            </label>
            <button
              type="button"
              disabled={picker.isPending || create.isPending}
              onClick={() => picker.mutate()}
            >
              Browse…
            </button>
            <output>
              {parent && name && parent.replace(/\/$/, "") + "/" + name.trim()}
            </output>
            <div className="x-actions">
              <button
                type="button"
                disabled={create.isPending}
                onClick={() => {
                  preview.reset();
                  create.reset();
                }}
              >
                Cancel
              </button>
              <button
                disabled={
                  !parent ||
                  !name.trim() ||
                  create.isPending ||
                  picker.isPending
                }
                className="button--primary"
                type="submit"
              >
                Create workspace copy
              </button>
            </div>
          </form>
        )
      )}
    </>
  );
}
