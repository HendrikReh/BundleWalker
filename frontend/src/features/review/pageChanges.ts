// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { MarkdownNode } from "../../components/markdownTree";
import { nodeText, parseMarkdown } from "../../components/markdownTree";

/** A run of neighbouring blocks of a page that have the same kind of change. */
export interface PageChange {
  /** `markup` is a change of the source that leaves every visible word as it was. */
  readonly change:
    "none" | "reworded" | "changed" | "added" | "removed" | "markup";
  readonly nodes: readonly MarkdownNode[];
}

const CODE_WITH_INFO = "codeWithInfo";

type Mark = "insertedText" | "removedText";

/** A block beside the source that it was read from. */
interface Block {
  readonly node: MarkdownNode;
  /** Two blocks are the same only if this is: the source, and where its links lead. */
  readonly source: string;
}

/**
 * Compare two versions of the text of a page, or show the only one it has.
 *
 * What counts as a change is decided on the source. How a change looks is decided on the
 * parsed text, so that the marks follow words and not Markdown syntax.
 */
export function comparePageText(
  before: string | null,
  after: string,
): readonly PageChange[] {
  const proposed = readBlocks(after);
  if (before === null)
    return proposed.length === 0
      ? []
      : [{ change: "none", nodes: proposed.map(({ node }) => node) }];

  const changes: { change: PageChange["change"]; nodes: MarkdownNode[] }[] = [];
  function show(change: PageChange["change"], node: MarkdownNode) {
    const last = changes.at(-1);
    if (last?.change === change) last.nodes.push(node);
    else changes.push({ change, nodes: [node] });
  }

  for (const [old, current] of alignBlocks(readBlocks(before), proposed)) {
    if (old === undefined) {
      if (current !== undefined)
        show("added", marked(current.node, "insertedText"));
    } else if (current === undefined) {
      show("removed", marked(old.node, "removedText"));
    } else if (old.source === current.source) {
      show("none", current.node);
    } else {
      const merged = mergeNodes(old.node, current.node);
      const visible = CONTAINERS.has(merged.type) ? "changed" : "reworded";
      show(hasMarks(merged) ? visible : "markup", merged);
    }
  }
  return changes;
}

/* Reading ---------------------------------------------------------------- */

function readBlocks(markdown: string): readonly Block[] {
  const root = parseMarkdown(markdown);
  const definitions = new Map<string, MarkdownNode>();
  collectDefinitions(root, definitions);
  return blocksOf(root, markdown, definitions);
}

function blocksOf(
  parent: MarkdownNode,
  markdown: string,
  definitions: ReadonlyMap<string, MarkdownNode>,
): readonly Block[] {
  return (parent.children ?? []).map((child) => {
    const node = spelledOut(child, markdown, definitions);
    return { node, source: sourceOf(child, markdown) + addressesIn(node) };
  });
}

function sourceOf(node: MarkdownNode, markdown: string): string {
  return markdown.slice(node.position?.start.offset, node.position?.end.offset);
}

function addressesIn(node: MarkdownNode): string {
  const own = node.url === undefined ? "" : `\0${node.url}\0${node.title}`;
  return own + (node.children ?? []).map(addressesIn).join("");
}

function collectDefinitions(
  node: MarkdownNode,
  definitions: Map<string, MarkdownNode>,
) {
  const key = node.identifier?.toUpperCase();
  if (node.type === "definition" && key !== undefined && !definitions.has(key))
    definitions.set(key, node);
  for (const child of node.children ?? [])
    collectDefinitions(child, definitions);
}

/**
 * Give everything a look that a rendered page would not show or would show elsewhere:
 * references get their address, and definitions, footnotes and raw HTML become text.
 */
function spelledOut(
  node: MarkdownNode,
  markdown: string,
  definitions: ReadonlyMap<string, MarkdownNode>,
): MarkdownNode {
  if (node.type === "definition" || node.type === "footnoteDefinition")
    return {
      type: "paragraph",
      children: [{ type: "text", value: sourceOf(node, markdown).trimEnd() }],
    };
  if (node.type === "footnoteReference")
    return { type: "text", value: `[^${node.label ?? node.identifier}]` };
  if (node.type === "html") return { type: "text", value: node.value ?? "" };
  if (node.type === "code" && node.lang != null) return withFenceInfo(node);

  const target = definitions.get(node.identifier?.toUpperCase() ?? "");
  const resolved =
    target === undefined || !node.type.endsWith("Reference")
      ? node
      : {
          ...node,
          type: node.type === "imageReference" ? "image" : "link",
          url: target.url ?? "",
          title: target.title ?? null,
        };
  if (node.children === undefined) return resolved;
  const children = node.children.map((child) => {
    const inner = spelledOut(child, markdown, definitions);
    // Between blocks, HTML is a block of its own and needs a paragraph to stand in.
    return child.type === "html" && CONTAINERS.has(node.type)
      ? { type: "paragraph", children: [inner] }
      : inner;
  });
  return { ...resolved, children };
}

