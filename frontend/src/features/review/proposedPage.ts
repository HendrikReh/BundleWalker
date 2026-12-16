// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { Citation } from "../../components/citations";
import { readCitations } from "../../components/citations";
import { metadataText, splitFrontmatter } from "../browse/frontmatter";
import type { PageChange } from "./pageChanges";
import { comparePageText } from "./pageChanges";
import type { FileDiff, Span } from "./proposalDiff";
import { applyFileDiff } from "./proposalDiff";

/** A text of the metadata in both versions. For a new page, both are the new one. */
export interface TextVersions {
  readonly before: string | null;
  readonly after: string | null;
}

export interface CitationChange {
  readonly change: "none" | "added" | "removed";
  readonly citation: Citation;
}

/** A page as it would be after the proposal, with what that changes. */
export interface ProposedPage {
  readonly title: TextVersions;
  readonly description: TextVersions;
  readonly type: string | null;
  readonly changes: readonly PageChange[];
  readonly citations: readonly CitationChange[];
  /** How many of the changed lines are metadata and so are not part of the text. */
  readonly metadataLines: number;
}

/** Read what a page is called after the proposal, as far as that is known. */
export function readProposedTitle(
  file: FileDiff,
  current: string | null,
): Pick<PageVersion, "title" | "type"> {
  const { metadata } = splitFrontmatter(
    applyFileDiff(file, current)?.after ?? "",
  );
  return {
    title: metadataText(metadata, "title"),
    type: metadataText(metadata, "type"),
  };
}

/** Read what a proposal makes of a page, or answer `null` if its diff does not fit. */
export function readProposedPage(
  file: FileDiff,
  current: string | null,
): ProposedPage | null {
  const versions = applyFileDiff(file, current);
  if (versions === null || file.state === "deleted") return null;
  const after = readVersion(versions.after);
  const before = versions.before === null ? null : readVersion(versions.before);

  // A heading that only repeats the title is the title, unless it is what changes.
  const repeats = [after, ...(before === null ? [] : [before])].every(
    ({ text, textWithoutTitle }) => text !== textWithoutTitle,
  );
  const textOf = (page: PageVersion) =>
    repeats ? page.textWithoutTitle : page.text;
  return {
    title: { before: (before ?? after).title, after: after.title },
    description: {
      before: (before ?? after).description,
      after: after.description,
    },
    type: after.type,
    changes: comparePageText(
      before === null ? null : textOf(before),
      textOf(after),
    ),
    citations: compareCitations(before?.citations ?? null, after.citations),
    metadataLines:
      linesBefore(versions.added, after.textStart) +
      linesBefore(versions.removed, before?.textStart ?? 0),
  };
}

interface PageVersion {
  readonly title: string | null;
  readonly description: string | null;
  readonly type: string | null;
  readonly text: string;
  readonly textWithoutTitle: string;
  readonly textStart: number;
  readonly citations: readonly Citation[];
}

function readVersion(page: string): PageVersion {
  const { metadata, text: body } = splitFrontmatter(page);
  const { text, citations } = readCitations(body);
  const title = metadataText(metadata, "title");
  const heading = `# ${title}\n`;
  return {
    title,
    description: metadataText(metadata, "description"),
    type: metadataText(metadata, "type"),
    text,
    textWithoutTitle: text.startsWith(heading)
      ? text.slice(heading.length)
      : text,
    textStart: page.length - body.length,
    citations,
  };
}

function linesBefore(lines: readonly Span[], end: number): number {
  return lines.filter(([start]) => start < end).length;
}

function compareCitations(
  before: readonly Citation[] | null,
  after: readonly Citation[],
): readonly CitationChange[] {
  const known = new Set((before ?? after).map(({ source }) => source));
  const kept = new Set(after.map(({ source }) => source));
  const removed = (before ?? [])
    .filter(({ source }) => !kept.has(source))
    .map((citation): CitationChange => ({ change: "removed", citation }));
  const current = after.map((citation): CitationChange => ({
    change: known.has(citation.source) ? "none" : "added",
    citation,
  }));
  return [...removed, ...current].sort(
    (left, right) => left.citation.number - right.citation.number,
  );
}
