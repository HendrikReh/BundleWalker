// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: GPL-3.0-or-later

/** A concept type label, tinted for the four OKF concept types. */
export function TypeBadge({
  type,
  className,
}: {
  readonly type: string;
  readonly className?: string;
}) {
  return (
    <span
      className={className ? `badge ${className}` : "badge"}
      data-type={type}
    >
      {type}
    </span>
  );
}

export function TagList({ tags }: { readonly tags: readonly string[] }) {
  if (tags.length === 0) return null;
  return (
    <ul className="tag-list" aria-label="Tags">
      {tags.map((tag) => (
        <li className="tag" key={tag}>
          {tag}
        </li>
      ))}
    </ul>
  );
}
