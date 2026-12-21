# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Exchange visible wiki content, keeping source files and workspace state local."""

from base64 import b64encode
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from pydantic import BaseModel

from bundlewalker.application.bookmarks import WorkspaceManager
from bundlewalker.application.errors import ApplicationError
from bundlewalker.application.explorer import documents, invalid, snapshot
from bundlewalker.files import path_is_file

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


def search(manager: WorkspaceManager, ids: list[str], query: str) -> Results:
    term = query.strip().casefold()
    if not term or len(set(ids)) != len(ids):
        raise invalid("Choose distinct workspaces and enter search text.")
    items = {item.id: item for item in manager.entries()}
    unavailable: list[str] = []
    hits: list[Hit] = []
    truncated = False
    for key in ids:
        item = items.get(key)
        if item is None:
            unavailable.append(key)
            continue
        try:
            with snapshot(item.workspace().wiki_dir) as root:
                selected, more = _matches(root, key, term)
        except ApplicationError:
            unavailable.append(key)
        else:
            hits.extend(selected)
            truncated = truncated or more
    return Results(hits=tuple(hits), unavailable=tuple(unavailable), truncated=truncated)


def _matches(root: Path, bookmark: str, term: str) -> tuple[list[Hit], bool]:
    """Return the first hits of one workspace, and whether there are more.

    A page whose title or ID is the term comes first, wherever it is in the workspace. So the
    limit applies only after every page was seen.
    """
    exact: list[Hit] = []
    others: list[Hit] = []
    for doc in documents(root):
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
