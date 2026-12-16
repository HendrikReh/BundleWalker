# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""End an operation on a workspace at any step, or let one of its steps fail."""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from bundlewalker.changes import ChangeValidationContext
from bundlewalker.domain import ChangeOperation, ChangeSet, Citation, ConceptType, DraftConcept
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.workspace import RawSource, Workspace, load_raw_source

# Every change to the directory structure goes through one of these calls. ``fsync`` is left
# out on purpose: it changes nothing a simulated interruption can observe, so the state
# before an fsync is the state before the next call listed here.
STEPS = ("link", "mkdir", "rename", "replace", "rmdir", "unlink")


class SimulatedCrash(BaseException):
    """Stands in for a process death; deliberately not an Exception."""


class Interruptions:
    """Stop an operation before its Nth structural step, then keep the process 'dead'.

    Or let that step fail as on a full disk, after which the process goes on.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.trace: list[str] = []
        self._crash_at: int | None = None
        self._fail_at: int | None = None
        self._armed = False
        self._dead = False
        for name in STEPS:
            monkeypatch.setattr(os, name, self._wrap(name, getattr(os, name)))

    def _wrap(self, name: str, original: Callable[..., Any]) -> Callable[..., Any]:
        def step(*args: Any, **kwargs: Any) -> Any:
            if self._dead:
                # A killed process runs no cleanup handler, so handlers must not get to
                # change the filesystem after the simulated death either.
                raise SimulatedCrash
            if self._armed:
                self.trace.append(name)
                if len(self.trace) == self._crash_at:
                    self._dead = True
                    raise SimulatedCrash
                if len(self.trace) == self._fail_at:
                    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(args[0]))
            return original(*args, **kwargs)

        return step

    def run(
        self,
        operation: Callable[[], object],
        *,
        crash_at: int | None = None,
        fail_at: int | None = None,
    ) -> bool:
        """Run one operation and report whether the simulated crash interrupted it."""
        self.trace = []
        self._crash_at = crash_at
        self._fail_at = fail_at
        self._armed = True
        try:
            operation()
        except SimulatedCrash:
            return True
        finally:
            self._armed = False
            self._dead = False
        return False


def tree_bytes(root: Path) -> dict[str, bytes]:
    """Return the content of every regular file below a directory, by its path."""
    if not root.is_dir():
        return {}
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def private_entries(workspace: Workspace, name: str) -> list[str]:
    """Return the names in one of the directories that BundleWalker keeps for itself."""
    directory = workspace.root / ".bundlewalker" / name
    return sorted(path.name for path in directory.iterdir()) if directory.is_dir() else []


def source_change(
    workspace: Workspace,
    source_path: Path,
    title: str,
) -> tuple[RawSource, ChangeSet, ChangeValidationContext]:
    """Propose what the ingestion of a source file adds: one Source document that cites it."""
    source = load_raw_source(source_path, workspace)
    draft = DraftConcept(
        operation=ChangeOperation.CREATE,
        path=source.concept_id,
        type=ConceptType.SOURCE,
        title=title,
        description=f"Knowledge about {title}.",
        tags=["test"],
        body=f"# {title}\n\nA grounded claim [1].\n",
        citations=[Citation(number=1, concept_id=source.concept_id, start_line=1, end_line=1)],
    )
    change_set = ChangeSet(
        summary=f"Integrated {title}.",
        source_sha256=source.sha256,
        drafts=[draft],
    )
    context = ChangeValidationContext(
        mode="ingest",
        repository=OkfRepository(workspace.wiki_dir),
        readable_concepts=frozenset(),
        source=source,
    )
    return source, change_set, context
