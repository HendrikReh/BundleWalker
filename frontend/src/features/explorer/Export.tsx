// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useMutation } from "@tanstack/react-query";
import { apiClient } from "../../api/queries";
import { RequestError } from "../../components/RequestError";

export function Export() {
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
        disabled={download.isPending}
        onClick={() => {
          if (
            window.confirm(
              "Download all visible wiki files, including assets and source summaries? Check for sensitive content before sharing. Workspace settings and raw originals stay local.",
            )
          )
            download.mutate();
        }}
      >
        {download.isPending ? "Preparing ZIP…" : "Download ZIP"}
      </button>
      {download.error && <RequestError error={download.error} />}
    </>
  );
}
