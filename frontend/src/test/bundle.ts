// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type {
  BundleLink,
  BundlePage,
  EvidenceItem,
  WebBundleResponse,
} from "../api/contracts";

export const DIGEST = "0".repeat(64);

/** One page of a bundle snapshot: checked, not overdue and stable, unless said otherwise. */
export function bundlePage(
  id: string,
  values: Partial<BundlePage> = {},
): BundlePage {
  return {
    id,
    current_id: values.status && values.status !== "stable" ? null : id,
    type: "Topic",
    title: id.toUpperCase(),
    body: `Text of ${id}.`,
    metadata: "type: Topic",
    digest: DIGEST,
    links: [],
    status: "stable",
    trust: "human-reviewed",
    bound: false,
    freshness: "fresh",
    deadline: "",
    verifications: [],
    current: 1,
    historical: 0,
    sources: ["one"],
    ...values,
  };
}

export function bundleLink(
  field: string,
  target: string,
  label: string | null = null,
): BundleLink {
  const href = `/${target}.md`;
  return { field, target, href, label, start: null, end: null };
}

export function bundleOf(
  pages: readonly BundlePage[],
  issues: WebBundleResponse["issues"] = [],
): WebBundleResponse {
  return {
    title: "Field notes",
    version: "0.3",
    description: null,
    license: null,
    pages,
    issues,
  };
}

/** What the server says about the state of one page. */
export function evidenceItem(
  id: string,
  values: Partial<EvidenceItem> = {},
): EvidenceItem {
  return {
    concept_id: id,
    support: "leaf",
    current_reason: null,
    trusted_reason: null,
    failure_path: [],
    warnings: [],
    expires: null,
    digest: DIGEST,
    trust: "unverified",
    current: 0,
    historical: 0,
    status: "stable",
    raw_status: null,
    freshness: "unknown",
    computation: "not-applicable",
    successor: null,
    as_of: "2026-12-22T12:00:00Z",
    ...values,
  };
}
