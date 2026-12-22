// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ReactNode } from "react";

import type { Severity } from "../../api/contracts";
import { problemTitle, saysItAll } from "./lintCodes";

interface Finding {
  readonly severity: string;
  readonly code: string;
  readonly message: string;
  readonly path: string | null;
  readonly remediation?: string | null;
}

const SEVERITIES: readonly (readonly [Severity, string])[] = [
  ["error", "Error"],
  ["warning", "Warning"],
  ["info", "Note"],
];

/** Findings by severity and then by problem, so that one problem is told once. */
export function Problems({
  findings,
  renderPath,
}: {
  readonly findings: readonly Finding[];
  /** The page of a finding, as a link where there is a page to read. */
  readonly renderPath: (path: string) => ReactNode;
}) {
  return (
    <div className="problems">
      {SEVERITIES.flatMap(([severity, name]) =>
        groupByCode(findings.filter((f) => severityOf(f) === severity)).map(
          ([code, group]) => {
            const title = problemTitle(code);
            return (
              <section
                key={severity + code}
                className="problem"
                data-severity={severity}
              >
                <header>
                  <h3>{title ?? code}</h3>
                  <span className="badge" data-severity={severity}>
                    {name}
                  </span>
                  {title === undefined ? null : <code>{code}</code>}
                </header>
                <ul>
                  {group.map((finding, index) => (
                    <li key={index}>
                      {finding.path === null
                        ? "Whole workspace"
                        : renderPath(finding.path)}
                      {saysItAll(code) ? null : <p>{finding.message}</p>}
                      {finding.remediation ? (
                        <p className="finding-remediation">
                          Suggested action: {finding.remediation}
                        </p>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </section>
            );
          },
        ),
      )}
    </div>
  );
}

/** A severity that is not known is a note, so that no finding is left out. */
function severityOf({ severity }: Finding): Severity {
  return severity === "error" || severity === "warning" ? severity : "info";
}

/** Codes and paths in the order of the alphabet, the workspace itself before its files. */
function groupByCode(findings: readonly Finding[]) {
  const groups = new Map<string, Finding[]>();
  const ordered = [...findings].sort(
    (left, right) =>
      compare(left.code, right.code) ||
      compare(left.path ?? "", right.path ?? "") ||
      compare(left.message, right.message),
  );
  for (const finding of ordered) {
    const group = groups.get(finding.code);
    if (group === undefined) groups.set(finding.code, [finding]);
    else group.push(finding);
  }
  return [...groups];
}

function compare(left: string, right: string): number {
  if (left === right) return 0;
  return left < right ? -1 : 1;
}
