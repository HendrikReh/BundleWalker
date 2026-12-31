# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import os
import shutil
from pathlib import Path

import pytest

from bundlewalker.application import ApplicationError, ApplicationErrorCode, WorkspaceApplication
from bundlewalker.okf.repository import OkfRepository, ReadableBundle
from tests.reviews import workspace_with_agents


@pytest.mark.parametrize("change", ["overwrite", "replace", "add", "delete", "rename", "swap"])
async def test_overlapping_edits_require_retry(
    tmp_path: Path, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = workspace_with_agents(tmp_path / "workspace")
    root = ws.wiki_dir
    page = root / "topics/agents.md"
    original = OkfRepository.scan_readable

    def scan(repo: OkfRepository) -> ReadableBundle:
        result = original(repo)
        old = page.stat()
        if change == "swap":
            root.rename(tmp_path / "old")
            shutil.copytree(tmp_path / "old", root)
        if change == "replace":
            page.unlink()
        if change == "add":
            page.with_name("new.md").write_bytes(page.read_bytes())
        elif change == "delete":
            page.unlink()
        elif change == "rename":
            page.rename(page.with_name("other.md"))
        else:
            page.write_bytes(saved.replace(b"Agents", b"Actors"))
            os.utime(page, ns=(old.st_atime_ns, old.st_mtime_ns))
        return result

    saved = page.read_bytes()
    monkeypatch.setattr(OkfRepository, "scan_readable", scan)
    with pytest.raises(ApplicationError) as failure:
        await WorkspaceApplication(ws).search_concepts("agents")
    assert failure.value.code == ApplicationErrorCode.WORKSPACE_BUSY
    assert failure.value.retryable and str(tmp_path) not in failure.value.safe_message


async def test_read_never_pairs_old_digest_with_new_markdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = workspace_with_agents(tmp_path / "workspace")
    page = ws.wiki_dir / "topics/agents.md"
    original = OkfRepository.find_readable

    def edited(repo: OkfRepository, key: str):
        result = original(repo, key)
        page.write_text(page.read_text().replace("Agents", "Actors"))
        return result

    monkeypatch.setattr(OkfRepository, "find_readable", edited)
    with pytest.raises(ApplicationError) as failure:
        await WorkspaceApplication(ws).read_concept("topics/agents")
    assert failure.value.retryable


async def test_one_decision_per_agent_hit_and_no_cross_request_trust(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    from bundlewalker.application import ApplicationDependencies
    from bundlewalker.application.agent_access import AgentReader
    from bundlewalker.evidence import EvidenceView
    from bundlewalker.workspace import AgentPolicy

    instant = datetime(2026, 1, 1, tzinfo=UTC)
    policy = AgentPolicy(
        require_human_verification=False, allow_unverified=True, require_source_evidence=False
    )
    calls: list[str] = []
    original = EvidenceView.check

    def counted(self: EvidenceView, key: str, *args: object, **kwargs: object):
        calls.append(key)
        return original(self, key, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(EvidenceView, "check", counted)
    readers: list[AgentReader] = []
    for name in ("left", "right"):
        ws = workspace_with_agents(tmp_path / name)
        page = ws.wiki_dir / "topics/agents.md"
        page.write_text(page.read_text().replace("---\n", "---\nstale_after: 2027-01-01\n", 1))
        readers.append(
            AgentReader(
                WorkspaceApplication(ws, ApplicationDependencies(clock=lambda: instant)), policy
            )
        )

    async def lookup(reader: AgentReader) -> str:
        return (
            await reader.search("agents", None, 1, current_only=True, verified_only=False)
        ).status

    assert await lookup(readers[0]) == "ok"
    assert calls == ["topics/agents"]
    page.write_text(page.read_text().replace("2027", "2025"))
    assert await lookup(readers[1]) == "insufficient_evidence"
    assert await lookup(readers[0]) == "ok"
    instant = datetime(2028, 1, 1, tzinfo=UTC)
    assert await lookup(readers[0]) == "insufficient_evidence"


async def test_warm_search_reuses_fields_but_reads_selected_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.okf.cache import uncached
    from tests.concepts import write_concept

    ws = workspace_with_agents(tmp_path / "workspace")
    app = WorkspaceApplication(ws)
    write_concept(ws.wiki_dir, "topics/extra", title="Straße", description="Other")
    page = ws.wiki_dir / "topics/agents.md"
    extra = ws.wiki_dir / "topics/extra.md"
    scans = 0
    reads: list[Path] = []
    original = OkfRepository.scan_readable
    read = Path.read_bytes

    def counted(repo: OkfRepository) -> ReadableBundle:
        nonlocal scans
        scans += 1
        return original(repo)

    def opened(path: Path) -> bytes:
        if path in (page, extra):
            reads.append(path)
        return read(path)

    monkeypatch.setattr(OkfRepository, "scan_readable", counted)
    monkeypatch.setattr(Path, "read_bytes", opened)
    await app.search_concepts("agents")
    reads.clear()
    matches = await app.search_concepts("STRASSE")
    assert [item.concept_id for item in matches.items] == ["topics/extra"]
    assert reads == [extra] and scans == 1
    old = page.stat()
    page.write_bytes(read(page).replace(b"Agents", b"Actors"))
    os.utime(page, ns=(old.st_atime_ns, old.st_mtime_ns))
    edited = await app.search_concepts("actors")
    assert [item.title for item in edited.items] == ["Actors"]
    assert scans == 1
    with uncached():
        assert await app.search_concepts("actors") == edited
    assert scans == 2

    extra.rename(ws.wiki_dir / "topics/renamed.md")
    assert (await app.search_concepts("STRASSE")).items[0].concept_id == "topics/renamed"
    shutil.copytree(ws.wiki_dir, tmp_path / "replacement")
    ws.wiki_dir.rename(tmp_path / "old")
    (tmp_path / "replacement").rename(ws.wiki_dir)
    page.unlink()
    assert not (await app.search_concepts("actors")).items


async def test_point_evidence_reads_only_requested_graph_and_matches_full_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    from bundlewalker.application import ApplicationDependencies
    from bundlewalker.application.agent_access import AgentReader
    from bundlewalker.workspace import AgentPolicy, initialize_workspace
    from tests.interfaces.test_agent_access import reference, topic

    ws = initialize_workspace(tmp_path / "workspace")
    topic(ws, "unrelated", reviewed=False)
    leaf = topic(ws, "leaf", reviewed=False)
    topic(ws, "root", body=reference("leaf"), reviewed=False)
    app = WorkspaceApplication(
        ws, ApplicationDependencies(clock=lambda: datetime(2026, 1, 1, tzinfo=UTC))
    )
    reader = AgentReader(
        app,
        AgentPolicy(
            require_human_verification=False, allow_unverified=True, require_source_evidence=False
        ),
    )
    expected = await reader.evidence(["topics/root"])
    assert expected.status == "ok"

    opened: set[str] = set()
    original = Path.read_bytes

    def track(path: Path) -> bytes:
        opened.add(path.name)
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", track)
    actual = await reader.read("topics/root")
    assert actual.items == expected.items and actual.markdown
    assert "unrelated.md" not in opened
    assert {"root.md", "leaf.md"} <= opened
    leaf.write_text(leaf.read_text().replace("2099", "2020"))
    assert (await reader.read("topics/root")).reasons == ("stale",)
    leaf.write_text("ordinary markdown")
    missing = await reader.read("topics/root")
    assert (
        missing.reasons
        == (await reader.evidence(["topics/root"])).reasons
        == ("unresolved_citation",)
    )
    assert missing.markdown is None


async def test_two_roots_match_direct_search_after_eviction_edits_and_swaps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.okf import cache

    budget = 1 << 20
    monkeypatch.setattr(cache, "_shared", cache.BoundedCache[tuple[object, object], object](budget))
    pressure = cache.DerivedCache[str, str]()
    left = workspace_with_agents(tmp_path / "left")
    right = workspace_with_agents(tmp_path / "right")
    page = left.wiki_dir / "topics/agents.md"
    original = page.read_bytes()

    async def compare(expected: str) -> None:
        for workspace, title in ((left, expected), (right, "Agents")):
            app = WorkspaceApplication(workspace)
            with cache.uncached():
                direct = await app.search_concepts("agents")
            assert [item.title for item in direct.items] == [title]
            assert await app.search_concepts("agents") == direct
            assert await app.search_concepts("agents") == direct
        # A single other entry evicts both roots under the same process budget.
        pressure.put("large", "value", budget - 128)
        assert cache.derived_bytes() == budget
        for workspace, title in ((left, expected), (right, "Agents")):
            result = await WorkspaceApplication(workspace).search_concepts("agents")
            assert [item.title for item in result.items] == [title]

    await compare("Agents")
    page.write_bytes(original.replace(b"Agents", b"Actors"))
    await compare("Actors")
    replacement = tmp_path / "replacement"
    shutil.copytree(left.wiki_dir, replacement)
    (replacement / "topics/agents.md").write_bytes(original.replace(b"Agents", b"Robots"))
    left.wiki_dir.rename(tmp_path / "retired")
    replacement.rename(left.wiki_dir)
    await compare("Robots")


async def test_two_workspaces_share_only_the_cache_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.okf import cache

    budget = 32 * 1024
    monkeypatch.setattr(cache, "_shared", cache.BoundedCache[tuple[object, object], object](budget))
    apps: list[tuple[str, WorkspaceApplication]] = []
    for name in ("alpha", "beta"):
        ws = workspace_with_agents(tmp_path / name)
        for i in range(12):
            (ws.wiki_dir / f"note-{i}.md").write_text(
                f"---\ntype: Topic\ntitle: {name} {i}\n---\n{name} content\n"
            )
        apps.append((name, WorkspaceApplication(ws)))

    for name, application in apps * 2:
        results = await application.search_concepts("content")
        assert results.items and all(item.title.startswith(name) for item in results.items)
        assert 0 < cache.derived_bytes() <= budget
        assert cache.derived_limit() == budget
        with cache.uncached():
            assert await application.search_concepts("content") == results


async def test_status_reuses_only_unchanged_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import patch

    from bundlewalker.okf.cache import uncached
    from bundlewalker.okf.snapshot import Snapshot

    ws = workspace_with_agents(tmp_path / "workspace")
    app = WorkspaceApplication(ws)
    page = ws.wiki_dir / "topics/agents.md"
    calls = 0
    original = Snapshot.count_types

    def scan(snapshot: Snapshot) -> tuple[dict[str, int], int]:
        nonlocal calls
        calls += 1
        return original(snapshot)

    monkeypatch.setattr(Snapshot, "count_types", scan)
    with patch("bundlewalker.application.reviews.summary", return_value=None) as summary:
        first = await app.status()
        assert first.concept_counts["Topic"] >= 1
        first.concept_counts.clear()
        assert (await app.status()).concept_counts["Topic"] >= 1
        assert calls == 1 and summary.call_count == 2
    old = page.stat()
    page.write_bytes(page.read_bytes().replace(b"Topic", b"Guide"))
    os.utime(page, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert (await app.status()).concept_counts["Guide"] == 1
    assert calls == 2
    with uncached():
        assert (await app.status()).concept_counts["Guide"] == 1
    assert calls == 3
    page.write_text("---\ntype: [\n---\n")
    assert (await app.status()).invalid_documents == 1
    page.unlink()
    assert (await app.status()).invalid_documents == 0
    assert "Guide" not in (await app.status()).concept_counts


async def test_cold_counts_validate_pages_without_materializing_the_wiki(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.okf.cache import derived_limit, uncached

    if not derived_limit():
        pytest.skip("the disabled cache uses full discovery")
    ws = workspace_with_agents(tmp_path / "workspace")
    app = WorkspaceApplication(ws)
    root = ws.wiki_dir
    (root / "plain.md").write_text("Notes without a type")
    (root / "custom.md").write_text("---\ntype: Extension\ncustom: 1\n---\nText")
    (root / "bad.md").write_bytes(b"---\ntype: Topic\n---\n\xff")
    (root / "bad-time.md").write_text("---\ntype: Topic\ntimestamp: nope\n---\n")
    with uncached():
        expected = await app.status()

    def unexpected(repo: OkfRepository) -> ReadableBundle:
        pytest.fail("counts should not retain all documents")

    monkeypatch.setattr(OkfRepository, "scan_readable", unexpected)
    got = await app.status()
    assert got == expected and got.invalid_documents == 2
    assert got.concept_counts["Extension"] == 1


async def test_missing_originals_directory_remains_browsable(tmp_path: Path) -> None:
    from bundlewalker.application.managed import Selection
    from bundlewalker.workspace import discover_workspace

    ws = workspace_with_agents(tmp_path / "workspace")
    from bundlewalker.application.managed import ExpiredCursor
    from tests.interfaces.test_agent_access import topic
    from tests.interfaces.web.test_maintenance import accept_source

    topic(ws, "other", reviewed=False)
    raw, _ = accept_source(ws.root, b"original\n")
    raw.unlink()
    ws.raw_dir.rmdir()
    app = WorkspaceApplication(discover_workspace(ws.root))
    assert (await app.library(Selection(), 100, None)).items
    assert "SOURCE001" in {f.code for f in (await app.health(None)).lint.findings}
    selection = Selection(current_only=True)
    page = await app.library(selection, 1, None)
    assert page.next_cursor
    ws.raw_dir.mkdir()
    with pytest.raises(ExpiredCursor):
        await app.library(selection, 1, page.next_cursor)
    raw.write_bytes(b"original\n")
    assert "SOURCE001" not in {f.code for f in (await app.health(None)).lint.findings}
    raw.unlink()
    ws.raw_dir.rmdir()
    ws.raw_dir.symlink_to(ws.wiki_dir, target_is_directory=True)
    with pytest.raises(ApplicationError):
        await app.health(None)


async def test_relationships_recheck_originals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.interfaces.web.test_maintenance import accept_source

    ws = workspace_with_agents(tmp_path / "knowledge")
    raw, page = accept_source(ws.root, b"one")
    first = raw.with_name("first.txt")
    raw.rename(first)
    page.with_name("first.md").write_text(page.read_text().replace("old.txt", "first.txt"))
    raw, _ = accept_source(ws.root, b"two")
    (ws.wiki_dir / "topics/agents.md").write_text(
        "---\ntype: Topic\ntitle: Agents\nsources:\n"
        "  - {id: first, resource: /sources/first.md, "
        "x-bundlewalker-raw-lines: {start: 1, end: 1}}\n"
        "  - {id: old, resource: /sources/old.md, "
        "x-bundlewalker-raw-lines: {start: 1, end: 1}}\n---\n"
        "Claim [^first] [^old].\n\n"
        "[^first]: One\n"
        "[^old]: Two\n"
    )
    app = WorkspaceApplication(ws)
    result = await app.relationships("topics/agents")
    assert len([item for item in result.items if item.end == 1]) == 2
    original = Path.read_bytes
    changed = False

    def replace_one(path: Path) -> bytes:
        nonlocal changed
        data = original(path)
        if path in (first, raw) and not changed:
            path.write_bytes(b"changed")
            changed = True
        return data

    monkeypatch.setattr(Path, "read_bytes", replace_one)
    with pytest.raises(ApplicationError) as err:
        await app.relationships("topics/agents")
    assert changed and err.value.code == ApplicationErrorCode.WORKSPACE_BUSY


def test_library_and_counts_share_only_identical_revision_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    from bundlewalker.application import managed
    from bundlewalker.okf import cache
    from bundlewalker.okf.snapshot import Revisions

    # A09 runs with the process cache disabled. Isolate both modes here.
    monkeypatch.setattr(
        cache, "_shared", cache.BoundedCache[tuple[object, object], object](1 << 20)
    )

    ws = workspace_with_agents(tmp_path / "workspace")
    tree: Revisions = {str(i): (1, 2, 3, 4, 5, i) for i in range(200)}
    sort = Mock(wraps=sorted)
    monkeypatch.setattr(managed, "sorted", sort, raising=False)
    initial = managed.revision_scope(ws, "library", tree)
    count = sort.call_count
    assert managed.revision_scope(ws, "counts", dict(reversed(tree.items()))) != initial
    assert count == 1
    assert sort.call_count == count
    tree["7"] = (1, 2, 3, 4, 6, 7)
    updated = managed.revision_scope(ws, "library", tree)
    assert updated != initial
    assert sort.call_count == count + 1
    with cache.uncached():
        assert updated == managed.revision_scope(ws, "library", tree)
        assert sort.call_count == count + 2


@pytest.mark.parametrize("stage", ["digest", "publish", "filter", "upkeep", "ranked"])
def test_library_cancels_long_batches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    import asyncio
    import threading
    from datetime import UTC, datetime

    from bundlewalker.application import managed
    from bundlewalker.cancellation import stop_requested
    from bundlewalker.domain import OkfDocument
    from bundlewalker.okf import cache
    from bundlewalker.okf.snapshot import read_snapshot

    monkeypatch.setattr(
        cache, "_shared", cache.BoundedCache[tuple[object, object], object](1 << 20)
    )
    ws = workspace_with_agents(tmp_path / "workspace")
    for i in range(150):
        (ws.wiki_dir / f"topics/test{i}.md").write_text(
            "---\ntype: Topic\ntitle: Page\n---\nBody\n"
        )
    event = threading.Event()
    calls = 0
    original = managed.document_signals

    def inspect(doc: OkfDocument, *, now: datetime):
        nonlocal calls
        calls += 1
        event.set()
        return original(doc, now=now)

    with read_snapshot(OkfRepository(ws.wiki_dir), datetime.now(UTC), readable=True) as snapshot:
        if stage in ("digest", "publish"):
            total = len(snapshot.revisions)

            def encode(entry: object) -> str:
                nonlocal calls
                result = repr(entry)
                if isinstance(entry, tuple) and isinstance(entry[0], str):
                    calls += 1
                    if calls == (1 if stage == "digest" else total):
                        event.set()
                return result

            monkeypatch.setattr(managed, "repr", encode, raising=False)
        else:
            monkeypatch.setattr(managed, "document_signals", inspect)
        before = cache.derived_bytes()
        token = stop_requested.set(event)
        try:
            with pytest.raises(asyncio.CancelledError):
                managed.library(
                    ws,
                    snapshot,
                    managed.Selection(
                        query="Page" if stage == "ranked" else "",
                        status="draft",
                        show="draft" if stage == "upkeep" else "",
                    ),
                    100,
                    None,
                )
        finally:
            stop_requested.reset(token)
        assert event.is_set()
        if stage != "publish":
            assert 0 < calls <= 64
        if stage in ("digest", "publish"):
            assert cache.derived_bytes() == before


@pytest.mark.parametrize("walk", ["ignored", "snapshot", "discovery"])
def test_inventory_checks_skipped_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, walk: str
) -> None:
    import asyncio
    import threading

    from bundlewalker.cancellation import stop_requested
    from bundlewalker.okf import snapshot

    signal = threading.Event()
    visits = 0

    if walk == "ignored":
        for i in range(160):
            (tmp_path / f"._{i}.md").touch()

        def ignored(name: str) -> bool:
            nonlocal visits
            visits += 1
            signal.set()
            return True

        monkeypatch.setattr(snapshot, "belongs_to_another_program", ignored)
    else:
        for i in range(160):
            (tmp_path / str(i)).mkdir()
        scan = os.scandir

        def opened(path: str):
            nonlocal visits
            if Path(path).parent == tmp_path:
                visits += 1
                signal.set()
            return scan(path)

        monkeypatch.setattr(os, "scandir", opened)

    token = stop_requested.set(signal)
    try:
        with pytest.raises(asyncio.CancelledError):
            if walk == "discovery":
                OkfRepository(tmp_path).scan_readable()
            else:
                with snapshot.consistent_tree(tmp_path):
                    pytest.fail("cancelled inventory reached the reader")
    finally:
        stop_requested.reset(token)
    assert 0 < visits <= 128


@pytest.mark.parametrize("step", ["lookup", "inventory", "documents"])
def test_snapshot_preparation_observes_cancellation(
    tmp_path: Path, step: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import threading
    from contextlib import nullcontext
    from datetime import UTC, datetime
    from unittest.mock import Mock

    from bundlewalker.cancellation import stop_requested
    from bundlewalker.okf import snapshot

    if step == "documents":
        ws = workspace_with_agents(tmp_path / "workspace")
        docs = OkfRepository(ws.wiki_dir).scan()
    else:
        docs = {}
    stamp = snapshot.file_stamp(Path(__file__).stat())
    revisions: snapshot.Revisions = {f"{i}.md": stamp for i in range(160)}
    if step == "documents":
        revisions.clear()
    view = snapshot.Snapshot(tmp_path, datetime.now(UTC), docs, (), revisions)
    event = threading.Event()
    event.set()
    token = stop_requested.set(event)
    try:
        with pytest.raises(asyncio.CancelledError):
            if step == "lookup":
                monkeypatch.setattr(
                    snapshot, "consistent_tree", Mock(return_value=nullcontext(revisions))
                )
                with snapshot.read_snapshot(
                    OkfRepository(tmp_path), view.now, readable=True, point=True
                ):
                    pytest.fail("cancelled lookup reached the reader")
            else:
                view.inventory()
    finally:
        stop_requested.reset(token)
