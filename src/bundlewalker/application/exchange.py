# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Exchange visible wiki content, keeping source files and workspace state local."""

import asyncio
import ntpath
import os
import stat
from base64 import b64encode
from collections.abc import Iterator
from functools import partial
from io import BytesIO
from pathlib import Path
from typing import BinaryIO
from zipfile import ZIP_DEFLATED, ZipFile

from pydantic import BaseModel

from bundlewalker.application.bookmarks import WorkspaceManager
from bundlewalker.application.errors import ApplicationError
from bundlewalker.application.explorer import invalid, snapshot
from bundlewalker.cancellation import checkpoint
from bundlewalker.coordination import expensive_operation, off_event_loop
from bundlewalker.domain import OkfDocument
from bundlewalker.errors import BundleWalkerError, OkfError
from bundlewalker.files import open_directory_below, path_is_file
from bundlewalker.okf.documents import RESERVED_NAMES, parse_document_bytes
from bundlewalker.okf.snapshot import consistent_tree
from bundlewalker.paths import belongs_to_another_program
from bundlewalker.workspace import Workspace

_MAX_HITS = 50
"""How many hits one workspace contributes. One more is kept to tell that there are others."""


class Hit(BaseModel):
    bookmark: str
    id: str
    title: str
    type: str
    excerpt: str


class Results(BaseModel):
    hits: tuple[Hit, ...]
    unavailable: tuple[str, ...]
    truncated: bool


def export(root: Path) -> str:
    output = BytesIO()
    with (
        snapshot(root, assets=True) as folder,
        ZipFile(output, "w", compression=ZIP_DEFLATED) as archive,
    ):
        for path in sorted(folder.rglob("*")):
            if path_is_file(path):
                relative = path.relative_to(folder)
                if any(":" in p or p.endswith((" ", ".")) for p in relative.parts):
                    raise invalid("Rename non-portable file names before export.")
                archive.writestr(relative.as_posix(), path.read_bytes())
    return b64encode(output.getvalue()).decode("ascii")


MAX_MANAGED_BYTES = 512 * 1024 * 1024
MAX_MANAGED_ENTRIES = 50_000
BLOCK = 256 * 1024


def _raise(error: OSError) -> None:
    raise error


def _visible_names(names: list[str]) -> Iterator[str]:
    for i, name in enumerate(names):
        if i % 64 == 0:
            checkpoint()
        if not belongs_to_another_program(name):
            yield name


def _visible(ws: Workspace, *, markdown_only: bool) -> Iterator[tuple[Path, BinaryIO, int]]:
    """One regular file at a time. Never reopen a validated path by name."""
    with open_directory_below(
        ws.root, Path(ws.config.wiki_dir).parts, lambda _: invalid("Cannot open wiki.")
    ) as fd:
        remaining = MAX_MANAGED_BYTES
        entries = MAX_MANAGED_ENTRIES
        for base, dirs, files, parent in os.fwalk(
            ".", dir_fd=fd, follow_symlinks=False, onerror=_raise
        ):
            checkpoint()
            dirs[:] = sorted(_visible_names(dirs))
            files = sorted(_visible_names(files))
            entries -= len(dirs) + len(files)
            if entries < 0 or len(Path(base).parts) > 64:
                raise invalid("Wiki exceeds the entry or nesting limit.")
            if "bundlewalker.toml" in files:
                raise invalid("Nested workspace in wiki.")
            for index, name in enumerate(dirs + files):
                if index % 64 == 0:
                    checkpoint()
                if not markdown_only and (
                    not name.isprintable() or "\\" in name or ntpath.isreserved(name)
                ):
                    raise invalid("Rename non-portable file names before export.")
                kind = os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode
                if not (stat.S_ISDIR(kind) or stat.S_ISREG(kind)):
                    raise invalid("The wiki contains a link or special file.")
            for name in files:
                checkpoint()
                if markdown_only and (
                    not name.casefold().endswith(".md") or name.casefold() in RESERVED_NAMES
                ):
                    continue
                source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                with os.fdopen(source, "rb") as file:
                    meta = os.fstat(source)
                    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                        raise invalid("Choose regular files without links.")
                    remaining -= meta.st_size
                    if remaining < 0:
                        raise invalid("Wiki exceeds the managed size limit.")
                    yield Path(base) / name, file, meta.st_size


