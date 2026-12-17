// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { expect, test } from "vitest";

import { metadataTimestamp } from "./timestamp";

test.each([
  ["a space before the time", "timestamp: 2026-07-25 12:00:00+00:00"],
  ["ISO form in quotes", "timestamp: '2026-07-25T12:00:00Z'"],
  ["Windows line ends", "type: Topic\r\ntimestamp: 2026-07-25T12:00:00Z\r"],
])("reads a timestamp written with %s", (_description, metadata) => {
  expect(metadataTimestamp(metadata)?.toISOString()).toBe(
    "2026-07-25T12:00:00.000Z",
  );
});

test.each([
  ["no metadata", null],
  ["no timestamp", "type: Topic"],
  ["a timestamp that is no date", "timestamp: soon"],
  ["a nested timestamp", "sources:\n  timestamp: 2026-07-25T12:00:00Z"],
])("reads nothing from %s", (_description, metadata) => {
  expect(metadataTimestamp(metadata)).toBeNull();
});
