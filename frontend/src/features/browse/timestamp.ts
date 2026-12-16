// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

/** Read the `timestamp` scalar of a page's metadata as a date, when it is one. */
export function metadataTimestamp(metadata: string | null): Date | null {
  if (metadata === null) return null;
  const match = /^timestamp:[ \t]*["']?([^"'\r\n]+?)["']?[ \t]*\r?$/mu.exec(
    metadata,
  );
  if (match === null) return null;
  const parsed = new Date((match[1] ?? "").replace(" ", "T"));
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}
