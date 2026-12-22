// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

/** The words for what a page says about itself. An unfamiliar value is shown as it is. */
const TRUST: ReadonlyMap<string, string> = new Map([
  ["human-reviewed", "Checked by a person"],
  ["machine-confirmed", "Checked by a tool"],
  ["unverified", "Not checked yet"],
]);
const FRESHNESS: ReadonlyMap<string, string> = new Map([
  ["fresh", "Review not due"],
  ["stale", "Review overdue"],
  ["unknown", "No review date"],
  ["malformed", "Unreadable review date"],
]);
const STATUS: ReadonlyMap<string, string> = new Map([
  ["stable", "In use"],
  ["draft", "Draft"],
  ["deprecated", "Retired"],
  ["unknown", "Unknown status"],
]);

export const STATE_WORDS = {
  trust: TRUST,
  freshness: FRESHNESS,
  status: STATUS,
} as const;
export type StateField = keyof typeof STATE_WORDS;

export function stateWord(field: StateField, value: string): string {
  return STATE_WORDS[field].get(value) ?? value;
}

export type Tone = "good" | "attention" | "plain";

const TONES: ReadonlyMap<string, Tone> = new Map([
  ["human-reviewed", "good"],
  ["fresh", "good"],
  ["stale", "attention"],
  ["malformed", "attention"],
  ["draft", "attention"],
  ["deprecated", "attention"],
]);

export function stateTone(value: string): Tone {
  return TONES.get(value) ?? "plain";
}

/** The state of a page in one line. That a page is in use goes without saying. */
export function stateSummary(state: {
  readonly trust: string;
  readonly freshness: string;
  readonly status: string;
}): string {
  return [
    stateWord("trust", state.trust),
    stateWord("freshness", state.freshness),
    ...(state.status === "stable" ? [] : [stateWord("status", state.status)]),
  ].join(" · ");
}
