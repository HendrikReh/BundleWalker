# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""A server's event loop must stay free while a workspace is read or written.

The MCP server and the web cockpit run every request on one event loop. Reading or writing a
workspace takes as long as the wiki is large, so none of it may happen on that loop: it would
stop every other request, every heartbeat and every cancellation for as long as it takes.
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePath

import pytest

import bundlewalker.coordination as coordination
from bundlewalker.agents.common import AgentDependencies
from bundlewalker.agents.query import AgentModel
from bundlewalker.application import (
    ApplicationDependencies,
    ApplicationError,
    ApplicationErrorCode,
    InlineSource,
    WorkspaceApplication,
)
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    CitedAnswer,
    ConceptType,
    DraftConcept,
    LintFinding,
    OkfDocument,
    OkfMetadata,
)
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.repository import OkfRepository, ReadableBundle
from bundlewalker.workspace import RawSource, Workspace, initialize_workspace
from tests.locks import workspace_held_elsewhere

NOW = datetime(2026, 7, 17, 12, tzinfo=UTC)
REFRESH_TARGET = "syntheses/current-agent-framework"

# What Python reports before it opens, lists, renames, removes or locks a file.
_FILE_SYSTEM_EVENTS = frozenset(
    {
        "open",
        "os.listdir",
        "os.scandir",
        "os.mkdir",
        "os.rmdir",
        "os.remove",
        "os.rename",
        "os.link",
        "os.truncate",
        "pathlib.Path.glob",
        "pathlib.Path.rglob",
        "shutil.copyfile",
        "shutil.copytree",
        "shutil.rmtree",
        "fcntl.flock",
    }
)


class _FileAccessOnThread:
    """Collect the file-system calls that one thread makes below one directory."""

    def __init__(self, root: Path) -> None:
        self.thread = threading.get_ident()
        self.calls: list[str] = []
        self._roots = (os.fspath(root), os.path.realpath(root))

    def note(self, event: str, arguments: tuple[object, ...]) -> None:
        target = arguments[0] if arguments else None
        if isinstance(target, int):
            # A descriptor: only the workspace lock and directory listings use one.
            self.calls.append(f"{event} <descriptor>")
            return
        if isinstance(target, PurePath):
            path = str(target)
        elif isinstance(target, str | bytes):
            path = os.fsdecode(target)
        else:
            return
        # Absolute paths elsewhere are the interpreter's own, such as a module it imports.
        # A relative path is opened below a directory descriptor, which only BundleWalker does.
        if path.startswith("/") and not path.startswith(self._roots):
            return
        self.calls.append(f"{event} {path}")


_watched: _FileAccessOnThread | None = None


def _audit(event: str, arguments: tuple[object, ...]) -> None:
    watched = _watched
    if (
        watched is not None
        and event in _FILE_SYSTEM_EVENTS
        and threading.get_ident() == watched.thread
    ):
        watched.note(event, arguments)


# An audit hook cannot be removed again. This one does nothing unless a test is watching.
sys.addaudithook(_audit)


@contextmanager
def _file_access_on_this_thread(root: Path) -> Generator[_FileAccessOnThread]:
    global _watched
    watched = _FileAccessOnThread(root)
    _watched = watched
    try:
        yield watched
    finally:
        _watched = None


def _workspace(tmp_path: Path) -> Workspace:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    (workspace.wiki_dir / "topics" / "agents.md").write_text(
        render_document(
            OkfMetadata(
                type="Topic",
                title="Agents",
                description="Knowledge about agents.",
                tags=["agents"],
                timestamp=NOW,
            ),
            "# Agents\n\nAgents can use tools.\n",
        ),
        encoding="utf-8",
    )
    target = workspace.wiki_dir / f"{REFRESH_TARGET}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render_document(
            OkfMetadata(
                type="Synthesis",
                title="Current Agent Framework",
                description="A maintained decision framework.",
                tags=["agents"],
                timestamp=NOW,
            ),
            "# Current answer\n\nAgents can use tools [1].\n\n"
            "# Citations\n\n[1] [Agents](/topics/agents.md)\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)
    return workspace


