// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiClient } from "../../api/queries";
import type { WebBookmark, WebBookmarksResponse } from "../../api/contracts";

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

export function useOpenWorkspace() {
  const client = useQueryClient();
  const launch = useMutation({
    mutationFn: (item: WebBookmark) => apiClient.openBookmark({ id: item.id }),
    onSettled: () => {
      void client.invalidateQueries({ queryKey });
    },
  });

  async function open(item: WebBookmark) {
    // Reserve a tab during the click, before the asynchronous access check.
    const tab = window.open("about:blank", "_blank");
    if (tab) tab.opener = null;
    try {
      const path = await launch.mutateAsync(item);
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
