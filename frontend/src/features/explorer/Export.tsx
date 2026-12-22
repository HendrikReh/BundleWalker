// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { apiClient } from "../../api/queries";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { RequestError } from "../../components/RequestError";

/** Download the wiki, after saying what goes along and what stays. */
export function Export() {
  const [asking, setAsking] = useState(false);
  const download = useMutation({
    mutationFn: async () => {
      const { archive } = await apiClient.exportBundle();
      const bytes = Uint8Array.from(atob(archive), (c) => c.charCodeAt(0));
      const link = document.createElement("a");
      const url = URL.createObjectURL(
        new Blob([bytes], { type: "application/zip" }),
      );
      link.href = url;
      link.download = "okf-bundle.zip";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30_000);
    },
    gcTime: 0,
  });
  return (
    <>
      <button
        type="button"
        className="link-button"
        disabled={download.isPending}
        onClick={() => setAsking(true)}
      >
        {download.isPending ? "Preparing the ZIP file…" : "Download the wiki"}
      </button>
      {asking ? (
        <ConfirmDialog
          title="Download the wiki?"
          confirmLabel="Download"
          onCancel={() => setAsking(false)}
          onConfirm={() => {
            setAsking(false);
            download.mutate();
          }}
        >
          <p>
            The ZIP file holds all visible files of the wiki, with its assets
            and the summaries of your sources. The settings of the workspace and
            the originals stay here.
          </p>
          <p>Look for sensitive content before you share it.</p>
        </ConfirmDialog>
      ) : null}
      {download.error && <RequestError error={download.error} />}
    </>
  );
}
