// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { BundlePage, WebBundleResponse } from "../../api/contracts";
import { Problems } from "../health/Problems";
import { Upkeep } from "../health/Upkeep";
import type { Metric } from "./metrics";

/** The health of a folder that is no workspace, as far as its files can tell. */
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
  /** Show the pages that a count stands for. */
  choose: (key: string) => void;
  follow: (id: string) => void;
}) {
  return (
    <div className="health">
      <section aria-labelledby="folder-problems">
        <h2 id="folder-problems">Problems</h2>
        {data.issues.length === 0 ? <p>No problems found.</p> : null}
        <Problems
          findings={data.issues}
          renderPath={(path) => {
            const page = pages.get(path.replace(/\.md$/u, ""));
            return page === undefined ? (
              <code>{path}</code>
            ) : (
              <button className="link-button" onClick={() => follow(page.id)}>
                {page.title}
              </button>
            );
          }}
        />
      </section>
      <section aria-labelledby="folder-upkeep">
        <h2 id="folder-upkeep">Upkeep</h2>
        <Upkeep
          total={data.pages.length}
          checked={
            data.pages.filter((p) => p.trust === "human-reviewed").length
          }
          counts={Object.fromEntries(
            rows.map((row) => [row.key, row.ids.size]),
          )}
          rows={rows}
          renderCount={({ key }, sentence) => (
            <button className="link-button" onClick={() => choose(key)}>
              {sentence}
            </button>
          )}
        />
      </section>
    </div>
  );
}
