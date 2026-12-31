# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import difflib
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote

from bundlewalker.domain import OkfDocument
from bundlewalker.files import path_exists, path_is_dir, path_is_file, path_is_symlink
from bundlewalker.okf.bundle import split_bundle_metadata as split_bundle_metadata
from bundlewalker.okf.provenance import OKF_VERSION
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.tree import bundle_entries

# Bundle metadata that a newly initialized bundle declares in its root index (OKF v0.3 §8.1).
BUNDLE_METADATA_SEED = f'---\nokf_version: "{OKF_VERSION}"\n---\n'

_LOG_TITLE = "# Knowledge Update Log"
_LOG_HEADING = re.compile(r"^## (\d{4}-\d{2}-\d{2})[ \t]*$", re.MULTILINE)


def with_bundle_metadata(bundle_metadata: str, listing: str) -> str:
    """Place a generated root listing below an existing bundle metadata block."""
    if not bundle_metadata:
        return listing
    terminator = "" if bundle_metadata.endswith(("\n", "\r")) else "\n"
    return f"{bundle_metadata}{terminator}\n{listing}"


def regenerate_indexes(root: Path, *, preserve_custom: bool = False) -> None:
    """Rewrite every generated index, keeping the bundle metadata of the root index."""
    root.mkdir(parents=True, exist_ok=True)
    documents = OkfRepository(root).scan()
    managed_tree = True
    if preserve_custom:
        main = root / "index.md"
        managed_tree = (
            path_is_file(main)
            and index_kind(main.read_text(encoding="utf-8"), "# Knowledge Index") == "managed"
        )
    directories = {root}
    directories.update(
        path for path in bundle_entries(root) if path_is_dir(path) and not path_is_symlink(path)
    )

    for directory, listing in index_listings(root, directories, documents.values()):
        index_path = directory / "index.md"
        if preserve_custom:
            if not path_is_file(index_path):
                if not managed_tree:
                    continue
            elif (
                index_kind(index_path.read_text(encoding="utf-8"), listing.splitlines()[0])
                != "managed"
            ):
                continue
        if directory == root:
            listing = with_bundle_metadata(_existing_bundle_metadata(index_path), listing)
        index_path.write_text(listing, encoding="utf-8")


def _existing_bundle_metadata(index_path: Path) -> str:
    """Return the block of an index, and fail if there is a file that cannot be read.

    The block is the user's and is nowhere else, so it must not be lost without a word.
    """
    if path_is_symlink(index_path) or not path_is_file(index_path):
        return ""
    try:
        existing = index_path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return ""
    return split_bundle_metadata(existing)[0]


def prepend_log_entry(
    root: Path,
    summary: str,
    *,
    date: datetime,
    kind: str = "Update",
) -> None:
    """Add an entry to the log, where the newest comes first, and keep all that is in it.

    The log is the user's as much as BundleWalker's. Between its entries may be anything that
    was written by hand, and it stays with the date that it is below.
    """
    root.mkdir(parents=True, exist_ok=True)
    log_path = root / "log.md"
    log = log_path.read_text(encoding="utf-8") if path_exists(log_path) else ""
    introduction, *parts = _LOG_HEADING.split(log)
    sections = list(zip(parts[::2], parts[1::2], strict=True))
    today = date.date().isoformat()
    entry = f"* **{_one_line(kind)}**: {_one_line(summary)}\n"

    for number, (section_date, content) in enumerate(sections):
        if section_date == today:
            content = content.lstrip("\n")
            separator = "" if content.startswith("* ") else "\n"
            sections[number] = (today, f"{entry}{separator}{content}")
            break
    else:
        sections.append((today, entry))
        sections.sort(key=lambda section: section[0], reverse=True)

    blocks = [introduction.strip("\n") or _LOG_TITLE]
    for section_date, content in sections:
        blocks += [f"## {section_date}", content.strip("\n")]
    log_path.write_text("\n\n".join(filter(None, blocks)) + "\n", encoding="utf-8")


def tree_diff(old: Path, new: Path) -> str:
    old_files = _read_text_tree(old)
    new_files = _read_text_tree(new)
    chunks: list[str] = []
    relative_paths = sorted(set(old_files) | set(new_files), key=PurePosixPath.as_posix)

    for relative_path in relative_paths:
        old_text = old_files.get(relative_path)
        new_text = new_files.get(relative_path)
        if old_text == new_text:
            continue
        old_name = f"wiki/{relative_path.as_posix()}" if old_text is not None else "/dev/null"
        new_name = f"wiki/{relative_path.as_posix()}" if new_text is not None else "/dev/null"
        diff_chunks = difflib.unified_diff(
            [] if old_text is None else old_text.splitlines(keepends=True),
            [] if new_text is None else new_text.splitlines(keepends=True),
            fromfile=old_name,
            tofile=new_name,
            lineterm="\n",
        )
        chunks.extend(terminate_diff_chunk(chunk) for chunk in diff_chunks)
    return "".join(chunks)


