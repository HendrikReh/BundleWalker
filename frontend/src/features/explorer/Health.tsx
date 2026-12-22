// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";
import type { BundlePage, WebBundleResponse } from "../../api/contracts";
import { citesOneOf, conceptOf, outdatedPages, type Metric } from "./metrics";

function Priorities({
  data,
  follow,
}: {
  data: WebBundleResponse;
  follow: (id: string) => void;
}) {
  const [limit, setLimit] = useState(10);
  const broken = new Set(
    data.issues
      .filter(
        (i) =>
          i.severity === "error" || ["LINK001", "ATTR001"].includes(i.code),
      )
      .map(conceptOf),
  );
  const outdated = outdatedPages(data.pages);
  const groups = [
    "Inspect validation findings",
    "Check outdated evidence",
    "Review freshness",
    "Check draft",
    "Verify claims",
  ];
  function priority(p: BundlePage) {
    if (broken.has(p.id)) return 0;
    if (p.status === "deprecated") return -1;
    if (citesOneOf(p, outdated)) return 1;
    if (p.freshness === "stale") return 2;
    if (p.status === "draft") return 3;
    return p.trust === "unverified" ? 4 : -1;
  }
  const list = data.pages
    .map((page) => ({ page, rank: priority(page) }))
    .filter((item) => item.rank >= 0)
    .sort((a, b) => a.rank - b.rank);
  return (
    <>
      <h2>Maintenance priorities</h2>
      {!list.length && <p>No open priorities for readable concepts.</p>}
      <ol>
        {list.slice(0, limit).map(({ page, rank }) => (
          <li key={page.id}>
            {groups[rank]} ·{" "}
            <button className="link-button" onClick={() => follow(page.id)}>
              {page.title}
            </button>
            {page.type === "Synthesis" &&
              rank === 1 &&
              " · consider refreshing this Synthesis"}
          </li>
        ))}
      </ol>
      {list.length > limit && (
        <button onClick={() => setLimit(limit + 25)}>
          Show more priorities
        </button>
      )}
    </>
  );
}

export function Health({
  data,
  pages,
  rows,
  choose,
  follow,
}: {
  data: WebBundleResponse;
  pages: ReadonlyMap<string, BundlePage>;
  rows: readonly Metric[];
  /** Show the concepts that a count stands for. */
  choose: (label: string) => void;
  follow: (id: string) => void;
}) {
  return (
    <>
      <h2>Knowledge health</h2>
      <p>Choose a count to see the affected concepts.</p>
      <div className="x-metrics">
        {rows.map((row) => (
          <button key={row.label} onClick={() => choose(row.label)}>
            {row.label}
            <strong>
              {row.ids.size}
              {row.label === "Human-reviewed" &&
                data.pages.length > 0 &&
                " · " +
                  Math.round((row.ids.size * 100) / data.pages.length) +
                  "%"}
            </strong>
          </button>
        ))}
      </div>
      <Priorities data={data} follow={follow} />
      <h2>OKF validation</h2>
      {data.issues.length === 0 && <p>No findings.</p>}
      <ol className="x-issues">
        {[...data.issues]
          .sort((a, b) => a.severity.localeCompare(b.severity))
          .map((issue, i) => {
            const id = conceptOf(issue);
            return (
              <li key={i}>
                <strong data-tone={issue.severity}>
                  {issue.severity} · {issue.code}
                </strong>{" "}
                {pages.has(id) ? (
                  <button className="link-button" onClick={() => follow(id)}>
                    {issue.path}
                  </button>
                ) : (
                  issue.path
                )}
                <p>{issue.message}</p>
              </li>
            );
          })}
      </ol>
    </>
  );
}
