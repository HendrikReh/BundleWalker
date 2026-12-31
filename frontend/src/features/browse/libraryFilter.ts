// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { WebLibraryRequest } from "../../api/contracts";
/** What the list is narrowed to besides words and type. An empty value narrows nothing. */
export type StateFilter = Required<
  Pick<WebLibraryRequest, "trust" | "status" | "freshness" | "show">
>;

export const NO_FILTER: StateFilter = {
  trust: "",
  freshness: "",
  status: "",
  show: "",
};

export function isNarrowed(filter: StateFilter): boolean {
  return Object.values(filter).some((value) => value !== "");
}
