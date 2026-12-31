# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Descriptor-based access to a managed original for a specific document."""

import os
import stat
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path

from bundlewalker.domain import OkfDocument
from bundlewalker.errors import WorkspaceBusyError
from bundlewalker.files import open_directory_below
from bundlewalker.okf.fields import text
from bundlewalker.okf.provenance import SOURCE_RESOURCE_PREFIX
from bundlewalker.okf.snapshot import Stamp, file_stamp
from bundlewalker.paths import relative_parts
from bundlewalker.workspace import Workspace

type OriginalReads = dict[tuple[Path, tuple[str, ...]], Stamp]
_reads: ContextVar[OriginalReads | None] = ContextVar("original_reads", default=None)


@contextmanager
def consistent_originals() -> Generator[None]:
    """Recheck only originals used by this operation, including cached evidence."""
    if _reads.get() is not None:
        yield
        return
    reads: OriginalReads = {}
    token = _reads.set(reads)
    try:
        yield
        for (root, parts), expected in reads.items():
            try:
                with open_directory_below(root, parts[:-1], ValueError) as fd:
                    live = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
            except (OSError, ValueError) as exc:
                raise WorkspaceBusyError("original changed during read") from exc
            if file_stamp(live) != expected:
                raise WorkspaceBusyError("original changed during read")
    finally:
        _reads.reset(token)


def checked_original(workspace: Workspace, doc: OkfDocument) -> tuple[str, str]:
    raw = text((doc.metadata.model_extra or {}).get("raw_path"))
    if doc.metadata.type != "Source" or not raw:
        raise ValueError("unavailable original")
    parts = relative_parts(raw)
    if (
        not parts
        or parts[:-1] != relative_parts(workspace.config.raw_dir)
        or (workspace.root / raw).suffix not in {".md", ".txt"}
    ):
        raise ValueError("unavailable original")
    with open_directory_below(workspace.root, parts[:-1], ValueError) as fd:
        file = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            info = os.fstat(file)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("not a regular file")
            if (reads := _reads.get()) is not None:
                reads.setdefault((workspace.root, parts), file_stamp(info))
            with os.fdopen(file, "rb", closefd=False) as handle:
                data = handle.read(4_000_001)
            if len(data) > 4_000_000:
                raise ValueError("oversized original")
        finally:
            os.close(file)
    checksum = sha256(data).hexdigest()
    if (doc.metadata.model_extra or {}).get(
        "source_sha256"
    ) != checksum or doc.metadata.resource != SOURCE_RESOURCE_PREFIX + checksum:
        raise ValueError("unavailable original")
    return data.decode("utf-8"), checksum