async def _ingestion_runner(
    _model: AgentModel,
    _dependencies: AgentDependencies,
    source: RawSource,
) -> tuple[ChangeSet, frozenset[str]]:
    citation = Citation(number=1, concept_id=source.concept_id, start_line=1, end_line=1)
    return (
        ChangeSet(
            summary="Integrated notes.",
            source_sha256=source.sha256,
            drafts=[
                DraftConcept(
                    operation=ChangeOperation.CREATE,
                    path=source.concept_id,
                    type=ConceptType.SOURCE,
                    title="Notes",
                    description="Notes from the incoming source.",
                    tags=["notes"],
                    body="# Notes\n\nThe source contains text [1].\n",
                    citations=[citation],
                )
            ],
        ),
        frozenset(),
    )


async def _query_runner(
    _model: AgentModel,
    dependencies: AgentDependencies,
    _question: str,
) -> tuple[CitedAnswer, frozenset[str]]:
    dependencies.read_ids.add("topics/agents")
    return (
        CitedAnswer(
            title="Agent tools",
            body="# Answer\n\nAgents can use tools [1].\n",
            citations=[Citation(number=1, concept_id="topics/agents")],
        ),
        frozenset({"topics/agents"}),
    )


async def _refresh_runner(
    _model: AgentModel,
    dependencies: AgentDependencies,
    _instruction: str,
    _target: OkfDocument,
) -> tuple[CitedAnswer, frozenset[str]]:
    dependencies.read_ids.add("topics/agents")
    return (
        CitedAnswer(
            title="Current Agent Framework",
            body="# Current answer\n\nAgents can use many tools [1].\n",
            citations=[Citation(number=1, concept_id="topics/agents")],
        ),
        frozenset({"topics/agents"}),
    )


async def _semantic_lint_runner(
    _model: AgentModel,
    _dependencies: AgentDependencies,
    _findings: tuple[LintFinding, ...],
) -> tuple[list[LintFinding], frozenset[str]]:
    return [], frozenset()


def _application(tmp_path: Path) -> WorkspaceApplication:
    return WorkspaceApplication(
        _workspace(tmp_path),
        ApplicationDependencies(
            environment={},
            ingestion_runner=_ingestion_runner,
            query_runner=_query_runner,
            refresh_runner=_refresh_runner,
            semantic_lint_runner=_semantic_lint_runner,
            clock=lambda: NOW,
        ),
    )


def _notes() -> InlineSource:
    return InlineSource(source_name="notes.md", content="# Notes\n\nEvidence.\n")


async def _pending_review_id(application: WorkspaceApplication) -> str:
    prepared = await application.prepare_ingestion(_notes(), explicit_model="test:model")
    assert prepared.review is not None
    return prepared.review.review_id


@dataclass(frozen=True, slots=True)
class _Operation:
    """One use of the application; ``before`` gets it ready and is not watched."""

    run: Callable[[WorkspaceApplication, str], Awaitable[object]]
    needs_pending_review: bool = False


async def _prepare_file_ingestion(application: WorkspaceApplication, _review_id: str) -> object:
    source = application.workspace.root.parent / "incoming.md"
    return await application.prepare_file_ingestion(source, explicit_model="test:model")


_OPERATIONS: dict[str, _Operation] = {
    "status": _Operation(lambda application, _: application.status()),
    "list concepts": _Operation(lambda application, _: application.list_concepts()),
    "read a concept": _Operation(
        lambda application, _: application.read_concept("topics/agents"),
    ),
    "search": _Operation(lambda application, _: application.search_concepts("agents")),
    "lint": _Operation(
        lambda application, _: application.lint(semantic=False, explicit_model=None),
    ),
    "semantic lint": _Operation(
        lambda application, _: application.lint(semantic=True, explicit_model="test:model"),
    ),
    "ask": _Operation(
        lambda application, _: application.ask("What do agents use?", explicit_model="test:model"),
    ),
    "prepare an ingestion": _Operation(
        lambda application, _: application.prepare_ingestion(_notes(), explicit_model="test:model"),
    ),
    "prepare an ingestion from a file": _Operation(_prepare_file_ingestion),
    "prepare a synthesis": _Operation(
        lambda application, _: application.prepare_synthesis(
            "What do agents use?",
            explicit_model="test:model",
        ),
    ),
    "prepare a refresh": _Operation(
        lambda application, _: application.prepare_refresh(
            "Refresh this answer",
            REFRESH_TARGET,
            explicit_model="test:model",
        ),
    ),
    "show the pending review": _Operation(
        lambda application, _: application.get_pending_review(),
        needs_pending_review=True,
    ),
    "apply a review": _Operation(
        lambda application, review_id: application.apply_review(review_id),
        needs_pending_review=True,
    ),
    "discard a review": _Operation(
        lambda application, review_id: application.discard_review(review_id),
        needs_pending_review=True,
    ),
}


