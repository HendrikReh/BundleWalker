// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ReactNode } from "react";

import type { Metric } from "../explorer/metrics";

/** What a person has to look after, with the way to the pages it concerns. */
export function Upkeep({
  checked,
  total,
  counts,
  rows,
  renderCount,
}: {
  readonly checked: number;
  readonly total: number;
  readonly counts: Readonly<Record<string, number>>;
  readonly rows: readonly Omit<Metric, "ids">[];
  readonly renderCount: (
    metric: Omit<Metric, "ids">,
    sentence: string,
  ) => ReactNode;
}) {
  const open = rows.filter(({ key }) => (counts[key] ?? 0) > 0);
  return (
    <>
      <div className="checked-share">
        <p>
          <strong>
            {checked} of {total}
          </strong>{" "}
          {total === 1 ? "page is" : "pages are"} checked by a person
        </p>
        <progress
          value={checked}
          max={Math.max(total, 1)}
          aria-label="Pages checked by a person"
        />
      </div>
      {open.length === 0 ? (
        <p>Nothing to look after.</p>
      ) : (
        <ul className="upkeep">
          {open.map((metric) => (
            <li key={metric.key}>
              {renderCount(metric, metric.sentence(counts[metric.key] ?? 0))}
              <p>{metric.hint}</p>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
