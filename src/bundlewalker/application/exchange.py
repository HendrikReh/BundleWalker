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
        selected: list[Hit] = []
        try:
            with snapshot(item.workspace().wiki_dir) as root:
                for doc in documents(root):
                    title = doc.metadata.title or doc.concept_id
                    text = " ".join(doc.body.split())
                    offset = text.casefold().find(term)
                    if (
                        offset < 0
                        and term not in f"{title} {doc.concept_id} {doc.metadata.type}".casefold()
                    ):
                        continue
                    if len(selected) >= 50:
                        truncated = True
                        break
                    start = max(offset - 70, 0)
                    selected.append(
                        Hit(
                            bookmark=key,
                            id=doc.concept_id,
                            title=title[:300],
                            type=doc.metadata.type[:128],
                            excerpt=text[start : start + 200],
                        )
                    )
        except ApplicationError:
            unavailable.append(key)
        else:
            selected.sort(key=lambda hit: term not in (hit.id.casefold(), hit.title.casefold()))
            hits.extend(selected)
    return Results(hits=tuple(hits), unavailable=tuple(unavailable), truncated=truncated)
