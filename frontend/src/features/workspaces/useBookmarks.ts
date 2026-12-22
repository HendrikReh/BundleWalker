// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../api/queries";
import { encodeConceptRoute } from "../../routing/conceptRoute";
import type {
  WebBookmark,
  WebBookmarkRequest,
  WebBookmarksResponse,
  WebCreateWorkspaceRequest,
} from "../../api/contracts";

const queryKey = ["bookmarks"] as const;

export function useBookmarks() {
  return useQuery({
    queryKey,
    queryFn: () => apiClient.bookmarks(),
    staleTime: 0,
  });
}

export function useChangeBookmarks() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (change: () => Promise<WebBookmarksResponse>) => change(),
    onSuccess: (list) => client.setQueryData(queryKey, list),
  });
}

export function useCreateWorkspace() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (request: WebCreateWorkspaceRequest) =>
      apiClient.createWorkspace(request),
    gcTime: 0,
    onSuccess: () => {
      void client.invalidateQueries({ queryKey });
    },
  });
}

export function useOpenWorkspace() {
  const client = useQueryClient();
  const launch = useMutation({
    mutationFn: ({ id }: WebBookmarkRequest) => apiClient.openBookmark({ id }),
    onSettled: () => {
      void client.invalidateQueries({ queryKey });
    },
  });

  async function open(
    item: WebBookmarkRequest | Promise<WebBookmarkRequest>,
    concept?: string,
  ) {
    // Reserve a tab during the click, before creation or the access check can finish.
    const tab = window.open("about:blank", "_blank");
    if (tab) tab.opener = null;
    try {
      const base = await launch.mutateAsync(await item);
      const path = concept
        ? base + "browse/" + encodeConceptRoute(concept)
        : base;
      if (tab) tab.location.replace(path);
      else window.location.assign(path);
    } catch {
      // The mutation error is shown beside the control in the original tab.
      tab?.close();
    }
  }

  return { open, pending: launch.isPending, error: launch.error };
}

export function workspaceGroups(items: readonly WebBookmark[]) {
  return [
    { title: "Favorites", entries: items.filter((i) => i.favorite) },
    {
      title: "Recently opened",
      entries: items.filter((i) => !i.favorite && i.last_opened),
    },
    {
      title: "Saved",
      entries: items.filter((i) => !i.favorite && !i.last_opened),
    },
  ];
}
