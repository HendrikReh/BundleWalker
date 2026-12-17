// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { QueryClient } from "@tanstack/react-query";
import { apiClient, queryKeys } from "../../api/queries";

export const MAX_SOURCE_NAME_CHARACTERS = 255;
export const MAX_SOURCE_CHARACTERS = 1_000_000;
const MAX_SOURCE_BYTES = 4_000_000;

/** Keep the original UTF-8 bytes, including a leading BOM, when sending JSON text. */
export async function readSourceFile(
  file: File,
): Promise<{ content: string } | { error: string }> {
  const invalid = validateFileBeforeRead(file);
  if (invalid) return { error: invalid };
  let bytes: ArrayBuffer;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    return { error: "The selected file could not be read." };
  }
  let content: string;
  try {
    content = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(
      bytes,
    );
  } catch {
    return { error: "The selected file is not valid UTF-8." };
  }
  const error = validateSource(file.name, content);
  return error ? { error } : { content };
}

export async function refreshReview(queryClient: QueryClient) {
  await Promise.all([
    queryClient.invalidateQueries(
      { queryKey: queryKeys.workspace, refetchType: "none" },
      { throwOnError: true },
    ),
    queryClient.invalidateQueries(
      { queryKey: queryKeys.review, refetchType: "none" },
      { throwOnError: true },
    ),
  ]);
  const [freshWorkspace, freshReview] = await Promise.all([
    queryClient.fetchQuery({
      queryKey: queryKeys.workspace,
      queryFn: () => apiClient.workspace(),
      staleTime: 0,
    }),
    queryClient.fetchQuery({
      queryKey: queryKeys.review,
      queryFn: () => apiClient.review(),
      staleTime: 0,
    }),
  ]);

  const id = freshWorkspace.pending_review?.review_id;
  if (id !== freshReview?.review_id)
    throw new Error("Review state changed during refresh");
  return id;
}

function validateFileBeforeRead(file: File): string | null {
  const nameError = validateSourceName(file.name);
  if (nameError !== null) return nameError;
  if (file.size > MAX_SOURCE_BYTES) {
    return "The selected file exceeds the 4,000,000-byte limit.";
  }
  return null;
}

export function validateSource(
  sourceName: string,
  content: string,
): string | null {
  const nameError = validateSourceName(sourceName);
  if (nameError !== null) return nameError;
  if (content.trim().length === 0) return "Source content must not be blank.";
  if (content.length > MAX_SOURCE_CHARACTERS) {
    return "Source content exceeds the 1,000,000-character limit.";
  }
  if (new TextEncoder().encode(content).byteLength > MAX_SOURCE_BYTES) {
    return "Source content exceeds the 4,000,000-byte limit.";
  }
  return null;
}

function validateSourceName(sourceName: string): string | null {
  if (
    sourceName.length === 0 ||
    sourceName.length > MAX_SOURCE_NAME_CHARACTERS ||
    sourceName === "." ||
    sourceName === ".." ||
    sourceName.includes("/") ||
    sourceName.includes("\\") ||
    sourceName.includes(":") ||
    /[\u0000-\u001f\u007f-\u009f]/u.test(sourceName)
  ) {
    return "Use one safe source filename.";
  }
  const suffix = sourceName.endsWith(".md")
    ? ".md"
    : sourceName.endsWith(".txt")
      ? ".txt"
      : null;
  if (suffix === null) return "Source filename must end in .md or .txt.";
  if (sourceName.slice(0, -suffix.length).trim().length === 0) {
    return "Source filename must contain a usable name before its suffix.";
  }
  return null;
}
