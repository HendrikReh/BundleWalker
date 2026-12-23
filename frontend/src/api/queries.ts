// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import {
  queryOptions,
  useInfiniteQuery,
  useMutation,
  useQueries,
  useQuery,
} from "@tanstack/react-query";

import { ApiClient } from "./client";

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

/**
 * The snapshot of the whole wiki, with every text and every link in it.
 *
 * It can be large, so a page asks for it only if it needs more than one concept at once.
 */
export function useBundle(enabled = true) {
  return useQuery({
    queryKey: ["explorer"],
    queryFn: () => apiClient.explore(),
    enabled,
    refetchOnWindowFocus: false,
    retry: false,
    gcTime: 60_000,
  });
}

export function useWorkspace(
  options: { readonly refetchOnMount: boolean } = { refetchOnMount: true },
) {
  return useQuery({
    ...workspaceQuery,
    refetchOnMount: options.refetchOnMount,
  });
}

export function useConceptPages() {
  return useInfiniteQuery({
    queryKey: queryKeys.concepts,
    initialPageParam: null as string | null,
    queryFn: ({ pageParam }) => apiClient.concepts({ cursor: pageParam }),
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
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
  return useQuery({
    queryKey: queryKeys.lint,
    queryFn: () => apiClient.lint({ semantic: false, model: null }),
    refetchOnWindowFocus: false,
  });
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

export function usePrepareSynthesis() {
  return useMutation({
    mutationKey: queryKeys.synthesis,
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
