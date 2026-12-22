// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

const PLURALS: ReadonlyMap<string, string> = new Map([
  ["Entity", "Entities"],
  ["Source", "Sources"],
  ["Synthesis", "Syntheses"],
  ["Topic", "Topics"],
]);

/** The name of a page type for so many pages. A foreign type stays as it is. */
export function typeName(type: string, count = 2): string {
  return count === 1 ? type : (PLURALS.get(type) ?? type);
}
