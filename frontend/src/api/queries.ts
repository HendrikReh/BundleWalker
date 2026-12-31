// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import {
  focusManager,
  queryOptions,
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { useEffect } from "react";

import type { WebLibraryRequest } from "./contracts";
import { ApiClient, ApiError } from "./client";

export const apiClient = new ApiClient();

export const queryKeys = {
  workspace: ["workspace"] as const,
  concepts: ["concepts"] as const,
  concept: (conceptId: string) => ["concept", conceptId] as const,
  search: (query: string, conceptType?: string) =>
    ["concept-search", query, conceptType ?? null] as const,
  lint: ["lint"] as const,
  ingestion: ["ingestion"] as const,
  synthesis: ["synthesis"] as const,
  refresh: (conceptId: string) => ["refresh", conceptId] as const,
  review: ["review"] as const,
};

export const workspaceQuery = queryOptions({
  queryKey: queryKeys.workspace,
  queryFn: () => apiClient.workspace(),
});

export const reviewQuery = queryOptions({
  queryKey: queryKeys.review,
  queryFn: () => apiClient.review(),
});

/** The state of pages: whether they were checked, are overdue, or were replaced. */
export function evidenceQuery(ids: readonly string[], digest?: string) {
  return queryOptions({
    queryKey: ["concept-evidence", ids, digest],
    queryFn: () => apiClient.evidence(ids),
    retry: false,
  });
}

/** The running program. It stays the same as long as the server runs. */
export function useAbout() {
  return useQuery({
    queryKey: ["about"],
    queryFn: () => apiClient.about(),
    staleTime: Infinity,
    retry: false,
  });
}

/** Never replay an old chain of cursors on refresh. Replace it with one new first page. */
function usePages<T extends { readonly next_cursor: string | null }>(
  queryKey: readonly unknown[],
  load: (cursor: string | null) => Promise<T>,
) {
  const client = useQueryClient();
  const result = useInfiniteQuery({
    queryKey,
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => load(pageParam),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  useEffect(
    () =>
      focusManager.subscribe((focused) => {
        if (!focused) return;
        const filter = { queryKey, exact: true };
        const query = client.getQueryCache().find(filter);
        if (query?.isStale() && query.state.fetchStatus === "idle") {
          void client.resetQueries(filter);
        }
      }),
    [client, queryKey],
  );
  const expired =
    result.error instanceof ApiError && result.error.code === "cursor_expired";
  return {
    ...result,
    expired,
    restart: () => client.resetQueries({ queryKey, exact: true }),
  };
}

export function useLibrary(selection: WebLibraryRequest) {
  return usePages([...queryKeys.concepts, selection], (cursor) =>
    apiClient.library(selection, cursor),
  );
}

export function useWorkspace(
  options: { readonly refetchOnMount: boolean; readonly startup?: boolean } = {
    refetchOnMount: true,
  },
) {
  return useQuery({
    ...workspaceQuery,
    queryFn: ({ client, queryKey }) =>
      apiClient.workspace(options.startup && !client.getQueryData(queryKey)),
    refetchOnMount: options.refetchOnMount,
  });
}

export function useConceptSearch(
  query: string,
  conceptType?: string,
  currentOnly = false,
) {
  return useQuery({
    queryKey: currentOnly
      ? [...queryKeys.search(query, conceptType), "current"]
      : queryKeys.search(query, conceptType),
    queryFn: () =>
      apiClient.searchConcepts({
        query,
        currentOnly,
        ...(conceptType === undefined ? {} : { conceptType }),
      }),
    enabled: query.length > 0,
  });
}

export function useConcept(conceptId: string) {
  return useQuery({
    queryKey: queryKeys.concept(conceptId),
    queryFn: () => apiClient.concept(conceptId),
    enabled: conceptId.length > 0,
  });
}

/** Read several concepts at once, each under the key that `useConcept` uses. */
export function useConcepts(conceptIds: readonly string[]) {
  return useQueries({
    queries: conceptIds.map((conceptId) => ({
      queryKey: queryKeys.concept(conceptId),
      queryFn: () => apiClient.concept(conceptId),
    })),
  });
}

export function useAsk() {
  return useMutation({
    mutationFn: (options: {
      readonly question: string;
      readonly current_only?: boolean;
      readonly model?: string | null;
    }) => apiClient.ask(options),
  });
}

/** The checks that need no model. */
export function useChecks() {
  return usePages(queryKeys.lint, (cursor) => apiClient.health(cursor));
}

/** The same checks and the advice of a model. */
export function useModelCheck() {
  return useMutation({
    mutationFn: (model: string | null) =>
      apiClient.lint({ semantic: true, model }),
  });
}

export function usePrepareIngestion() {
  return useMutation({
    mutationKey: queryKeys.ingestion,
    mutationFn: (options: {
      readonly source_name: string;
      readonly content: string;
      readonly model?: string | null;
    }) => apiClient.prepareIngestion(options),
  });
}

// A Current request can fail after it has already published the review.
// Refresh both records even if the submitting page has since unmounted.
function usePreparationError() {
  const client = useQueryClient();
  return async (error: Error) => {
    if (error instanceof ApiError && error.code === "review_stale") {
      await Promise.allSettled([
        client.fetchQuery({ ...workspaceQuery, staleTime: 0 }),
        client.fetchQuery({ ...reviewQuery, staleTime: 0 }),
      ]);
    }
  };
}

export function usePrepareSynthesis() {
  return useMutation({
    mutationKey: queryKeys.synthesis,
    onError: usePreparationError(),
    mutationFn: (options: {
      readonly question: string;
      readonly current_only?: boolean;
      readonly model?: string | null;
    }) => apiClient.prepareSynthesis(options),
  });
}

export function usePrepareRefresh(conceptId: string) {
  return useMutation({
    mutationKey: queryKeys.refresh(conceptId),
    onError: usePreparationError(),
    mutationFn: (options: {
      readonly instruction: string;
      readonly current_only?: boolean;
      readonly concept_id: string;
      readonly model?: string | null;
    }) => apiClient.prepareRefresh(options),
  });
}

export function useReview() {
  return useQuery(reviewQuery);
}

export function useApplyReview() {
  return useMutation({
    mutationFn: (reviewId: string) => apiClient.applyReview(reviewId),
  });
}

export function useDiscardReview() {
  return useMutation({
    mutationFn: (reviewId: string) => apiClient.discardReview(reviewId),
  });
}
