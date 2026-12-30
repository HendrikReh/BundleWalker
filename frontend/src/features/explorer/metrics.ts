// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { BundlePage, Metric as MetricKey } from "../../api/contracts";

/** The pages that have something in common that a person may want to act on. */
export interface Metric {
  /** Stands in the address of the filtered Library. */
  readonly key: Exclude<MetricKey, "">;
  readonly label: string;
  /** The same as a statement about so many pages. */
  readonly sentence: (count: number) => string;
  readonly hint: string;
  readonly ids: ReadonlySet<string>;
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

function counted(one: string, many: string) {
  return (count: number) =>
    count === 1 ? `1 page ${one}` : `${count} pages ${many}`;
}

/** What to look after in a bundle, the most pressing first. */
export function metrics({
  pages,
}: {
  readonly pages: readonly BundlePage[];
}): readonly Metric[] {
  const outdated = outdatedPages(pages);
  return definitions(outdated).map(({ match, ...row }) => ({
    ...row,
    ids: new Set(pages.filter(match).map((p) => p.id)),
  }));
}
function definitions(outdated: ReadonlySet<string>): readonly (Omit<
  Metric,
  "ids"
> & {
  readonly match: (page: BundlePage) => boolean;
})[] {
  return [
    {
      key: "outdated-evidence",
      label: "Cites an overdue or retired page",
      sentence: counted(
        "cites an overdue or retired page",
        "cite an overdue or retired page",
      ),
      hint: "Read the claim again. Edit the page, or refresh a Synthesis.",
      match: (p) => p.status !== "deprecated" && citesOneOf(p, outdated),
    },
    {
      key: "overdue",
      label: "Review overdue",
      sentence: counted(
        "is past its review date",
        "are past their review date",
      ),
      hint: "Check the page and set a new date.",
      match: (p) => p.freshness === "stale",
    },
    {
      key: "past-checks",
      label: "Changed since the last check",
      sentence: counted(
        "changed after its last check",
        "changed after their last check",
      ),
      hint: "The check covers an earlier revision. Verify the page again.",
      match: (p) => p.historical > 0 && p.current === 0,
    },
    {
      key: "draft",
      label: "Draft",
      sentence: counted("is a draft", "are drafts"),
      hint: "Finish the page, then set its status to In use.",
      match: (p) => p.status === "draft",
    },
    {
      key: "unchecked",
      label: "Not checked yet",
      sentence: counted("was never checked", "were never checked"),
      hint: "Compare the page with its sources, then choose Verify.",
      match: (p) => p.trust === "unverified" && p.historical === 0,
    },
    {
      key: "no-sources",
      label: "Names no source",
      sentence: counted("names no source", "name no source"),
      hint: "Nothing shows what the claims of the page rest on.",
      match: (p) =>
        p.type !== "Source" &&
        p.sources.length === 0 &&
        !p.links.some((l) => l.field === "citation"),
    },
    {
      key: "retired",
      label: "Retired",
      sentence: counted("is retired", "are retired"),
      hint: "Kept for the record. Nothing to do.",
      match: (p) => p.status === "deprecated",
    },
  ];
}

export const upkeepLabels: readonly Omit<Metric, "ids">[] = definitions(
  new Set(),
);