/** Put what stands behind the fence of a code block above the code. */
function withFenceInfo(code: MarkdownNode): MarkdownNode {
  const info = [code.lang, code.meta].filter(Boolean).join(" ");
  return {
    type: CODE_WITH_INFO,
    data: { hName: "div" },
    children: [
      {
        type: "fenceInfo",
        data: {
          hName: "span",
          hProperties: { className: ["proposed-address"] },
        },
        children: [{ type: "text", value: info }],
      },
      code,
    ],
  };
}

/* Aligning --------------------------------------------------------------- */

const CONTAINERS = new Set(["root", "blockquote", "list", "listItem"]);
const MERGEABLE = new Set([
  "paragraph",
  "heading",
  "blockquote",
  "list",
  "listItem",
]);
const ENOUGH_IN_COMMON = 0.4;

type Pair<T> = readonly [old: T | undefined, current: T | undefined];

/** Put each block beside its other version: first the equal ones, then the similar ones. */
function alignBlocks(
  old: readonly Block[],
  current: readonly Block[],
): readonly Pair<Block>[] {
  const pairs: Pair<Block>[] = [];
  const gaps = gapsBetween(
    old.map(({ source }) => source),
    current.map(({ source }) => source),
  );
  for (const gap of gaps) {
    let waiting = old.slice(...gap.old);
    for (const block of current.slice(...gap.current)) {
      const match = waiting.findIndex((candidate) =>
        areVersions(candidate.node, block.node),
      );
      for (const gone of waiting.slice(0, Math.max(match, 0)))
        pairs.push([gone, undefined]);
      pairs.push([match === -1 ? undefined : waiting[match], block]);
      waiting = waiting.slice(match + 1);
    }
    // Without a match, what goes stands before what comes in its place.
    const firstNew = pairs.length - countTrailingNew(pairs);
    pairs.splice(
      firstNew,
      0,
      ...waiting.map((gone): Pair<Block> => [gone, undefined]),
    );
    if (gap.next !== null)
      pairs.push([old[gap.next.old], current[gap.next.current]]);
  }
  return pairs;
}

function countTrailingNew(pairs: readonly Pair<Block>[]): number {
  let count = 0;
  while (pairs.at(-1 - count)?.[0] === undefined && count < pairs.length)
    count += 1;
  return count;
}

function areVersions(old: MarkdownNode, current: MarkdownNode): boolean {
  if (old.type !== current.type) return false;
  if (!MERGEABLE.has(old.type)) return nodeText(old) === nodeText(current);
  const words = piecesOf(old).filter(isWord);
  const others = piecesOf(current).filter(isWord);
  const left = new Map<string, number>();
  for (const { key } of words) left.set(key, (left.get(key) ?? 0) + 1);
  let common = 0;
  for (const { key } of others) {
    const count = left.get(key) ?? 0;
    if (count === 0) continue;
    common += 1;
    left.set(key, count - 1);
  }
  const total = words.length + others.length;
  return total === 0 || (2 * common) / total >= ENOUGH_IN_COMMON;
}

/* Merging ---------------------------------------------------------------- */

function mergeNodes(old: MarkdownNode, current: MarkdownNode): MarkdownNode {
  if (!MERGEABLE.has(current.type)) return current;
  if (!CONTAINERS.has(current.type)) return markWords(old, current);
  const asBlocks = (node: MarkdownNode) =>
    (node.children ?? []).map((child) => ({
      node: child,
      source: JSON.stringify(child, (key, value: unknown) =>
        key === "position" ? undefined : value,
      ),
    }));
  const children = alignBlocks(asBlocks(old), asBlocks(current)).map(
    ([before, after]) => {
      if (after === undefined)
        return framed(
          marked(before?.node ?? { type: "text" }, "removedText"),
          "removed",
        );
      if (before === undefined)
        return framed(marked(after.node, "insertedText"), "added");
      return before.source === after.source
        ? after.node
        : mergeNodes(before.node, after.node);
    },
  );
  return { ...current, children };
}

