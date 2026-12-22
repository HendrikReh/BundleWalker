// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { BundlePage } from "../../api/contracts";

export type Pages = ReadonlyMap<string, BundlePage>;

/** The pages that lead to a page, and those that it leads to. */
export function neighborsOf(page: BundlePage, pages: Pages) {
  const incoming = [...pages.values()].filter(
    (p) => p !== page && p.links.some((l) => l.target === page.id),
  );
  const outgoing = [...new Set(page.links.map((e) => e.target))].flatMap(
    (id) => {
      const p = pages.get(id);
      return p && p !== page ? [p] : [];
    },
  );
  return { incoming, outgoing };
}
