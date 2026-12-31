// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ReactNode } from "react";
import { useMemo } from "react";

import type { BundlePage, BundleIssue, View } from "../../api/contracts";
import { useQuery } from "@tanstack/react-query";
import { ApiError } from "../../api/client";
import { apiClient } from "../../api/queries";
import { RequestError } from "../../components/RequestError";

/** A digest-bound selection of the pages needed for this view. */
export function WithNeighborhood({
  id,
  view,
  digest,
  children,
}: {
  readonly id: string;
  readonly view: View;
  /** The revision that is on the screen. Another one must not take its place unnoticed. */
  readonly digest: string;
  readonly children: (
    page: BundlePage,
    pages: ReadonlyMap<string, BundlePage>,
    issues: readonly BundleIssue[],
  ) => ReactNode;
}) {
  const bundle = useQuery({
    queryKey: ["neighborhood", id, digest, view],
    queryFn: () => apiClient.neighborhood({ id, digest, view }),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const pages = useMemo(
    () => new Map((bundle.data?.pages ?? []).map((p) => [p.id, p])),
    [bundle.data],
  );
  const page = pages.get(id);
  if (page?.digest === digest && bundle.data)
    return (
      <>
        {bundle.data.truncated ? (
          <p role="status">
            Only part of this network is shown. Open a linked page to continue.
          </p>
        ) : null}
        {children(page, pages, bundle.data.issues)}
      </>
    );
  if (
    bundle.error &&
    !(
      bundle.error instanceof ApiError && bundle.error.code === "cursor_expired"
    )
  )
    return <RequestError error={bundle.error} />;
  if (bundle.isFetching)
    return (
      <p className="loading-state" role="status">
        Reading linked pages…
      </p>
    );
  return (
    <p className="notice notice--warning" role="alert">
      This page has changed since you opened it. Reload to continue.
    </p>
  );
}
