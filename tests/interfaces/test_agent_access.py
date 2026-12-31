# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from mcp import types
from mcp.client.session import ClientSession
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import AnyUrl

from bundlewalker.application import WorkspaceApplication
from bundlewalker.errors import ConfigurationError
from bundlewalker.evidence import EvidenceView
from bundlewalker.interfaces.mcp import create_mcp_server
from bundlewalker.okf.documents import parse_document
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.revision import Revision, revise
from bundlewalker.workspace import Workspace, discover_workspace, initialize_workspace

NOW = datetime(2026, 1, 1, tzinfo=UTC)
FRESH = "stale_after: 2099-01-01\n"
POLICY = "\n[agent_policy]\nrequire_source_evidence = false\n"


def configure(ws: Workspace, policy: str) -> WorkspaceApplication:
    with (ws.root / "bundlewalker.toml").open("a") as f:
        f.write(policy)
    return WorkspaceApplication(discover_workspace(ws.root))


def verify(ws: Workspace, page: Path, actor: str = "alice") -> None:
    doc = parse_document(page, ws.wiki_dir)
    page.write_text(revise(doc, Revision(doc.concept_id, "verify", actor=actor), "", "", NOW))


def topic(
    ws: Workspace,
    name: str,
    fields: str = FRESH,
    body: str = "Keep for 30 days.",
    *,
    reviewed: bool = True,
) -> Path:
    path = ws.wiki_dir / "topics" / f"{name}.md"
    path.write_text(f"---\ntype: Topic\ntitle: Retention {name}\n{fields}---\n{body}\n")
    if reviewed:
        verify(ws, path)
    return path


async def call(client: ClientSession, name: str, **kwargs: object) -> dict[str, Any]:
    result = await client.call_tool(name, kwargs)
    assert not result.isError and result.structuredContent is not None, result.content
    return result.structuredContent


async def test_external_edits_invalidate_current_checks(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "wiki")
    page = topic(ws, "policy")
    verify(ws, page, "bob")
    app = WorkspaceApplication(ws)

    async def evidence():
        return (await app.evidence(("topics/policy",))).items[0]

    assert (await evidence()).current == 2
    page.write_text(page.read_text().replace("30 days", "300 days"))
    changed = await evidence()
    assert (changed.trust, changed.current, changed.historical) == ("unverified", 0, 2)
    verify(ws, page)
    assert (await evidence()).current == 1
    page.write_text(page.read_text().replace("Retention", "Other"))
    assert (await evidence()).current == 0


async def test_configured_reader_enforces_all_routes(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "wiki")
    good = topic(ws, "policy")
    topic(ws, "older", "stale_after: 2020-01-01\n")
    topic(ws, "draft", FRESH + "status: draft\n")
    topic(ws, "secret", reviewed=False)
    topic(ws, "legacy", FRESH + "verified: {by: 'human:t', at: 2025-01-01}\n", reviewed=False)
    app = configure(ws, POLICY)
    async with create_connected_server_and_client_session(create_mcp_server(app)) as client:
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == {"search_concepts", "concept_evidence", "read_concept"}
        assert all(t.annotations and t.annotations.readOnlyHint for t in tools)
        assert [x.name for x in (await client.list_resources()).resources] == ["topics/policy"]
        for name in ("apply_review", "prepare_ingestion", "ask", "lint", "get_pending_review"):
            result = await client.call_tool(name, {})
            assert result.isError
        for uri in ("review/pending", "concept/topics/secret", "concept/topics/older"):
            with pytest.raises(McpError):
                await client.read_resource(AnyUrl("bundlewalker://" + uri))
        found = await call(
            client, "search_concepts", query="retention", current_only=False, limit=1
        )
        assert [m["concept_id"] for m in found["items"]] == ["topics/policy"]
        hit = found["items"][0]
        assert hit["trust"] == "human-reviewed" and hit["freshness"] == "fresh"
        assert hit["bound"] and hit["digest"] == sha256(good.read_bytes()).hexdigest()
        assert (
            "30 days"
            in (await call(client, "read_concept", concept_id="topics/policy"))["markdown"]
        )
        hidden = await call(client, "concept_evidence", concept_ids=["topics/secret"])
        assert not hidden["items"] and hidden["reasons"]
        expired = await call(client, "search_concepts", query="older")
        assert expired["status"] == "insufficient_evidence" and "stale" in expired["reasons"]
        good.write_text(good.read_text().replace("30 days", "300 days"))
        with pytest.raises(McpError):
            await client.read_resource(AnyUrl(hit["resource_uri"]))
        assert not (await call(client, "read_concept", concept_id="topics/policy"))["markdown"]


