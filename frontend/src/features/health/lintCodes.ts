// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

/** What the rules of lint are about. A code without a sentence is shown as it is. */
const TITLES: ReadonlyMap<string, string> = new Map([
  ["ATTR001", "Footnotes that do not fit their sources"],
  ["CITATION001", "Citations that do not hold"],
  ["FIELD001", "Metadata that cannot be used"],
  ["INDEX001", "Index pages that do not match the wiki"],
  ["LINK001", "Links that lead nowhere"],
  ["LOG001", "Change logs that cannot be used"],
  ["OKF001", "Files that cannot be read"],
  ["OKF002", "Files that are not pages"],
  ["ORPHAN001", "Pages that no other page links to"],
  ["PATH001", "Files and folders that are not allowed"],
  ["SOURCE001", "Sources that do not match their original"],
  ["VERSION001", "Missing or unknown OKF version"],
]);

export function problemTitle(code: string): string | undefined {
  return TITLES.get(code);
}

/** Whether the title says all that the message of such a finding could add. */
export function saysItAll(code: string): boolean {
  return code === "ORPHAN001";
}

/** One finding of a page in words, where the page itself is on the screen. */
export function problemText(code: string, message: string): string {
  return saysItAll(code) ? "No other page links to this one." : message;
}
