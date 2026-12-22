// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ReactNode } from "react";
import { useMemo } from "react";

import type { BundlePage } from "../../api/contracts";
import { useBundle } from "../../api/queries";
import { RequestError } from "../../components/RequestError";

/** One page together with all others, for what cannot be told from the page alone. */
export function WithSnapshot({
  id,
  digest,
  children,
}: {
  readonly id: string;
  /** The revision that is on the screen. Another one must not take its place unnoticed. */
  readonly digest: string;
  readonly children: (
    page: BundlePage,
    pages: ReadonlyMap<string, BundlePage>,
  ) => ReactNode;
}) {
  const bundle = useBundle();
  const pages = useMemo(
    () => new Map((bundle.data?.pages ?? []).map((p) => [p.id, p])),
    [bundle.data],
  );
  const page = pages.get(id);
  if (page?.digest === digest) return children(page, pages);
  if (bundle.error) return <RequestError error={bundle.error} />;
  if (bundle.isFetching)
    return (
      <p className="loading-state" role="status">
        Reading the wiki…
      </p>
    );
  return (
    <p className="notice notice--warning" role="alert">
      This page has changed since you opened it. Reload to continue.
    </p>
  );
}