/** Frame a block inside of another that has no words of its own to mark, such as code. */
function framed(node: MarkdownNode, change: "added" | "removed"): MarkdownNode {
  if (hasMarks(node)) return node;
  return {
    type: change === "added" ? "insertedBlock" : "removedBlock",
    data: {
      hName: "div",
      hProperties: { className: ["proposed-block"], dataChange: change },
    },
    children: [node],
  };
}

function hasMarks(node: MarkdownNode): boolean {
  return (
    /^(?:inserted|removed)/u.test(node.type) ||
    (node.children ?? []).some(hasMarks)
  );
}

function mark(children: readonly MarkdownNode[], type: Mark): MarkdownNode {
  return type === "insertedText"
    ? { type, data: { hName: "ins" }, children }
    : {
        type,
        data: {
          hName: "del",
          hProperties: { className: ["proposed-removal"] },
        },
        children,
      };
}

/** Mark all the words of a block. Code and rules have none and stay as they are. */
function marked(node: MarkdownNode, type: Mark): MarkdownNode {
  if (node.type === "text" || node.type === "inlineCode")
    return mark([node], type);
  if (node.type === "image") return mark([node], type);
  if (node.children === undefined || node.type === CODE_WITH_INFO) return node;
  return {
    ...node,
    children: node.children.map((child) => marked(child, type)),
  };
}

/* Words ------------------------------------------------------------------ */

interface Piece {
  readonly text: string;
  /** The text, and what it stands in: the same word in another link is another word. */
  readonly key: string;
  readonly space: boolean;
}

function isWord(piece: Piece): boolean {
  return !piece.space && /[\p{L}\p{N}]/u.test(piece.text);
}

const PIECES = /\s+|[\p{L}\p{N}\p{M}_]+|[^\s\p{L}\p{N}\p{M}_]/gu;

function piecesOf(node: MarkdownNode, around = ""): readonly Piece[] {
  if (node.type === "text")
    return (node.value?.match(PIECES) ?? []).map((text) => ({
      text,
      key: `${text}\0${around}`,
      space: text.trim() === "",
    }));
  if (node.type === "break") return [{ text: "\n", key: "\n", space: true }];
  if (node.children === undefined) {
    const text = nodeText(node);
    const key = `${text}\0${around}\0${node.type}\0${node.url ?? ""}`;
    return [{ text, key, space: false }];
  }
  const inner = PHRASES.has(node.type)
    ? `${around}\0${node.type}\0${node.url ?? ""}\0${node.title ?? ""}`
    : around;
  return node.children.flatMap((child) => piecesOf(child, inner));
}

const PHRASES = new Set(["emphasis", "strong", "delete", "link"]);

/** Mark in the current version of a block which words it adds, and put in those it drops. */
function markWords(old: MarkdownNode, current: MarkdownNode): MarkdownNode {
  const before = piecesOf(old);
  const after = piecesOf(current);
  const inserted = new Set<number>();
  const removed = new Map<number, string>();

  for (const gap of gapsBetweenWords(before, after)) {
    let [first, end] = gap.current;
    let gone = before
      .slice(...gap.old)
      .map(({ text }) => text)
      .join("");
    if (first < end && after[first]?.space) {
      first += 1;
      gone = gone.trimStart();
    }
    if (first < end && after[end - 1]?.space) {
      end -= 1;
      gone = gone.trimEnd();
    }
    for (let index = first; index < end; index += 1) inserted.add(index);
    if (gone.trim() !== "") removed.set(first, gone);
  }

  let at = 0;
  function dropped(): readonly MarkdownNode[] {
    const text = removed.get(at);
    if (text === undefined) return [];
    removed.delete(at);
    return [mark([{ type: "text", value: text }], "removedText")];
  }
  function rebuild(node: MarkdownNode): readonly MarkdownNode[] {
    const result: MarkdownNode[] = [...dropped()];
    if (node.type === "text") {
      for (const { text } of piecesOf(node)) {
        result.push(...dropped());
        const isNew = inserted.has(at);
        const last = result.at(-1);
        const open = isNew ? last?.children?.[0] : last;
        if (open?.type === "text" && (!isNew || last?.type === "insertedText"))
          result[result.length - 1] = isNew
            ? mark(
                [{ type: "text", value: `${open.value}${text}` }],
                "insertedText",
              )
            : { type: "text", value: `${open.value}${text}` };
        else {
          const piece = { type: "text", value: text };
          result.push(isNew ? mark([piece], "insertedText") : piece);
        }
        at += 1;
      }
      return result;
    }
    if (node.children === undefined) {
      result.push(inserted.has(at) ? mark([node], "insertedText") : node);
      at += 1;
      return result;
    }
    result.push({ ...node, children: node.children.flatMap(rebuild) });
    return result;
  }

  const children = (current.children ?? []).flatMap(rebuild);
  return { ...current, children: [...children, ...dropped()] };
}