@pytest.mark.parametrize("name", list(_OPERATIONS))
async def test_no_workspace_file_is_touched_on_the_event_loop(tmp_path: Path, name: str) -> None:
    operation = _OPERATIONS[name]
    application = _application(tmp_path)
    (tmp_path / "incoming.md").write_text("# Incoming\n\nMore evidence.\n", encoding="utf-8")
    review_id = await _pending_review_id(application) if operation.needs_pending_review else ""

    with _file_access_on_this_thread(tmp_path) as on_the_event_loop:
        result = await operation.run(application, review_id)

    assert result is not None
    assert on_the_event_loop.calls == [], (
        f"{name} touched {len(on_the_event_loop.calls)} files on the event loop, "
        f"the first of them: {on_the_event_loop.calls[:5]}"
    )


async def test_the_event_loop_keeps_running_while_the_wiki_is_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application = _application(tmp_path)
    from bundlewalker.okf.snapshot import Snapshot

    count_types = Snapshot.count_types

    def slow_scan(snapshot: Snapshot) -> tuple[dict[str, int], int]:
        time.sleep(0.3)
        return count_types(snapshot)

    monkeypatch.setattr(Snapshot, "count_types", slow_scan)
    beats = 0

    async def heartbeat() -> None:
        nonlocal beats
        while True:
            await asyncio.sleep(0.01)
            beats += 1

    task = asyncio.create_task(heartbeat())
    try:
        status = await application.status()
    finally:
        task.cancel()

    assert status.concept_counts == {"Synthesis": 1, "Topic": 1}
    # About thirty beats fit into the scan. A loaded machine fits fewer, a blocked loop none.
    assert beats >= 5


async def test_the_event_loop_keeps_running_while_another_process_has_the_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application = _application(tmp_path)
    # A workspace with a review coordinates every read with other processes.
    await _pending_review_id(application)
    monkeypatch.setattr(coordination, "LOCK_WAIT_SECONDS", 0.3)
    beats = 0

    async def heartbeat() -> None:
        nonlocal beats
        while True:
            await asyncio.sleep(0.01)
            beats += 1

    task = asyncio.create_task(heartbeat())
    try:
        with (
            workspace_held_elsewhere(application.workspace.root),
            pytest.raises(ApplicationError) as raised,
        ):
            await application.status()
    finally:
        task.cancel()

    assert raised.value.code is ApplicationErrorCode.WORKSPACE_BUSY
    assert raised.value.retryable is True
    assert raised.value.safe_message == "workspace is busy; try again"
    # The wait for the other process is on a worker thread, so the loop went on beating.
    assert beats >= 5
    assert (await application.status()).pending_review is not None


async def test_work_for_one_workspace_still_runs_one_piece_at_a_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    application = _application(tmp_path)
    scan_readable = OkfRepository.scan_readable
    guard = threading.Lock()
    running = 0
    most_at_once = 0

    def observed_scan(repository: OkfRepository) -> ReadableBundle:
        nonlocal running, most_at_once
        with guard:
            running += 1
            most_at_once = max(most_at_once, running)
        try:
            time.sleep(0.05)
            return scan_readable(repository)
        finally:
            with guard:
                running -= 1

    monkeypatch.setattr(OkfRepository, "scan_readable", observed_scan)

    await asyncio.gather(
        application.status(),
        application.search_concepts("agents"),
        application.list_concepts(),
    )

    assert most_at_once == 1