def test_bad_policy_rejected(tmp_path: Path) -> None:
    for n, field in enumerate(
        ('allow_drafts = "false"', "unknown = true", "require_freshness = 1")
    ):
        ws = initialize_workspace(tmp_path / str(n))
        with pytest.raises(ConfigurationError, match="agent_policy"):
            configure(ws, "\n[agent_policy]\n" + field)


async def test_verified_original_required_for_whole_chain(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "wiki")
    data = b"Private source text\n"
    digest = sha256(data).hexdigest()
    raw = ws.raw_dir / f"{digest[:12]}-record.txt"
    raw.write_bytes(data)
    source = ws.wiki_dir / "sources/record.md"
    source.write_text(
        f"---\ntype: Source\n{FRESH}resource: urn:bundlewalker:source:sha256:{digest}\n"
        f"raw_path: raw/{raw.name}\nsource_sha256: {digest}\n---\nRetention policy\n"
    )
    verify(ws, source)
    topic(
        ws,
        "native",
        fields=FRESH + "sources: [{id: record, resource: /topics/policy.md}]\n",
        body="Retention [^record].\n\n[^record]: [Policy](/topics/policy.md)",
    )
    topic(
        ws,
        "bad-range",
        body="Claim [1].\n\n# Citations\n\n[1] [Record](/sources/record.md) - raw lines 1-9",
    )
    topic(
        ws,
        "policy",
        body="30 days [1].\n\n# Citations\n\n[1] [Record](/sources/record.md) — raw lines 1-1",
    )
    # A legacy human check on a dependent cannot prove which supporting revision was seen.
    docs = OkfRepository(ws.wiki_dir).scan()
    view = EvidenceView(ws.wiki_dir, docs, NOW, ws)
    from bundlewalker.workspace import AgentPolicy

    assert view.check("topics/policy", AgentPolicy()).reason == "support_unknown"
    for key in ("topics/policy", "topics/native"):
        docs = OkfRepository(ws.wiki_dir).scan()
        support_digest = EvidenceView(ws.wiki_dir, docs, NOW, ws).check(key, bind=True).digest
        assert support_digest
        doc = docs[key]
        doc.path.write_text(
            revise(
                doc,
                Revision(key, "verify", actor="alice", evidence_digest=support_digest),
                "",
                "",
                NOW,
            )
        )
    app = configure(ws, "\n[agent_policy]\n")
    async with create_connected_server_and_client_session(create_mcp_server(app)) as client:
        read = await call(client, "read_concept", concept_id="topics/policy")
        assert read["status"] == "ok"
        assert read["evidence"][0]["source_sha256"] == digest
        assert read["evidence"][0]["path"] == ["topics/policy", "sources/record"]
        assert read["evidence"][0]["start_line"] == 1
        assert "Private source" not in str(read)
        native = await call(client, "read_concept", concept_id="topics/native")
        (trace,) = native["evidence"]
        assert trace["path"] == ["topics/native", "topics/policy", "sources/record"]
        assert len(trace["revisions"]) == 3 and trace["start_line"] == 1
        bad_range = await call(client, "read_concept", concept_id="topics/bad-range")
        assert bad_range["reasons"] == ["invalid_span"]
        raw.write_bytes(b"changed")
        denied = await call(client, "read_concept", concept_id="topics/policy")
        assert denied["status"] == "insufficient_evidence" and denied["markdown"] is None
        assert not (await client.list_resources()).resources


