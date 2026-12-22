// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { BundlePage, WebBundleResponse } from "../../api/contracts";

export type Metric = { label: string; ids: Set<string> };

/** The concept that a finding is about, if its file is a concept. */
export function conceptOf(issue: { path: string }): string {
  return issue.path.replace(/\.md$/u, "");
}

/** The pages that others should no longer rely on. */
export function outdatedPages(pages: readonly BundlePage[]): Set<string> {
  return new Set(
    pages
      .filter((p) => p.freshness === "stale" || p.status === "deprecated")
      .map((p) => p.id),
  );
}

export function citesOneOf(page: BundlePage, ids: ReadonlySet<string>) {
  return page.links.some(
    (l) =>
      (l.field === "citation" || l.field === "sources.resource") &&
      l.target !== page.id &&
      ids.has(l.target),
  );
}

export function metrics({ pages, issues }: WebBundleResponse): Metric[] {
  const rows: Metric[] = [];
  function count(label: string, match: (page: BundlePage) => boolean) {
    rows.push({ label, ids: new Set(pages.filter(match).map((p) => p.id)) });
  }
  count("All concepts", () => true);
  count("Sources", (p) => p.type === "Source");
  count("Human-reviewed", (p) => p.trust === "human-reviewed");
  count("Stale", (p) => p.freshness === "stale");
  count("Unverified", (p) => p.trust === "unverified");
  count("Deprecated", (p) => p.status === "deprecated");
  count("Drafts", (p) => p.status === "draft");
  count(
    "No sources",
    (p) =>
      !p.sources.length &&
      !p.links.some((l) => l.field === "citation") &&
      p.type !== "Source",
  );
  count("Past verification only", (p) => p.historical > 0 && !p.current);
  const outdated = outdatedPages(pages);
  count("Cites stale or deprecated", (p) => citesOneOf(p, outdated));
  for (const [label, code] of [
    ["Broken links", "LINK001"],
    ["Orphans", "ORPHAN001"],
  ] as const) {
    rows.push({
      label,
      ids: new Set(issues.filter((i) => i.code === code).map(conceptOf)),
    });
  }
  return rows;
}
