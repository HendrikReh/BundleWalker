// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

import type { ReactNode } from "react";

export type IconName =
  | "browse"
  | "ask"
  | "lint"
  | "review"
  | "ingest"
  | "back"
  | "file"
  | "refresh"
  | "inbox"
  | "alert";

const PATHS: Readonly<Record<IconName, ReactNode>> = {
  browse: (
    <>
      <path d="M4 5.5A1.5 1.5 0 0 1 5.5 4H10v16H5.5A1.5 1.5 0 0 1 4 18.5z" />
      <path d="M10 4h4.5v16H10z" />
      <path d="m14.9 6.2 3.4-.9 3.3 13.5-3.4.9z" />
    </>
  ),
  ask: (
    <>
      <path d="M20 12a8 8 0 0 1-11.6 7.1L4 20l1-4.1A8 8 0 1 1 20 12z" />
      <path d="M9.8 9.6a2.3 2.3 0 0 1 4.5.7c0 1.5-2.3 1.9-2.3 3.2" />
      <path d="M12 16.4v.1" />
    </>
  ),
  lint: (
    <>
      <path d="M12 3 5 6v5.5c0 4.2 2.9 7.6 7 9.5 4.1-1.9 7-5.3 7-9.5V6z" />
      <path d="m9 12 2.2 2.2L15.2 10" />
    </>
  ),
  review: (
    <>
      <path d="M6 4v16" />
      <path d="M18 4v16" />
      <path d="M9 8h6" />
      <path d="M12 5v6" />
      <path d="M9 16h6" />
    </>
  ),
  ingest: (
    <>
      <path d="M12 4v11" />
      <path d="m7.5 10.5 4.5 4.5 4.5-4.5" />
      <path d="M5 19.5h14" />
    </>
  ),
  back: (
    <>
      <path d="M19 12H5" />
      <path d="m11 6-6 6 6 6" />
    </>
  ),
  file: (
    <>
      <path d="M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10.5A.5.5 0 0 1 6.5 20V4a.5.5 0 0 1 .5-.5z" />
      <path d="M14 3.5V8h4" />
    </>
  ),
  refresh: (
    <>
      <path d="M19.5 12a7.5 7.5 0 0 1-13.2 4.9" />
      <path d="M4.5 12a7.5 7.5 0 0 1 13.2-4.9" />
      <path d="M17.5 3.5v4h-4" />
      <path d="M6.5 20.5v-4h4" />
    </>
  ),
  inbox: (
    <>
      <path d="M4 13.5 6.5 5h11L20 13.5V19H4z" />
      <path d="M4 13.5h4.5a3.5 3.5 0 0 0 7 0H20" />
    </>
  ),
  alert: (
    <>
      <path d="M12 4 3 19.5h18z" />
      <path d="M12 10v4.5" />
      <path d="M12 17v.1" />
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
