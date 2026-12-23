// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ReactNode } from "react";
import { useId, useLayoutEffect, useRef } from "react";

/** A window over the page. It is open as long as it is rendered. */
export function Dialog({
  title,
  actions,
  onClose,
  children,
}: {
  readonly title: string;
  readonly actions: ReactNode;
  /** The Escape key asks for it as well. */
  readonly onClose: () => void;
  readonly children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const headingId = useId();

  // Closing gives the focus back to the button that opened it, but only while the element is
  // still in the page. The cleanup of useEffect comes after React has removed it.
  useLayoutEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  return (
    <dialog
      className="dialog"
      ref={dialog}
      aria-labelledby={headingId}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <h2 id={headingId}>{title}</h2>
      <div className="dialog-body">{children}</div>
      <div className="form-actions">{actions}</div>
    </dialog>
  );
}
