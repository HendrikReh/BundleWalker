// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { QueryClient } from "@tanstack/react-query";

import { reviewQuery, workspaceQuery } from "./queries";

/**
 * Read the workspace and its pending review again, and return the ID both agree on.
 *
 * Fails if either cannot be read or if they name different reviews.
 */
export async function refreshReview(
  client: QueryClient,
): Promise<string | undefined> {
  // Should a read below fail, the old answer must not count as current.
  await Promise.all(
    [workspaceQuery, reviewQuery].map(({ queryKey }) =>
      client.invalidateQueries(
        { queryKey, refetchType: "none" },
        { throwOnError: true },
      ),
    ),
  );
  const [workspace, review] = await Promise.all([
    client.fetchQuery({ ...workspaceQuery, staleTime: 0 }),
    client.fetchQuery({ ...reviewQuery, staleTime: 0 }),
  ]);
  const id = workspace.pending_review?.review_id;
  if (id !== review?.review_id)
    throw new Error("Review state changed during refresh");
  return id;
}

/** Whether the server now has exactly this proposal pending. A failed read is a no. */
export async function confirmReview(
  client: QueryClient,
  reviewId: string,
): Promise<boolean> {
  try {
    return (await refreshReview(client)) === reviewId;
  } catch {
    return false;
  }
}
