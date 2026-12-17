// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

export function encodeConceptRoute(conceptId: string): string {
  return conceptId
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
}