function gapsBetweenWords(
  old: readonly Piece[],
  current: readonly Piece[],
): readonly Gap[] {
  const places = (pieces: readonly Piece[]) =>
    pieces.flatMap((piece, index) => (piece.space ? [] : [index]));
  const oldPlaces = places(old);
  const currentPlaces = places(current);
  const gaps = gapsBetween(
    oldPlaces.map((index) => old[index]?.key ?? ""),
    currentPlaces.map((index) => current[index]?.key ?? ""),
  );
  let oldStart = 0;
  let currentStart = 0;
  return gaps.map(({ next }) => {
    const oldEnd = oldPlaces[next?.old ?? Infinity] ?? old.length;
    const currentEnd =
      currentPlaces[next?.current ?? Infinity] ?? current.length;
    const gap: Gap = {
      old: [oldStart, oldEnd],
      current: [currentStart, currentEnd],
      next,
    };
    oldStart = oldEnd + 1;
    currentStart = currentEnd + 1;
    return gap;
  });
}

/* Sequences -------------------------------------------------------------- */

/** What two sequences do not share between two neighbouring items that they do. */
interface Gap {
  readonly old: readonly [start: number, end: number];
  readonly current: readonly [start: number, end: number];
  /** The shared item that follows, or `null` at the end. */
  readonly next: { readonly old: number; readonly current: number } | null;
}

/** Above this, a comparison would take too long, and what differs is shown as a whole. */
const MAX_CELLS = 4_000_000;

/** Find a longest common subsequence and answer with what lies between its items. */
function gapsBetween(
  old: readonly string[],
  current: readonly string[],
): readonly Gap[] {
  let start = 0;
  while (start < old.length && old[start] === current[start]) start += 1;
  let oldEnd = old.length;
  let currentEnd = current.length;
  while (
    oldEnd > start &&
    currentEnd > start &&
    old[oldEnd - 1] === current[currentEnd - 1]
  ) {
    oldEnd -= 1;
    currentEnd -= 1;
  }

  const shared: { old: number; current: number }[] = [];
  for (let index = 0; index < start; index += 1)
    shared.push({ old: index, current: index });
  shared.push(
    ...longestCommon(
      old.slice(start, oldEnd),
      current.slice(start, currentEnd),
    ).map((match) => ({
      old: match.old + start,
      current: match.current + start,
    })),
  );
  for (let index = 0; oldEnd + index < old.length; index += 1)
    shared.push({ old: oldEnd + index, current: currentEnd + index });

  let oldStart = 0;
  let currentStart = 0;
  const gaps: Gap[] = shared.map((next) => {
    const gap: Gap = {
      old: [oldStart, next.old],
      current: [currentStart, next.current],
      next,
    };
    oldStart = next.old + 1;
    currentStart = next.current + 1;
    return gap;
  });
  gaps.push({
    old: [oldStart, old.length],
    current: [currentStart, current.length],
    next: null,
  });
  return gaps;
}

function longestCommon(
  old: readonly string[],
  current: readonly string[],
): readonly { old: number; current: number }[] {
  const width = current.length + 1;
  if (old.length === 0 || current.length === 0) return [];
  if ((old.length + 1) * width > MAX_CELLS) return [];
  // Each cell holds the length of the longest common rest from its two places on.
  const rest = new Uint32Array((old.length + 1) * width);
  const cell = (row: number, column: number) => rest[row * width + column] ?? 0;
  for (let row = old.length - 1; row >= 0; row -= 1)
    for (let column = current.length - 1; column >= 0; column -= 1)
      rest[row * width + column] =
        old[row] === current[column]
          ? cell(row + 1, column + 1) + 1
          : Math.max(cell(row + 1, column), cell(row, column + 1));

  const matches: { old: number; current: number }[] = [];
  let row = 0;
  let column = 0;
  while (row < old.length && column < current.length) {
    if (old[row] === current[column]) {
      matches.push({ old: row, current: column });
      row += 1;
      column += 1;
    } else if (cell(row + 1, column) >= cell(row, column + 1)) row += 1;
    else column += 1;
  }
  return matches;
}
