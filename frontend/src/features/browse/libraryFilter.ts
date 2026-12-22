// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { BundlePage } from "../../api/contracts";
import type { StateField } from "../../components/stateWords";
import type { Metric } from "../explorer/metrics";

/** What the list is narrowed to besides words and type. An empty value narrows nothing. */
export type StateFilter = Readonly<Record<StateField | "show", string>>;

export const NO_FILTER: StateFilter = {
  trust: "",
  freshness: "",
  status: "",
  show: "",
};

export function isNarrowed(filter: StateFilter): boolean {
  return Object.values(filter).some((value) => value !== "");
}

export function filterPages(
  pages: readonly BundlePage[],
  type: string,
  filter: StateFilter,
  metric: Metric | undefined,
): readonly BundlePage[] {
  return pages.filter(
    (page) =>
      (!type || page.type === type) &&
      (!filter.trust || page.trust === filter.trust) &&
      (!filter.freshness || page.freshness === filter.freshness) &&
      (!filter.status || page.status === filter.status) &&
      (!metric || metric.ids.has(page.id)),
  );
}

/**
 * The pages with a phrase or at least one of its words, as the search of the server counts
 * them. Pages with the phrase in their title come first, then those with the most words.
 */
export function searchPages(
  pages: readonly BundlePage[],
  query: string,
): readonly BundlePage[] {
  const phrase = normalize(query);
  if (phrase === "") return pages;
  const words = phrase.split(" ");
  return pages
    .flatMap((page) => {
      const title = normalize(page.title);
      const text = normalize(
        [page.title, page.id, page.metadata, page.body].join(" "),
      );
      const known = new Set(text.split(" "));
      const found = words.filter((word) => known.has(word)).length;
      const whole = text.includes(phrase);
      if (!whole && found === 0) return [];
      const rank =
        (title.includes(phrase) ? 2_000 : 0) + (whole ? 1_000 : 0) + found;
      return [{ page, rank }];
    })
    .sort((left, right) => right.rank - left.rank)
    .map(({ page }) => page);
}

function normalize(text: string): string {
  return text.toLocaleLowerCase().split(/\s+/u).filter(Boolean).join(" ");
}
