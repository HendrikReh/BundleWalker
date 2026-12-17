// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { QueryClient } from "@tanstack/react-query";

import { ApiError } from "./client";

// Long enough that readers who mount one after another share an answer, short enough
// that a tab which becomes visible again still asks for what another program changed.
const CURRENT_FOR_MS = 1_000;

/**
 * Ask again only when the server said that asking again can help, and only once.
 *
 * The one such answer to a read is a busy workspace, for which the server has already
 * waited. Any other failure stays a failure, so it is shown at once and not after
 * three more silent attempts.
 */
function askOnceMore(failureCount: number, error: unknown): boolean {
  return error instanceof ApiError && error.retryable && failureCount < 1;
}

/** The rules by which the cockpit reads from and writes to its local server. */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // The server is this computer: a lost network connection does not cut it off.
        networkMode: "always",
        retry: askOnceMore,
        staleTime: CURRENT_FOR_MS,
      },
      // A write is never repeated on its own. The person decides what happens next.
      mutations: { networkMode: "always", retry: false },
    },
  });
}
