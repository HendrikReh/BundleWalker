# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Create a separate workspace from the visible files of an inspected snapshot."""

from hashlib import sha256
from pathlib import Path

from pydantic import BaseModel

from bundlewalker.application.bookmarks import Bookmark, WorkspaceManager
from bundlewalker.application.explorer import invalid, snapshot
from bundlewalker.files import path_is_file
from bundlewalker.okf.lint import has_errors, lint_bundle


class Manifest(BaseModel):
    files: tuple[str, ...]
    digest: str
    size: int


def _manifest(root: Path) -> Manifest:
    if not path_is_file(root / "index.md") or has_errors(lint_bundle(root, profile="okf")):
        raise invalid("Resolve OKF validation errors and check the root index before copying.")
    files: list[str] = []
    fingerprint = sha256()
    size = 0
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path_is_file(path):
            files.append(name)
            content = path.read_bytes()
            size += len(content)
            fingerprint.update(name.encode() + b"\0" + sha256(content).digest())
        else:
            fingerprint.update(name.encode() + b"/\0")
    return Manifest(files=tuple(files), digest=fingerprint.hexdigest(), size=size)


def preview(source: Path) -> Manifest:
    with snapshot(source, assets=True) as root:
        return _manifest(root)


def create(
    manager: WorkspaceManager, source: Path, digest: str, parent: Path, name: str
) -> Bookmark:
    with snapshot(source, assets=True) as root:
        if parent.resolve().is_relative_to(source.resolve()):
            raise invalid("Choose a destination outside the original bundle.")
        if _manifest(root).digest != digest:
            raise invalid("The bundle changed. Preview the files again.")
        return manager.create(parent, name, seed=root)