async def test_read_only_surface_and_tighter_queries(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "docs")
    topic(ws, "policy")
    topic(ws, "notes", reviewed=False)
    topic(ws, "draft", FRESH + "status: draft\n")

    def tree() -> dict[Path, bytes]:
        return {p: p.read_bytes() for p in ws.root.rglob("*") if p.is_file()}

    before = tree()
    app = WorkspaceApplication(ws)
    async with create_connected_server_and_client_session(
        create_mcp_server(app, read_only=True)
    ) as client:
        hits = await call(client, "search_concepts", query="retention", concept_type="Topic")
        assert len(hits["items"]) == 3
        verified = await call(
            client, "search_concepts", query="retention", verified_only=True, current_only=True
        )
        assert [x["concept_id"] for x in verified["items"]] == ["topics/policy"]
        assert verified["policy"]["require_human_verification"]
        resource = await client.read_resource(AnyUrl(verified["items"][0]["resource_uri"]))
        content = resource.contents[0]
        assert isinstance(content, types.TextResourceContents) and "30 days" in content.text
        for request in ({"verified_only": "false"}, {"allow_unverified": True}, {"limit": 11}):
            assert (
                await client.call_tool("search_concepts", {"query": "retention", **request})
            ).isError
        assert (await client.call_tool("read_concept", {"concept_id": "../raw/foo"})).isError
    assert tree() == before


async def test_host_can_strengthen_but_cannot_weaken_policy(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "host")
    topic(ws, "policy")
    topic(ws, "expired", "stale_after: 2020-12-01\n")
    app = configure(ws, POLICY)
    async with create_connected_server_and_client_session(
        create_mcp_server(app, read_only=True)
    ) as client:
        assert len((await client.list_resources()).resources) == 1
    async with create_connected_server_and_client_session(
        create_mcp_server(app, trusted=True)
    ) as client:
        assert not (await client.list_resources()).resources
        result = await call(client, "read_concept", concept_id="topics/policy")
        assert result["reasons"] == ["no_source_evidence"]
        assert result["policy"]["require_source_evidence"]


def reference(name: str, suffix: str = "") -> str:
    return f"Claim [1].\n\n# Citations\n\n[1] [target](/topics/{name}.md){suffix}"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (reference("policy"), "cycle_or_limit"),
        ("Claim.\n\n# Citations\n\n[broken](/topics/policy.md)", "invalid_citations"),
        (reference("missing"), "unresolved_citation"),
        (reference("expired"), "stale"),
        (reference("fresh", " - raw lines 1-2"), "invalid_span"),
        (reference("missing").replace("Claim [1]", "Claim"), "invalid_citations"),
        ("[Evidence](/topics/expired.md)", "no_source_evidence"),
        ("Claim [^unknown].\n\n[^unknown]: unbound", "invalid_citations"),
    ],
)
async def test_rejects_bad_evidence(tmp_path: Path, body: str, reason: str) -> None:
    ws = initialize_workspace(tmp_path / "workspace")
    topic(ws, "expired", "stale_after: 2020-12-01\n")
    topic(ws, "fresh")
    topic(ws, "policy", body=body)
    app = WorkspaceApplication(ws)
    async with create_connected_server_and_client_session(
        create_mcp_server(app, trusted=True)
    ) as client:
        denied = await call(client, "read_concept", concept_id="topics/policy")
        assert denied["reasons"] == [reason]
        assert not denied["items"] and not denied["evidence"] and not denied["markdown"]