def terminate_diff_chunk(chunk: str) -> str:
    if chunk.endswith(("\n", "\r")):
        return chunk
    return f"{chunk}\n\\ No newline at end of file\n"


def index_listings(
    root: Path, directories: Iterable[Path], documents: Iterable[OkfDocument]
) -> Iterator[tuple[Path, str]]:
    """Render the index of each directory of a bundle, in the order of their paths.

    The directories include the root. The documents keep their order.
    """
    by_path = sorted((path.relative_to(root).as_posix(), path) for path in directories)
    # What belongs to a directory is collected in one pass, by the path of the directory.
    child_directories: defaultdict[str, list[Path]] = defaultdict(list)
    child_documents: defaultdict[str, list[OkfDocument]] = defaultdict(list)
    for relative, path in by_path:
        if path != root:
            child_directories[PurePosixPath(relative).parent.as_posix()].append(path)
    for document in documents:
        child_documents[PurePosixPath(document.concept_id).parent.as_posix()].append(document)
    for relative, path in by_path:
        yield (
            path,
            render_index(
                path,
                Path(relative),
                child_directories.get(relative, []),
                child_documents.get(relative, []),
            ),
        )


def render_index(
    directory: Path,
    relative_directory: Path,
    child_directories: list[Path],
    child_documents: list[OkfDocument],
) -> str:
    title = (
        "Knowledge Index"
        if relative_directory == Path()
        else _directory_title(relative_directory.name)
    )
    sections = [f"# {title}"]
    if child_directories:
        directory_lines = [_directory_line(path.name) for path in child_directories]
        sections.append("## Directories\n\n" + "\n".join(directory_lines))
    if child_documents:
        concept_lines: list[str] = []
        for item in child_documents:
            target = item.path.relative_to(directory).as_posix()
            title = item.metadata.title or _directory_title(PurePosixPath(item.concept_id).name)
            description = item.metadata.description or ""
            concept_lines.append(f"* {_markdown_link(title, target)} - {description}")
        sections.append("## Concepts\n\n" + "\n".join(concept_lines))
    return "\n\n".join(sections) + "\n"


def _directory_line(name: str) -> str:
    title = _directory_title(name)
    return f"* {_markdown_link(title, f'{name}/index.md')} - Browse {title} concepts."


_ENTRY = re.compile(r"\* \[(?:[^\[\]\\]|\\[\\\[\]])*\]\(([^ )]+)\) - .*")


def index_kind(content: str | None, heading: str) -> str:
    """Recognize even stale generated sections, preserving ambiguous custom listings."""
    if content is None:
        return "absent"
    listing = split_bundle_metadata(content)[1].strip("\n")
    title, *parts = listing.split("\n\n")
    if title != heading:
        return "custom"
    for section in ("## Directories", "## Concepts"):
        if not parts or parts[0] != section:
            continue
        if len(parts) < 2:
            return "custom"
        previous = ""
        for line in parts[1].splitlines():
            match = _ENTRY.fullmatch(line)
            if not match:
                return "custom"
            target = match[1]
            name = unquote(
                target.removesuffix("/index.md") if section == "## Directories" else target
            )
            if name.startswith(".") or "/" in name or "\\" in name:
                return "custom"
            if section == "## Directories":
                if line != _directory_line(name):
                    return "custom"
                key = name
            else:
                if not name.lower().endswith(".md") or quote(name) != target:
                    return "custom"
                key = name[:-3]
            if key <= previous:
                return "custom"
            previous = key
        parts = parts[2:]
    return "custom" if parts else "managed"


def _directory_title(name: str) -> str:
    return name.replace("-", " ").title()


def _markdown_link(label: str, target: str) -> str:
    escaped_label = label.replace("\\", "\\\\").replace("[", r"\[").replace("]", r"\]")
    return f"[{escaped_label}]({quote(target, safe='/')})"


def _one_line(value: str) -> str:
    return " ".join(value.split())


def _read_text_tree(root: Path) -> dict[PurePosixPath, str]:
    files: dict[PurePosixPath, str] = {}
    if not path_is_dir(root):
        return files
    for path in bundle_entries(root):
        if not path_is_file(path) or path_is_symlink(path):
            continue
        try:
            text = path.read_text(encoding="utf-8", newline="")
        except UnicodeDecodeError:
            continue
        files[PurePosixPath(path.relative_to(root).as_posix())] = text
    return files
