// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

interface DiffLine {
  readonly kind: "added" | "removed" | "context";
  /** The line as the file has it, with its line end if it has one. */
  readonly text: string;
}

interface Hunk {
  /** How many lines of the old file stand before the hunk. */
  readonly skip: number;
  readonly lines: readonly DiffLine[];
}

/** What a proposal does to one file of the wiki. */
export interface FileDiff {
  /** The path in `wiki/`. */
  readonly path: string;
  readonly state: "new" | "changed" | "deleted";
  /** The part of the diff that belongs to this file, as it is. */
  readonly diff: string;
  readonly hunks: readonly Hunk[];
}

/** Where a line starts and ends in its file. */
export type Span = readonly [start: number, end: number];

export interface PageVersions {
  readonly before: string | null;
  readonly after: string;
  /** The lines of `after` that the proposal adds. */
  readonly added: readonly Span[];
  /** The lines of `before` that the proposal removes. */
  readonly removed: readonly Span[];
}

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? @@$/u;
const NO_LINE_END = "\\ No newline at end of file";
const KINDS: Readonly<Record<string, DiffLine["kind"]>> = {
  "+": "added",
  "-": "removed",
  " ": "context",
};

/**
 * Split the diff of a proposal into its files, or answer `null` if any part of it is not
 * understood. The counts of each hunk decide where it ends, so no line of a page can pass
 * for a file header.
 */
export function splitProposalDiff(diff: string): readonly FileDiff[] | null {
  if (!diff.endsWith("\n")) return null;
  const lines = diff.slice(0, -1).split("\n");
  const files: FileDiff[] = [];
  let at = 0;
  while (at < lines.length) {
    const start = at;
    const from = /^--- (.+)$/u.exec(lines[at] ?? "")?.[1];
    const to = /^\+\+\+ (.+)$/u.exec(lines[at + 1] ?? "")?.[1];
    const names = fileNames(from, to);
    if (names === null) return null;
    at += 2;

    const hunks: Hunk[] = [];
    while (at < lines.length) {
      const header = HUNK.exec(lines[at] ?? "");
      if (header === null) break;
      const hunk = readHunk(lines, at + 1, header);
      if (hunk === null) return null;
      hunks.push(hunk);
      at = hunk.end;
    }
    if (hunks.length === 0) return null;
    files.push({
      ...names,
      diff: `${lines.slice(start, at).join("\n")}\n`,
      hunks,
    });
  }
  return files;
}

function fileNames(
  from: string | undefined,
  to: string | undefined,
): Pick<FileDiff, "path" | "state"> | null {
  const before = wikiPath(from);
  const after = wikiPath(to);
  if (before !== null && before === after)
    return { path: before, state: "changed" };
  if (from === "/dev/null" && after !== null)
    return { path: after, state: "new" };
  if (to === "/dev/null" && before !== null)
    return { path: before, state: "deleted" };
  return null;
}

function wikiPath(name: string | undefined): string | null {
  return name?.startsWith("wiki/") ? name.slice("wiki/".length) : null;
}

function readHunk(
  lines: readonly string[],
  start: number,
  header: RegExpExecArray,
): (Hunk & { readonly end: number }) | null {
  const [, from = "0", oldCount = "1", newCount = "1"] = header;
  let oldLeft = Number(oldCount);
  let newLeft = Number(newCount);
  // A hunk without old lines names the line that it follows, not the one it starts at.
  const skip = oldLeft === 0 ? Number(from) : Number(from) - 1;
  const read: DiffLine[] = [];
  let at = start;
  while (oldLeft > 0 || newLeft > 0) {
    const line = lines[at] ?? "";
    const kind = KINDS[line.charAt(0)];
    if (kind === undefined) return null;
    if (kind !== "added") oldLeft -= 1;
    if (kind !== "removed") newLeft -= 1;
    if (oldLeft < 0 || newLeft < 0) return null;
    const ended = lines[at + 1] !== NO_LINE_END;
    read.push({ kind, text: `${line.slice(1)}${ended ? "\n" : ""}` });
    at += ended ? 1 : 2;
  }
  return { skip, lines: read, end: at };
}

/**
 * Apply the diff of one file to its current text, or answer `null` if it does not fit: each
 * line that the diff keeps or removes has to be the line that stands there.
 */
export function applyFileDiff(
  file: FileDiff,
  current: string | null,
): PageVersions | null {
  if ((file.state === "new") !== (current === null)) return null;
  const old = current === null ? [] : splitLines(current);
  const added: Span[] = [];
  const removed: Span[] = [];
  let after = "";
  let oldOffset = 0;
  let at = 0;

  function keep(line: string) {
    after += line;
    oldOffset += line.length;
    at += 1;
  }

  for (const hunk of file.hunks) {
    if (hunk.skip < at || hunk.skip > old.length) return null;
    while (at < hunk.skip) keep(old[at] ?? "");
    for (const { kind, text } of hunk.lines) {
      if (kind === "added") {
        added.push([after.length, after.length + text.length]);
        after += text;
        continue;
      }
      if (old[at] !== text) return null;
      if (kind === "context") {
        keep(text);
      } else {
        removed.push([oldOffset, oldOffset + text.length]);
        oldOffset += text.length;
        at += 1;
      }
    }
  }
  while (at < old.length) keep(old[at] ?? "");
  return { before: current, after, added, removed };
}

/** Split a text into lines where Python's `str.splitlines` does, which made the diff. */
function splitLines(text: string): readonly string[] {
  return (
    text.match(
      /[^\n\r\v\f\u001c-\u001e\u0085\u2028\u2029]*(?:\r\n|[\n\r\v\f\u001c-\u001e\u0085\u2028\u2029])|[^\n\r\v\f\u001c-\u001e\u0085\u2028\u2029]+$/gu,
    ) ?? []
  );
}
