// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

export function OperationProgress({ message }: { readonly message: string }) {
  return (
    <output
      className="operation-progress"
      role="status"
      aria-live="polite"
      data-busy={message.endsWith("…") ? "true" : undefined}
    >
      {message}
    </output>
  );
}
