// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";
import { Link } from "react-router";

import { useChecks, useModelCheck } from "../../api/queries";
import type { Severity } from "../../api/contracts";
import { OperationProgress } from "../../components/OperationProgress";
import { RequestError } from "../../components/RequestError";
import { RequestOptions } from "../../components/RequestOptions";
import { encodeConceptRoute } from "../../routing/conceptRoute";
import { upkeepLabels } from "../explorer/metrics";
import { Problems } from "./Problems";
import { Upkeep } from "./Upkeep";

/** What is wrong in the wiki, what needs care, and what a model would suggest. */
export function HealthPage() {
  const checks = useChecks();
  const [model, setModel] = useState("");
  const advice = useModelCheck();

  const report = checks.expired ? undefined : checks.data?.pages[0];
  const problems = checks.data?.pages.flatMap((page) => page.findings);
  const titles = new Map(
    checks.data?.pages.flatMap((page) => Object.entries(page.titles)),
  );
  const suggestions = advice.data?.findings.filter(
    ({ origin }) => origin === "semantic",
  );
  const checking = checks.isFetching;

  function renderPath(path: string) {
    const page = titles.get(path);
    return page === undefined ? (
      <code>{path}</code>
    ) : (
      <Link to={`/browse/${encodeConceptRoute(path.replace(/\.md$/u, ""))}`}>
        {page}
      </Link>
    );
  }

  return (
    <section className="page health">
      <div className="page-header page-header--actions">
        <div>
          <h1>Health</h1>
          <p className="page-lead">
            {report
              ? `${report.total} ${report.total === 1 ? "page" : "pages"} in the wiki`
              : "What is wrong in the wiki, and what needs care"}
          </p>
        </div>
        <button
          type="button"
          disabled={checking}
          onClick={() => {
            void checks.restart();
          }}
        >
          {checking ? "Checking…" : "Check again"}
        </button>
      </div>

      <section aria-labelledby="health-problems">
        <h2 id="health-problems">Problems</h2>
        {checks.expired ? (
          <p role="alert">
            This report has expired. Choose Check again to refresh it.
          </p>
        ) : checks.error ? (
          <RequestError error={checks.error} />
        ) : null}
        {checks.isPending ? (
          <p className="loading-state" role="status">
            Checking the wiki…
          </p>
        ) : null}
        {problems === undefined || !report ? null : (
          <>
            <p className="health-result" data-clean={problems.length === 0}>
              {problems.length === 0
                ? "No problems found."
                : countBySeverity(report.severities)}
            </p>
            <Problems findings={problems} renderPath={renderPath} />
            {checks.hasNextPage ? (
              <button
                type="button"
                disabled={checking}
                onClick={() => void checks.fetchNextPage()}
              >
                Load more findings
              </button>
            ) : null}
          </>
        )}
      </section>

      <section aria-labelledby="health-upkeep">
        <h2 id="health-upkeep">Upkeep</h2>
        {report ? (
          <Upkeep
            total={report.total}
            checked={report.checked}
            counts={report.counts}
            rows={upkeepLabels}
            renderCount={({ key }, sentence) => (
              <Link to={`/browse?show=${key}`}>{sentence}</Link>
            )}
          />
        ) : null}
      </section>

      <section aria-labelledby="health-model">
        <h2 id="health-model">Ask a model for suggestions</h2>
        <form
          className="form card"
          onSubmit={(event) => {
            event.preventDefault();
            if (!advice.isPending) advice.mutate(model.trim() || null);
          }}
        >
          <p>
            A model looks for contradictions, gaps and outdated claims. It reads
            the wiki and changes nothing. Your provider may charge for it.
          </p>
          <RequestOptions
            model={model}
            onModel={setModel}
            error={advice.error}
          />
          <div className="form-actions">
            <button type="submit" disabled={advice.isPending}>
              Check with a model
            </button>
          </div>
        </form>
        {advice.isPending ? (
          <OperationProgress message="The model is reading the wiki…" />
        ) : null}
        {advice.error ? <RequestError error={advice.error} /> : null}
        {suggestions === undefined ? null : (
          <section aria-labelledby="health-advice">
            <h3 id="health-advice">Suggestions of the model</h3>
            {suggestions.length === 0 ? (
              <p role="status">The model has no suggestions.</p>
            ) : (
              <Problems findings={suggestions} renderPath={renderPath} />
            )}
          </section>
        )}
      </section>
    </section>
  );
}

const SEVERITY_NAMES: readonly (readonly [Severity, string, string])[] = [
  ["error", "error", "errors"],
  ["warning", "warning", "warnings"],
  ["info", "note", "notes"],
];

function countBySeverity(counts: Readonly<Record<string, number>>): string {
  return SEVERITY_NAMES.flatMap(([severity, one, many]) => {
    const count = counts[severity] ?? 0;
    return count === 0 ? [] : [`${count} ${count === 1 ? one : many}`];
  }).join(", ");
}
