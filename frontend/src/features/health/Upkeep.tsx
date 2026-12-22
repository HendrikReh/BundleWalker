// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ReactNode } from "react";

import type { BundlePage } from "../../api/contracts";
import type { Metric } from "../explorer/metrics";

/** What a person has to look after, with the way to the pages it concerns. */
export function Upkeep({
  pages,
  rows,
  renderCount,
}: {
  readonly pages: readonly BundlePage[];
  readonly rows: readonly Metric[];
  readonly renderCount: (metric: Metric, sentence: string) => ReactNode;
}) {
  const checked = pages.filter((p) => p.trust === "human-reviewed").length;
  const open = rows.filter(({ ids }) => ids.size > 0);
  return (
    <>
      <div className="checked-share">
        <p>
          <strong>
            {checked} of {pages.length}
          </strong>{" "}
          {pages.length === 1 ? "page is" : "pages are"} checked by a person
        </p>
        <progress
          value={checked}
          max={Math.max(pages.length, 1)}
          aria-label="Pages checked by a person"
        />
      </div>
      {open.length === 0 ? (
        <p>Nothing to look after.</p>
      ) : (
        <ul className="upkeep">
          {open.map((metric) => (
            <li key={metric.key}>
              {renderCount(metric, metric.sentence(metric.ids.size))}
              <p>{metric.hint}</p>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
