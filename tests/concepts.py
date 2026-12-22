# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Write a page of a wiki as a person or another program would."""

from pathlib import Path


def write_concept(
    root: Path,
    concept_id: str,
    *,
    concept_type: str = "Topic",
    title: str,
    description: str,
    tags: tuple[str, ...] = (),
    body: str = "# Notes\n",
) -> None:
    path = root / f"{concept_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    tag_lines = "".join(f"  - {tag}\n" for tag in tags)
    tags_field = f"tags:\n{tag_lines}" if tags else "tags: []\n"
    path.write_text(
        f"---\ntype: {concept_type}\ntitle: {title}\n"
        f"description: {description}\n{tags_field}---\n\n{body}",
        encoding="utf-8",
    )
