# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from bundlewalker.agents.common import AgentDependencies, AgentModel
from bundlewalker.application import WorkspaceApplication
from bundlewalker.application.errors import ApplicationError
from bundlewalker.application.facade import ApplicationDependencies
from bundlewalker.application.maintenance import Maintenance
from bundlewalker.domain import Citation, CitedAnswer
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import commit, recover_transactions
from bundlewalker.workspace import Workspace, initialize_workspace
from tests.interfaces.test_agent_access import reference, topic

NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("phase", ["pending", "during_apply", "accepted"])
async def test_expiry_only_gates_pending_decisions(
    tmp_path: Path, phase: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    topic(ws, "note", "stale_after: 2026-01-02\n", reviewed=False)
    regenerate_indexes(ws.wiki_dir)
    now = NOW
    calls = 0

    async def runner(
        model: AgentModel, dependencies: AgentDependencies, question: str
    ) -> tuple[CitedAnswer, frozenset[str]]:
        nonlocal calls
        calls += 1
        dependencies.read_ids.add("topics/note")
        return CitedAnswer(
            title="Decision",
            body="Claim [1].",
            citations=[Citation(number=1, concept_id="topics/note")],
        ), frozenset(dependencies.read_ids)

    app = WorkspaceApplication(ws, ApplicationDependencies(clock=lambda: now, query_runner=runner))
    prepared = await app.prepare_synthesis("Why?", explicit_model="test:model", current_only=True)
    identity = prepared.review.review_id
    target = ws.wiki_dir / "syntheses/decision.md"
    if phase == "during_apply":
        carry_over = commit.other_programs.carry_over

        def expire(workspace: Workspace, prospective: Path) -> None:
            nonlocal now
            carry_over(workspace, prospective)
            now += timedelta(days=1)

        with monkeypatch.context() as patch:
            patch.setattr(commit.other_programs, "carry_over", expire)
            with pytest.raises(ApplicationError):
                await app.apply_review(identity)
        assert now > NOW
    if phase == "accepted":

        def interrupt(*args: object) -> None:
            raise RuntimeError("interrupted")

        with monkeypatch.context() as patch:
            patch.setattr(commit, "resume_accepted_commit_locked", interrupt)
            with pytest.raises(RuntimeError, match="interrupted"):
                await app.apply_review(identity)
    now += timedelta(days=1)
    if phase == "accepted":
        recover_transactions(ws)
        assert target.is_file()
    else:
        pending = await app.get_pending_review()
        assert pending and pending.status == "stale"
        with pytest.raises(ApplicationError):
            await app.apply_review(identity)
        await app.discard_review(identity)
        assert not target.exists()
    assert calls == 1 and await app.get_pending_review() is None


async def test_material_dependency_and_reverification(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    leaf = topic(ws, "leaf", reviewed=False)
    topic(ws, "middle", body=reference("leaf"), reviewed=False)
    topic(ws, "root", body=reference("middle"), reviewed=False)
    regenerate_indexes(ws.wiki_dir)
    app = WorkspaceApplication(ws)

    async def check(key: str) -> None:
        doc = OkfRepository(ws.wiki_dir).get(key)
        review = await app.prepare_revision(
            Maintenance(id=key, digest=doc.digest, action="verify", actor="alice")
        )
        assert review.kind == "verify"
        assert "x-bundlewalker-evidence-v1-sha256" in review.diff
        await app.apply_review(review.review_id)

    for name in ("leaf", "middle", "root", "leaf"):
        await check("topics/" + name)
    assert (await app.evidence(("topics/root",))).items[0].support == "matched"
    leaf.write_text(leaf.read_text().replace("30 days", "60 days"))
    info = (await app.evidence(("topics/root",))).items[0]
    assert info.support == "changed" and info.trust == "human-reviewed"


@pytest.mark.parametrize("event", ["deadline", "edit", "staging", "copy"])
async def test_current_model_read_rejects_late_evidence_drift(
    tmp_path: Path, event: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    from bundlewalker.agents.tools import list_concepts, read_concept, search_concepts

    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    leaf = topic(ws, "base", "stale_after: 2026-01-02\n", reviewed=False)
    topic(ws, "linked", body=reference("base"), reviewed=False)
    regenerate_indexes(ws.wiki_dir)
    now = NOW
    called = 0
    observed: list[bool] = []
    if event == "copy":
        copy = commit.disk.copy_tree_materialized

        def copy_during_edit(source: Path, destination: Path) -> tuple[commit.disk.Link, ...]:
            if source != ws.wiki_dir:
                return copy(source, destination)
            before = leaf.read_bytes()
            try:
                leaf.write_bytes(before.replace(b"30 days", b"60 days"))
                links = copy(source, destination)
                observed.append(b"60 days" in (destination / "topics/base.md").read_bytes())
                return links
            finally:
                leaf.write_bytes(before)

        monkeypatch.setattr(commit.disk, "copy_tree_materialized", copy_during_edit)
    elif event == "staging":
        from bundlewalker.transactions import journal

        write = journal.write_manifest

        def change(directory: Path, manifest: journal.Manifest) -> None:
            write(directory, manifest)
            leaf.write_text(leaf.read_text().replace("30 days", "60 days"))

        monkeypatch.setattr(journal, "write_manifest", change)

    async def runner(
        model: AgentModel, dependencies: AgentDependencies, question: str
    ) -> tuple[CitedAnswer, frozenset[str]]:
        nonlocal now, called
        called += 1
        ctx = RunContext(deps=dependencies, model=TestModel(), usage=RunUsage())
        assert "digest" in read_concept(ctx, "topics/linked")
        if event == "deadline":
            now += timedelta(days=1)
            observed.extend(
                [
                    search_concepts(ctx, "linked") == [],
                    list_concepts(ctx, "topics") == [],
                    "error" in read_concept(ctx, "topics/linked"),
                ]
            )
        elif event == "edit":
            leaf.write_text(leaf.read_text().replace("30 days", "60 days"))
        return CitedAnswer(
            title="Decision",
            body="Claim [1].",
            citations=[Citation(number=1, concept_id="topics/linked")],
        ), frozenset(dependencies.read_ids)

    app = WorkspaceApplication(ws, ApplicationDependencies(clock=lambda: now, query_runner=runner))
    with pytest.raises(ApplicationError):
        await app.prepare_synthesis("Why?", explicit_model="test:model", current_only=True)
    if event == "copy":
        assert observed == [True]
    assert all(observed)
    assert called == 1 and await app.get_pending_review() is None


async def test_verify_binds_the_copied_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.changes import ChangeValidationContext
    from bundlewalker.domain import ChangeSet
    from bundlewalker.transactions import prepare

    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    leaf = topic(ws, "leaf", reviewed=False)
    topic(ws, "root", body=reference("leaf"), reviewed=False)
    regenerate_indexes(ws.wiki_dir)
    app = WorkspaceApplication(ws)
    key = "topics/root"
    doc = OkfRepository(ws.wiki_dir).get(key)
    build = prepare.build_prospective_wiki

    def overlap(
        workspace: Workspace,
        changes: ChangeSet,
        context: ChangeValidationContext,
        destination: Path,
        instant: datetime,
    ) -> None:
        before = leaf.read_bytes()
        try:
            leaf.write_bytes(before.replace(b"30 days", b"60 days"))
            build(workspace, changes, context, destination, instant)
        finally:
            leaf.write_bytes(before)

    monkeypatch.setattr(prepare, "build_prospective_wiki", overlap)
    review = await app.prepare_revision(
        Maintenance(id=key, digest=doc.digest, action="verify", actor="alice")
    )
    await app.apply_review(review.review_id)
    assert (await app.evidence((key,))).items[0].support == "matched"


@pytest.mark.parametrize("at_acceptance", [False, True])
async def test_lost_original_blocks_pending_synthesis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, at_acceptance: bool
) -> None:
    from tests.interfaces.web.test_maintenance import accept_source

    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    raw, _ = accept_source(ws.root, b"original\n")
    regenerate_indexes(ws.wiki_dir)

    async def runner(
        model: AgentModel, dependencies: AgentDependencies, question: str
    ) -> tuple[CitedAnswer, frozenset[str]]:
        dependencies.read_ids.add("sources/old")
        return CitedAnswer(
            title="Decision",
            body="Claim [1].",
            citations=[Citation(number=1, concept_id="sources/old")],
        ), frozenset(dependencies.read_ids)

    app = WorkspaceApplication(ws, ApplicationDependencies(clock=lambda: NOW, query_runner=runner))
    prepared = await app.prepare_synthesis("Why?", explicit_model="test:model", current_only=True)
    identity = prepared.review.review_id
    if at_acceptance:
        from collections.abc import Generator
        from contextlib import contextmanager

        from bundlewalker.okf import snapshot
        from bundlewalker.transactions import reviews

        carry = commit.other_programs.carry_over

        @contextmanager
        def close_wiki(root: Path) -> Generator[snapshot.Revisions]:
            with snapshot.consistent_tree(root) as revisions:
                yield revisions
                raw.write_bytes(b"changed")
                monkeypatch.setattr(reviews, "consistent_tree", snapshot.consistent_tree)

        def during_acceptance(workspace: Workspace, prospective: Path) -> None:
            carry(workspace, prospective)
            monkeypatch.setattr(reviews, "consistent_tree", close_wiki)

        monkeypatch.setattr(commit.other_programs, "carry_over", during_acceptance)
    else:
        raw.unlink()
    with pytest.raises(ApplicationError):
        await app.apply_review(identity)
    pending = await app.get_pending_review()
    assert pending and pending.status == "stale"
    await app.discard_review(identity)
    assert not (ws.wiki_dir / "syntheses/decision.md").exists()


async def test_stale_edit_checks_target_before_scanning_the_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    topic(ws, "note", reviewed=False)
    app = WorkspaceApplication(ws)
    request = Maintenance(
        id="topics/note",
        digest="0" * 64,
        action="edit",
        actor="alice",
        title="Revised",
        body="A change.",
    )

    def unexpected(repo: OkfRepository) -> dict[str, object]:
        pytest.fail("the stale target should prevent transaction preparation")

    monkeypatch.setattr(OkfRepository, "scan", unexpected)
    with pytest.raises(ApplicationError, match="Page changed"):
        await app.prepare_revision(request)
    assert await app.get_pending_review() is None


@pytest.mark.parametrize("refresh", [False, True])
@pytest.mark.parametrize("boundary", ["staging", "published", "lost_link_target"])
async def test_expiry_at_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refresh: bool, boundary: str
) -> None:
    from bundlewalker.transactions import prepare
    from tests.runners import current_refresh_runner, query_runner, write_refresh_target

    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    topic(ws, "agents", "stale_after: 2026-01-02\n", reviewed=False)
    write_refresh_target(ws)
    target = ws.wiki_dir / "syntheses/current-agent-framework.md"
    target.write_text(target.read_text().replace("Agents can use tools", "Older answer"))
    now = NOW
    app = WorkspaceApplication(
        ws,
        ApplicationDependencies(
            clock=lambda: now,
            query_runner=query_runner,
            refresh_runner=current_refresh_runner,
        ),
    )
    published = boundary != "staging"
    notes = ws.wiki_dir / "notes.txt"
    if boundary == "lost_link_target":
        notes.write_text("Notes")
        (ws.wiki_dir / "alias.txt").symlink_to("notes.txt")
    write_manifest = prepare.journal.write_manifest

    def expire(directory: Path, manifest: prepare.Manifest) -> None:
        nonlocal now
        write_manifest(directory, manifest)
        now += timedelta(days=1)

    publish = prepare.storage.publish_staged_transaction

    def expire_after_publish(staging: Path, destination: Path) -> None:
        nonlocal now
        publish(staging, destination)
        if boundary == "lost_link_target":
            notes.unlink()
        else:
            now += timedelta(days=1)

    if published:
        monkeypatch.setattr(prepare.storage, "publish_staged_transaction", expire_after_publish)
    else:
        monkeypatch.setattr(prepare.journal, "write_manifest", expire)
    with pytest.raises(ApplicationError) as error:
        if refresh:
            await app.prepare_refresh(
                "Refresh this answer",
                "syntheses/current-agent-framework",
                explicit_model="test:model",
                current_only=True,
            )
        else:
            await app.prepare_synthesis(
                "What do agents use?", explicit_model="test:model", current_only=True
            )
    if boundary == "lost_link_target":
        assert not notes.exists()
    else:
        assert now > NOW
    if published:
        assert error.value.code == "review_stale"
        assert error.value.safe_message == "review is stale"
        app = WorkspaceApplication(ws, ApplicationDependencies(clock=lambda: now))
        pending = await app.get_pending_review()
        assert pending and pending.status == "stale"
        with pytest.raises(ApplicationError, match="review is stale"):
            await app.apply_review(pending.review_id)
        await app.discard_review(pending.review_id)
    assert await app.get_pending_review() is None


@pytest.mark.parametrize("cycle", [True, False], ids=["refresh-cycle", "new-too-deep"])
async def test_current_proposal_checks_rendered_graph(tmp_path: Path, cycle: bool) -> None:
    from tests.runners import write_refresh_target

    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    topic(ws, "agents", "", reviewed=False)
    target = "syntheses/current-agent-framework"
    write_refresh_target(ws)
    if cycle:
        link = reference("agents").replace("topics/agents", target)
        topic(ws, "first", "", link, reviewed=False)
    else:
        # Sixteen pages are legal, adding a new Synthesis above them is not.
        for i in range(15):
            topic(
                ws,
                "first" if i == 0 else f"step-{i}",
                "",
                reference(f"step-{i + 1}" if i < 14 else "agents"),
                reviewed=False,
            )
    regenerate_indexes(ws.wiki_dir)

    async def runner(
        model: AgentModel, deps: AgentDependencies, question: str, old: object = None
    ) -> tuple[CitedAnswer, frozenset[str]]:
        key = "topics/first"
        deps.read_ids.add(key)
        return CitedAnswer(
            title="Decision", body="Claim [1].", citations=[Citation(number=1, concept_id=key)]
        ), frozenset({key})

    app = WorkspaceApplication(
        ws, ApplicationDependencies(clock=lambda: NOW, query_runner=runner, refresh_runner=runner)
    )
    with pytest.raises(ApplicationError):
        if cycle:
            await app.prepare_refresh(
                "Update?", target, explicit_model="test:model", current_only=True
            )
        else:
            await app.prepare_synthesis("Why?", explicit_model="test:model", current_only=True)
    assert await app.get_pending_review() is None


@pytest.mark.parametrize("phase", ["staging", "acceptance"])
async def test_expiry_while_closing_file_guards(
    tmp_path: Path, phase: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from collections.abc import Generator
    from contextlib import contextmanager

    from bundlewalker.okf import snapshot
    from bundlewalker.transactions import prepare, reviews
    from tests.interfaces.web.test_maintenance import accept_source

    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    _, page = accept_source(ws.root, b"test")
    page.write_text(
        page.read_text().replace("type: Source", "type: Source\nstale_after: 2026-01-02")
    )
    regenerate_indexes(ws.wiki_dir)
    now = NOW

    async def runner(
        model: AgentModel, deps: AgentDependencies, question: str
    ) -> tuple[CitedAnswer, frozenset[str]]:
        key = "sources/old"
        deps.read_ids.add(key)
        return CitedAnswer(
            title="Decision", body="Claim [1].", citations=[Citation(number=1, concept_id=key)]
        ), frozenset({key})

    app = WorkspaceApplication(ws, ApplicationDependencies(clock=lambda: now, query_runner=runner))
    if phase == "staging":
        write = prepare.journal.write_manifest

        @contextmanager
        def close_wiki(root: Path) -> Generator[snapshot.Revisions]:
            nonlocal now
            with snapshot.consistent_tree(root) as revisions:
                yield revisions
            now += timedelta(days=1)

        def mark(directory: Path, manifest: prepare.Manifest) -> None:
            write(directory, manifest)
            monkeypatch.setattr(reviews, "consistent_tree", close_wiki)

        monkeypatch.setattr(prepare.journal, "write_manifest", mark)
        with pytest.raises(ApplicationError):
            await app.prepare_synthesis("Why?", explicit_model="test:model", current_only=True)
        assert await app.get_pending_review() is None
    else:
        p = await app.prepare_synthesis("Why?", explicit_model="test:model", current_only=True)
        carry = commit.other_programs.carry_over
        guard = reviews.consistent_originals

        @contextmanager
        def closing() -> Generator[None]:
            nonlocal now
            with guard():
                yield
            now += timedelta(days=1)

        def mark_apply(workspace: Workspace, prospective: Path) -> None:
            carry(workspace, prospective)
            monkeypatch.setattr(reviews, "consistent_originals", closing)

        monkeypatch.setattr(commit.other_programs, "carry_over", mark_apply)
        with pytest.raises(ApplicationError):
            await app.apply_review(p.review.review_id)
        pending = await app.get_pending_review()
        assert pending and pending.status == "stale"
    assert now > NOW
    assert not (ws.wiki_dir / "syntheses/decision.md").exists()


@pytest.mark.parametrize("phase", ["answer", "closing", "staging", "pending", "original"])
async def test_current_rechecks_partial_reads(
    tmp_path: Path, phase: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    from bundlewalker.agents.tools import read_concept
    from bundlewalker.transactions import journal
    from tests.interfaces.web.test_maintenance import accept_source

    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    raw, _ = accept_source(ws.root, b"original")
    topic(
        ws,
        "long",
        "stale_after: 2026-01-02\n",
        "a" * 65000 + "\n\n" + reference("old").replace("/topics/", "/sources/"),
        reviewed=False,
    )
    topic(ws, "short", "", reviewed=False)
    regenerate_indexes(ws.wiki_dir)
    now = NOW

    async def runner(
        model: AgentModel, deps: AgentDependencies, question: str
    ) -> tuple[CitedAnswer, frozenset[str]]:
        nonlocal now
        ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
        assert read_concept(ctx, "topics/long").get("next_offset") == 64000
        assert "digest" in read_concept(ctx, "topics/short")
        if phase == "answer":
            now += timedelta(days=1)
        elif phase == "closing":
            from collections.abc import Generator
            from contextlib import contextmanager

            from bundlewalker.agents import query
            from bundlewalker.okf import snapshot

            @contextmanager
            def close_wiki(root: Path) -> Generator[snapshot.Revisions]:
                nonlocal now
                with snapshot.consistent_tree(root) as revisions:
                    yield revisions
                now += timedelta(days=1)

            monkeypatch.setattr(query, "consistent_tree", close_wiki)
        return CitedAnswer(
            title="Decision",
            body="Claim [1].",
            citations=[Citation(number=1, concept_id="topics/short")],
        ), frozenset(deps.read_ids)

    app = WorkspaceApplication(ws, ApplicationDependencies(clock=lambda: now, query_runner=runner))
    if phase == "staging":
        write = journal.write_manifest

        def expire(directory: Path, manifest: journal.Manifest) -> None:
            nonlocal now
            write(directory, manifest)
            now += timedelta(days=1)

        monkeypatch.setattr(journal, "write_manifest", expire)
    if phase == "closing":
        with pytest.raises(ApplicationError):
            await app.ask("Why?", explicit_model="test:model", current_only=True)
        assert now > NOW
    elif phase in ("answer", "staging"):
        with pytest.raises(ApplicationError):
            await app.prepare_synthesis("Why?", explicit_model="test:model", current_only=True)
        assert await app.get_pending_review() is None
    else:
        p = await app.prepare_synthesis("Why?", explicit_model="test:model", current_only=True)
        if phase == "original":
            raw.unlink()
        else:
            now += timedelta(days=1)
        pending = await app.get_pending_review()
        assert pending and pending.status == "stale"
        with pytest.raises(ApplicationError):
            await app.apply_review(p.review.review_id)


@pytest.mark.parametrize(
    "phase",
    [
        "ask",
        "save",
        "refresh",
        "staging",
        "pending",
        "during_apply",
        "after_hash",
        "status_hash",
        "same_bytes_link",
        "unchanged",
    ],
)
async def test_current_rechecks_legacy_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    from bundlewalker.agents.tools import read_concept
    from bundlewalker.transactions import journal
    from tests.runners import agents_answer, write_refresh_target

    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    root = ws.wiki_dir
    topic(ws, "base", body="Earlier support.", reviewed=False)
    topic(
        ws,
        "agents",
        fields="sources: [{id: record, resource: topics/base.md}]\n",
        body="Claim [^record].\n\n[^record]: [Base](/topics/base.md)",
        reviewed=False,
    )
    (root / "index.md").write_text("# Wiki\n")
    write_refresh_target(ws)
    shadow = root / "topics/topics/base.md"
    if phase == "same_bytes_link":
        (root / "twin.txt").write_bytes((root / "topics/base.md").read_bytes())

    def redirect() -> None:
        shadow.parent.mkdir()
        topic(ws, "topics/base", body="Different support.", reviewed=False)

    async def runner(
        model: AgentModel, deps: AgentDependencies, question: str, *args: object
    ) -> tuple[CitedAnswer, frozenset[str]]:
        ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
        assert "digest" in read_concept(ctx, "topics/agents")
        assert "topics/base" in dict(deps.supporting_revisions)
        if phase in ("ask", "save", "refresh"):
            redirect()
        return agents_answer(), frozenset(deps.read_ids)

    app = WorkspaceApplication(
        ws, ApplicationDependencies(clock=lambda: NOW, query_runner=runner, refresh_runner=runner)
    )
    if phase == "staging":
        write = journal.write_manifest

        def redirect_at_publication(directory: Path, manifest: journal.Manifest) -> None:
            write(directory, manifest)
            redirect()

        monkeypatch.setattr(journal, "write_manifest", redirect_at_publication)
    if phase in ("ask", "save", "refresh", "staging"):
        with pytest.raises(ApplicationError):
            if phase == "ask":
                await app.ask("Why?", current_only=True, explicit_model="test:model")
            elif phase == "refresh":
                await app.prepare_refresh(
                    "Update",
                    "syntheses/current-agent-framework",
                    current_only=True,
                    explicit_model="test:model",
                )
            else:
                await app.prepare_synthesis("Why?", current_only=True, explicit_model="test:model")
        assert shadow.exists()
        assert await app.get_pending_review() is None
        return

    result = await app.prepare_synthesis("Why?", current_only=True, explicit_model="test:model")
    identity = result.review.review_id
    if phase == "unchanged":
        await app.apply_review(identity)
        assert await app.get_pending_review() is None
        return
    if phase == "same_bytes_link":
        base = root / "topics/base.md"
        base.unlink()
        base.symlink_to("../twin.txt")
    else:
        _redirect_pending(monkeypatch, phase, root, shadow, redirect)
    if phase == "status_hash":
        from bundlewalker.application import ApplicationErrorCode

        with pytest.raises(ApplicationError) as changed:
            await app.get_pending_review()
        assert changed.value.code == ApplicationErrorCode.WORKSPACE_BUSY
    with pytest.raises(ApplicationError):
        await app.apply_review(identity)
    assert phase == "same_bytes_link" or shadow.exists()
    pending = await app.get_pending_review()
    assert pending and pending.status == "stale"
    await app.discard_review(identity)


def _redirect_pending(
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
    root: Path,
    shadow: Path,
    redirect: Callable[[], None],
) -> None:
    """Edit before inspection, during lint handoff, or after the second base hash."""
    if phase == "pending":
        redirect()
    elif phase in ("after_hash", "status_hash"):
        digest = commit.disk.materialized_tree_state
        hashes = 0

        def redirect_after_hash(
            source: Path, transaction_dir: Path
        ) -> tuple[str, tuple[commit.disk.Link, ...]]:
            nonlocal hashes
            result = digest(source, transaction_dir)
            if source == root:
                hashes += 1
                if hashes == (1 if phase == "status_hash" else 2):
                    redirect()
            return result

        monkeypatch.setattr(commit.disk, "materialized_tree_state", redirect_after_hash)
    else:
        carry = commit.other_programs.carry_over

        def redirect_before_acceptance(workspace: Workspace, prospective: Path) -> None:
            carry(workspace, prospective)
            if not shadow.exists():
                redirect()

        monkeypatch.setattr(commit.other_programs, "carry_over", redirect_before_acceptance)


@pytest.mark.parametrize("old_read", ["target", "dependent"])
async def test_current_refresh_can_replace_explicitly_read_citations(
    tmp_path: Path, old_read: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    from bundlewalker.agents.tools import read_concept
    from tests.runners import write_refresh_target

    ws = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    target = "syntheses/current-agent-framework"
    topic(ws, "base", "", reviewed=False)
    topic(ws, "agents", "", reference("base"), reviewed=False)
    topic(ws, "next", "", reviewed=False)
    write_refresh_target(ws)
    topic(ws, "dependent", "", reference("agents").replace("topics/agents", target), reviewed=False)
    regenerate_indexes(ws.wiki_dir)

    async def runner(
        model: AgentModel, deps: AgentDependencies, question: str, old: object
    ) -> tuple[CitedAnswer, frozenset[str]]:
        ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
        for key in (target if old_read == "target" else "topics/dependent", "topics/next"):
            assert "digest" in read_concept(ctx, key)
        assert "topics/base" in dict(deps.supporting_revisions)
        return CitedAnswer(
            title="Decision",
            body="New claim [1].",
            citations=[Citation(number=1, concept_id="topics/next")],
        ), frozenset(deps.read_ids)

    app = WorkspaceApplication(
        ws, ApplicationDependencies(clock=lambda: NOW, refresh_runner=runner)
    )
    if old_read == "target":
        from bundlewalker.transactions import prepare

        diff = prepare.tree_diff

        def overlap(old: Path, new: Path) -> str:
            # The live file briefly matches the proposal only during diff generation.
            live = ws.wiki_dir / f"{target}.md"
            before = live.read_bytes()
            try:
                live.write_bytes((new / f"{target}.md").read_bytes())
                return diff(old, new)
            finally:
                live.write_bytes(before)

        monkeypatch.setattr(prepare, "tree_diff", overlap)

    result = await app.prepare_refresh(
        "Update", target, explicit_model="test:model", current_only=True
    )
    assert result.review
    assert f"+++ wiki/{target}.md" in result.review.diff
    assert any(
        line.startswith("+") and "/topics/next.md" in line
        for line in result.review.diff.splitlines()
    )
    await app.apply_review(result.review.review_id)
    body = OkfRepository(ws.wiki_dir).get(target).body
    assert "/topics/next.md" in body and "/topics/agents.md" not in body