async def test_relocation_future_checks_and_expiry_are_fail_closed(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "docs")
    good = topic(ws, "policy")
    (good.parent / "copy.md").write_bytes(good.read_bytes())
    future = topic(ws, "future", reviewed=False)
    page = parse_document(future, ws.wiki_dir)
    future.write_text(
        revise(
            page,
            Revision("topics/future", "verify", actor="sam"),
            "",
            "",
            datetime(2098, 1, 1, tzinfo=UTC),
        )
    )
    topic(ws, "missing", "")
    topic(ws, "malformed", "stale_after: bad\n")
    topic(ws, "deprecated", FRESH + "status: deprecated\nsuperseded_by: /topics/policy.md\n")
    app = configure(ws, POLICY)
    async with create_connected_server_and_client_session(create_mcp_server(app)) as client:
        hits = await call(client, "search_concepts", query="retention")
        assert [p["concept_id"] for p in hits["items"]] == ["topics/policy"]
        assert (await call(client, "search_concepts", query="malformed"))["reasons"] == [
            "missing_or_invalid_deadline"
        ]
        assert (await call(client, "search_concepts", query="unrelated"))["reasons"] == ["no_match"]


async def test_current_rechecks_every_branch_before_limiting(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "workspace")
    topic(ws, "obsolete", "stale_after: 2000-01-01\n")
    topic(ws, "other", "", reviewed=False)
    topic(ws, "bad", body=reference("obsolete"))
    topic(ws, "loop", body=reference("loop"))
    topic(ws, "missing", body=reference("gone"))
    app = WorkspaceApplication(ws)
    found = await app.search_concepts("retention", current_only=True, limit=1)
    assert [item.concept_id for item in found.items] == ["topics/other"]
    info = (await app.evidence(("topics/bad",))).items[0]
    assert info.current_reason == "stale"
    assert info.failure_path == ("topics/bad", "topics/obsolete")


@pytest.mark.parametrize("trusted", [True, False])
@pytest.mark.parametrize("cached", [True, False])
async def test_originals_must_agree_during_one_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trusted: bool, cached: bool
) -> None:
    from contextlib import nullcontext

    from bundlewalker import evidence
    from bundlewalker.application import ApplicationError, ApplicationErrorCode
    from bundlewalker.application.agent_access import AgentReader
    from bundlewalker.domain import OkfDocument
    from bundlewalker.okf import cache
    from bundlewalker.workspace import AgentPolicy

    # A09 disables the ambient cache. Exercise both policies independently of it.
    monkeypatch.setattr(
        cache, "_shared", cache.BoundedCache[tuple[object, object], object](1 << 20)
    )
    ws = initialize_workspace(tmp_path / "wiki")
    files: dict[str, tuple[Path, bytes]] = {}
    for key in ("one", "two"):
        data = (key + "\n").encode()
        digest = sha256(data).hexdigest()
        raw = ws.raw_dir / f"{digest[:12]}-{key}.txt"
        raw.write_bytes(data)
        files[key] = (raw, data)
        source = ws.wiki_dir / f"sources/{key}.md"
        source.write_text(
            f"---\ntype: Source\n{FRESH}resource: urn:bundlewalker:source:sha256:{digest}\n"
            f"raw_path: raw/{raw.name}\nsource_sha256: {digest}\n---\nRetention policy\n"
        )
        verify(ws, source)
    topic(
        ws,
        "policy",
        body=(
            "30 days [1] [2].\n\n# Citations\n\n"
            "[1] [One](/sources/one.md) — raw lines 1-1\n"
            "[2] [Two](/sources/two.md) — raw lines 1-1"
        ),
    )
    key = "topics/policy"
    docs = OkfRepository(ws.wiki_dir).scan()
    v = EvidenceView(ws.wiki_dir, docs, NOW, ws)
    support = v.check(key, bind=True)
    assert support.digest
    doc = docs[key]
    doc.path.write_text(
        revise(
            doc, Revision(key, "verify", actor="alice", evidence_digest=support.digest), "", "", NOW
        )
    )
    reader = AgentReader(WorkspaceApplication(ws), AgentPolicy())
    orig = evidence.checked_original
    order: list[str] = []

    def track(ws: Workspace, doc: OkfDocument) -> tuple[str, str]:
        order.append(doc.concept_id.split("/")[-1])
        return orig(ws, doc)

    monkeypatch.setattr(evidence, "checked_original", track)
    baseline = await reader.read(key)
    assert baseline.status == "ok"
    (a, _), (b, bd) = [files[k] for k in order]
    b.write_bytes(b"changed\n")
    assert (await reader.read(key)).status == "insufficient_evidence"

    def advance(ws: Workspace, doc: OkfDocument) -> tuple[str, str]:
        result = orig(ws, doc)
        if doc.concept_id == "sources/" + order[0]:
            a.write_bytes(b"changed\n")
            b.write_bytes(bd)
        return result

    monkeypatch.setattr(evidence, "checked_original", advance)
    with (
        cache.uncached() if not cached else nullcontext(),
        pytest.raises(ApplicationError) as caught,
    ):
        assert bool(cache.derived_limit()) is cached
        if trusted:
            await reader.read(key)
        else:
            await WorkspaceApplication(ws).search_concepts("30 days", current_only=True)
    assert caught.value.code == ApplicationErrorCode.WORKSPACE_BUSY
    monkeypatch.setattr(evidence, "checked_original", orig)
    assert (await reader.read(key)).status == "insufficient_evidence"


