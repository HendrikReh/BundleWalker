# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import asyncio
import threading
from pathlib import Path

import pytest

from bundlewalker.agents.common import AgentDependencies, AgentModel
from bundlewalker.application import ApplicationDependencies, WorkspaceApplication
from bundlewalker.coordination import off_event_loop
from bundlewalker.domain import Citation, CitedAnswer
from bundlewalker.transactions import journal
from tests.reviews import prepare_ingestion, workspace_with_agents


async def test_queue_is_per_workspace_and_cancelled_provider_never_runs(tmp_path: Path) -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    async def runner(
        model: AgentModel, deps: AgentDependencies, question: str
    ) -> tuple[CitedAnswer, frozenset[str]]:
        calls.append(question)
        if question == "first":
            entered.set()
            await release.wait()
        deps.read_ids.add("topics/agents")
        return CitedAnswer(
            title="Agents",
            body="Agents use tools [1].",
            citations=[Citation(number=1, concept_id="topics/agents")],
        ), frozenset(deps.read_ids)

    deps = ApplicationDependencies(query_runner=runner)
    app = WorkspaceApplication(workspace_with_agents(tmp_path / "one"), deps)
    same = WorkspaceApplication(app.workspace, deps)
    other = WorkspaceApplication(workspace_with_agents(tmp_path / "two"), deps)
    first = asyncio.create_task(app.ask("first", explicit_model="test"))
    await asyncio.wait_for(entered.wait(), 10)
    queued = asyncio.create_task(same.ask("cancel", explicit_model="test"))
    try:
        assert (await same.read_concept("topics/agents")).title == "Agents"
        await asyncio.wait_for(other.ask("other", explicit_model="test"), 10)
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued
    finally:
        release.set()
        await first
    await same.ask("next", explicit_model="test")
    assert calls == ["first", "other", "next"]


async def test_cancelled_worker_stops_before_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = workspace_with_agents(tmp_path / "one")
    gate = threading.Event()
    resume = threading.Event()
    original = journal.write_manifest

    def pause(path: Path, manifest: journal.Manifest) -> None:
        original(path, manifest)
        gate.set()
        assert resume.wait(10)

    monkeypatch.setattr(journal, "write_manifest", pause)
    task = asyncio.create_task(off_event_loop(ws, lambda: prepare_ingestion(ws)))
    try:
        assert await asyncio.to_thread(gate.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        resume.set()
    await off_event_loop(ws, lambda: None)
    assert not list(ws.root.rglob("staging-*"))
    assert await WorkspaceApplication(ws).get_pending_review() is None
    assert not list(ws.raw_dir.iterdir())


async def test_single_page_read_does_not_queue_behind_a_scan(tmp_path: Path) -> None:
    ws = workspace_with_agents(tmp_path / "one")
    gate = threading.Event()
    resume = threading.Event()

    def blocked() -> None:
        gate.set()
        assert resume.wait(10)

    task = asyncio.create_task(off_event_loop(ws, blocked))
    try:
        assert await asyncio.to_thread(gate.wait, 10)
        page = await asyncio.wait_for(WorkspaceApplication(ws).read_concept("topics/agents"), 2)
        assert page.title == "Agents"
    finally:
        resume.set()
        await task


def test_waiting_readers_leave_executor_capacity_for_other_workspaces(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    ws = workspace_with_agents(tmp_path / "busy")
    other = workspace_with_agents(tmp_path / "free")
    resume = threading.Event()
    entered = threading.Event()

    def hold() -> None:
        entered.set()
        assert resume.wait(10)

    async def exercise() -> None:
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=2))
        active = asyncio.create_task(off_event_loop(ws, hold))
        assert await asyncio.to_thread(entered.wait, 10)
        queued = [asyncio.create_task(off_event_loop(ws, lambda: None)) for _ in range(5)]
        try:
            await asyncio.sleep(0)
            assert await asyncio.wait_for(off_event_loop(other, lambda: True), 2)
        finally:
            resume.set()
            await asyncio.gather(active, *queued)

    asyncio.run(exercise())


async def test_cancellation_after_acceptance_finishes_or_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = workspace_with_agents(tmp_path / "one")
    staged = prepare_ingestion(ws)
    app = WorkspaceApplication(ws)
    accepted = threading.Event()
    resume = threading.Event()
    original = journal.write_manifest

    def pause(path: Path, manifest: journal.Manifest) -> None:
        original(path, manifest)
        if manifest.phase == "accepted":
            accepted.set()
            assert resume.wait(10)

    monkeypatch.setattr(journal, "write_manifest", pause)
    task = asyncio.create_task(app.apply_review(staged.transaction_id))
    try:
        assert await asyncio.to_thread(accepted.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        resume.set()
    assert await app.get_pending_review() is None
    assert len(list(ws.raw_dir.iterdir())) == 1
    sources = ws.wiki_dir / "sources"
    assert len([p for p in sources.glob("*.md") if p.name != "index.md"]) == 1


async def test_cross_search_waits_and_cancels_before_other_selections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.application import exchange
    from bundlewalker.application.bookmarks import WorkspaceManager
    from bundlewalker.cancellation import checkpoint
    from bundlewalker.coordination import expensive_operation
    from bundlewalker.workspace import Workspace

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    manager = WorkspaceManager()
    first = workspace_with_agents(tmp_path / "one")
    second = workspace_with_agents(tmp_path / "two")
    ids = [manager.add(ws.root).id for ws in (first, second)]
    entered = threading.Event()
    release = threading.Event()
    stopped = threading.Event()
    seen: list[str] = []

    def matches(ws: Workspace, key: str, term: str) -> tuple[list[exchange.Hit], bool]:
        seen.append(key)
        entered.set()
        try:
            assert release.wait(5)
            checkpoint()
            seen.append("continued")
            return [], False
        finally:
            stopped.set()

    monkeypatch.setattr(exchange, "_matches", matches)
    try:
        async with expensive_operation(first):
            task = asyncio.create_task(exchange.search(manager, ids, "Agents"))
            assert not await asyncio.to_thread(entered.wait, 0.2)
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    assert await asyncio.to_thread(stopped.wait, 5)
    assert seen == [ids[0]]


@pytest.mark.parametrize("reader", [True, False])
async def test_queued_call_keeps_initial_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reader: bool
) -> None:
    from collections.abc import Callable
    from datetime import datetime
    from unittest.mock import patch

    from bundlewalker.application import agent_access, execution, reviews
    from bundlewalker.workspace import AgentPolicy, Workspace

    first = workspace_with_agents(tmp_path / "first")
    second = workspace_with_agents(tmp_path / "second")
    deps = ApplicationDependencies()
    app = WorkspaceApplication(first, deps)

    def unexpected_clock() -> datetime:
        raise AssertionError("clock changed after entering the queue")

    async def dispatch[T](ws: Workspace, work: Callable[[], T]) -> T:
        assert ws == first
        app.workspace = second
        app.dependencies = ApplicationDependencies(clock=unexpected_clock)
        return work()

    if reader:
        monkeypatch.setattr(agent_access, "off_event_loop", dispatch)
        await agent_access.AgentReader(app, AgentPolicy()).read("topics/agents")
    else:
        monkeypatch.setattr(execution, "off_event_loop", dispatch)
        with patch.object(reviews, "summary", return_value=None) as summary:
            await app.pending_summary()
            summary.assert_called_once_with(first, deps.clock)
