// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ReactNode } from "react";

export type IconName = "back" | "folder" | "inbox" | "info" | "plus" | "search";

const PATHS: Readonly<Record<IconName, ReactNode>> = {
  back: (
    <>
      <path d="M19 12H5" />
      <path d="m11 6-6 6 6 6" />
    </>
  ),
  folder: (
    <path d="M3 7V5a1 1 0 0 1 1-1h5l2 3h9a1 1 0 0 1 1 1v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Zm0 3h18" />
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5.5M12 7.5v.01" />
    </>
  ),
  plus: <path d="M12 5v14M5 12h14" />,
  search: (
    <>
      <circle cx="10.5" cy="10.5" r="6" />
      <path d="m15 15 5 5" />
    </>
  ),
  inbox: (
    <>
      <path d="M4 13.5 6.5 5h11L20 13.5V19H4z" />
      <path d="M4 13.5h4.5a3.5 3.5 0 0 0 7 0H20" />
    </>
  ),
};

/** A decorative line icon; the surrounding control carries the accessible name. */
export function Icon({ name }: { readonly name: IconName }) {
  return (
    <svg
      aria-hidden="true"
      focusable="false"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {PATHS[name]}
    </svg>
  );
}

/** The BundleWalker mark: an isometric bundle with a path walked across its faces. */
export function BrandMark() {
  return (
    <svg
      className="brand-mark"
      aria-hidden="true"
      focusable="false"
      viewBox="16 10 88 100"
    >
      <path className="mark-top" d="M60 16 L98 38 L60 60 L22 38 Z" />
      <path className="mark-left" d="M22 38 L60 60 L60 104 L22 82 Z" />
      <path className="mark-right" d="M60 60 L98 38 L98 82 L60 104 Z" />
      <path
        className="mark-walk"
        d="M34 70 L48 78 L48 54 L74 39 L86 46"
        fill="none"
        strokeWidth="5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle className="mark-trail" cx="34" cy="70" r="4.5" />
      <circle className="mark-trail" cx="86" cy="46" r="6" />
    </svg>
  );
}