@pytest.mark.parametrize("mixed", [False, True])
def test_current_and_lint_reject_ambiguous_or_gapped_numbers(tmp_path: Path, mixed: bool) -> None:
    from bundlewalker.okf.lint import lint_bundle

    ws = initialize_workspace(tmp_path / "wiki")
    topic(ws, "base")
    fields = FRESH
    body = "Claim [2].\n\n# Citations\n\n[2] [Base](/topics/base.md)"
    if mixed:
        fields += "sources: [{id: record, resource: /topics/base.md}]\n"
        body = "Claim [1] [^record].\n\n[^record]: [Base](/topics/base.md)"
    topic(ws, "ambiguous", fields=fields, body=body, reviewed=False)
    assert "CITATION001" in [f.code for f in lint_bundle(ws.wiki_dir, ws)]
    view = EvidenceView(ws.wiki_dir, OkfRepository(ws.wiki_dir).scan(), NOW, ws)
    assert view.check("topics/ambiguous").reason is not None


async def test_ordinary_browse_omits_broken_support_without_hiding_root(tmp_path: Path) -> None:
    from tests.interfaces.web.test_maintenance import accept_source

    ws = initialize_workspace(tmp_path / "docs")
    raw, source = accept_source(ws.root, b"original")
    source.write_text(source.read_text().replace("type: Source", "type: Source\nstatus: draft"))
    raw.unlink()
    topic(ws, "retired", "status: deprecated\n", reviewed=False)
    topic(ws, "visible", "", reference("retired"), reviewed=False)
    app = WorkspaceApplication(ws)
    async with create_connected_server_and_client_session(
        create_mcp_server(app, read_only=True)
    ) as client:
        for key in ("sources/old", "topics/visible"):
            result = await call(client, "read_concept", concept_id=key)
            assert result["status"] == "ok" and result["evidence"] == []
        retired = await call(client, "read_concept", concept_id="topics/retired")
        assert retired["status"] == "insufficient_evidence"
        hits = await call(client, "search_concepts", query="retention")
        assert [x["concept_id"] for x in hits["items"]] == ["topics/visible"]
        restricted = await call(client, "search_concepts", query="retention", current_only=True)
        assert not restricted["items"]
        assert len((await client.list_resources()).resources) == 2
    async with create_connected_server_and_client_session(
        create_mcp_server(app, trusted=True)
    ) as client:
        assert not (await client.list_resources()).resources