def write_archive(ws: Workspace, output: BinaryIO) -> None:
    """Write a private ZIP in fixed-size chunks and verify the source tree before delivery."""
    try:
        with (
            consistent_tree(ws.wiki_dir, max_entries=MAX_MANAGED_ENTRIES),
            ZipFile(output, "w", compression=ZIP_DEFLATED) as archive,
        ):
            for relative, file, size in _visible(ws, markdown_only=False):
                with archive.open(relative.as_posix(), "w") as target:
                    while size:
                        checkpoint()
                        data = file.read(min(size, BLOCK))
                        if not data:
                            raise invalid("File changed during export.")
                        target.write(data)
                        size -= len(data)
                    if file.read(1):
                        raise invalid("File changed during export.")
        output.seek(0)
    except (OkfError, OSError, ValueError, RecursionError) as error:
        raise invalid("Cannot export the wiki. Check its files and available storage.") from error


def _documents(ws: Workspace) -> Iterator[OkfDocument]:
    for relative, file, size in _visible(ws, markdown_only=True):
        if size > 64 * 1024 * 1024:
            raise invalid("Page exceeds the search size limit.")
        data = file.read(size + 1)
        if len(data) != size:
            raise invalid("Page changed during search.")
        try:
            yield parse_document_bytes(ws.wiki_dir / relative, relative, data)
        except OkfError:
            continue


def _search_one(ws: Workspace, key: str, term: str) -> tuple[list[Hit], bool]:
    with consistent_tree(ws.wiki_dir, max_entries=MAX_MANAGED_ENTRIES):
        return _matches(ws, key, term)


async def search(manager: WorkspaceManager, ids: list[str], query: str) -> Results:
    term = query.strip().casefold()
    if not term or len(set(ids)) != len(ids):
        raise invalid("Choose distinct workspaces and enter search text.")
    items = {item.id: item for item in await asyncio.to_thread(manager.entries)}
    unavailable: list[str] = []
    hits: list[Hit] = []
    truncated = False
    for key in ids:
        item = items.get(key)
        if item is None:
            unavailable.append(key)
            continue
        try:
            ws = await asyncio.to_thread(item.workspace)
            async with expensive_operation(ws):
                selected, more = await off_event_loop(ws, partial(_search_one, ws, key, term))
        except (ApplicationError, BundleWalkerError, OSError, ValueError, RecursionError):
            unavailable.append(key)
        else:
            hits.extend(selected)
            truncated = truncated or more
    return Results(hits=tuple(hits), unavailable=tuple(unavailable), truncated=truncated)


def _matches(ws: Workspace, bookmark: str, term: str) -> tuple[list[Hit], bool]:
    """Return the first hits of one workspace, and whether there are more.

    A page whose title or ID is the term comes first, wherever it is in the workspace. So the
    limit applies only after every page was seen.
    """
    exact: list[Hit] = []
    others: list[Hit] = []
    for doc in _documents(ws):
        title = doc.metadata.title or doc.concept_id
        is_exact = term in (doc.concept_id.casefold(), title.casefold())
        found = exact if is_exact else others
        if len(found) > _MAX_HITS:
            continue
        text = " ".join(doc.body.split())
        offset = _find_folded(text, term)
        if offset < 0 and term not in f"{title} {doc.concept_id} {doc.metadata.type}".casefold():
            continue
        start = max(offset - 70, 0)
        found.append(
            Hit(
                bookmark=bookmark,
                id=doc.concept_id,
                title=title[:300],
                type=doc.metadata.type[:128],
                excerpt=text[start : start + 200],
            )
        )
    hits = exact + others
    return hits[:_MAX_HITS], len(hits) > _MAX_HITS


def _find_folded(text: str, term: str) -> int:
    """Return where a case-folded term starts in the text, or -1.

    Some letters grow when folded, as "ß" becomes "ss". So a position in the folded text is
    counted back to the letter of the text that it belongs to.
    """
    folded = text.casefold()
    offset = folded.find(term)
    if offset < 0 or len(folded) == len(text):
        return offset
    end = 0
    for position, letter in enumerate(text):
        end += len(letter.casefold())
        if end > offset:
            return position
    return -1
