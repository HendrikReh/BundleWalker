# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Policy, compatibility and traversal budgets on synthetic workspace graphs."""

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import pytest
from pydantic import ValidationError

from bundlewalker.domain import ReviewKind
from bundlewalker.evidence import EvidenceView
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.revision import Revision, revise
from bundlewalker.transactions.journal import ReviewRecord
from bundlewalker.workspace import AgentPolicy, Workspace, initialize_workspace

NOW = datetime(2026, 1, 1, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures" / "m2"


def note(ws: Workspace, key: str, links: tuple[str, ...] = (), *, fields: str = "") -> Path:
    path = ws.wiki_dir / f"{key}.md"
    refs = "\n".join(f"[{i}] [Page](/{k}.md)" for i, k in enumerate(links, 1))
    markers = " ".join(f"[{i}]" for i in range(1, len(links) + 1))
    text = f"Claim {markers}.\n\n# Citations\n\n{refs}" if links else "Note."
    path.write_text(f"---\ntype: Topic\n{fields}---\n{text}\n")
    return path


def snapshot(ws: Workspace) -> EvidenceView:
    return EvidenceView(ws.wiki_dir, OkfRepository(ws.wiki_dir).scan(), NOW, ws)


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ("status: draft\n", "not_stable"),
        ("status: future\n", "not_stable"),
        ("status: deprecated\nsuperseded_by: /topics/replacement.md\n", "not_stable"),
        ("stale_after: now\n", "malformed"),
        ("stale_after: 2026-01-01\n", "stale"),
        ("stale_after: 2027-01-01\n", None),
        ("", None),
    ],
)
def test_current_rules_apply_to_dependencies(
    tmp_path: Path, fields: str, reason: str | None
) -> None:
    ws = initialize_workspace(tmp_path / "ws")
    note(ws, "topics/root", ("topics/leaf",))
    note(ws, "topics/leaf", fields=fields)
    note(ws, "topics/replacement")
    view = snapshot(ws)
    decision = view.check("topics/root")
    assert decision.reason == reason
    if not reason:
        assert decision.warnings == ("missing_deadline", "uncited")
        assert view.check("topics/root", AgentPolicy()).reason == "unverified"
        if fields:
            assert decision.expires == datetime(2027, 1, 1, tzinfo=UTC)
    else:
        assert decision.failure_path == ("topics/root", "topics/leaf")
        assert not decision.evidence


def test_diamond_and_invalid_alternate_branch(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "ws")
    raw = ws.raw_dir / "original.txt"
    raw.write_bytes(b"one\ntwo\n")
    digest = sha256(raw.read_bytes()).hexdigest()
    (ws.wiki_dir / "sources/base.md").write_text(
        f"---\ntype: Source\nraw_path: raw/original.txt\nsource_sha256: {digest}\n"
        f"resource: urn:bundlewalker:source:sha256:{digest}\n---\nSource.\n"
    )
    note(ws, "topics/root", ("topics/a", "topics/b"))
    for name, i in (("a", 1), ("b", 2)):
        path = note(ws, "topics/" + name, ("sources/base",))
        path.write_text(path.read_text().rstrip() + f" - raw lines {i}-{i}\n")
    view = snapshot(ws)
    decision = view.check("topics/root")
    assert [p.start_line for p in decision.evidence] == [1, 2]
    assert len(decision.revisions) == 4
    binding = view.check("topics/root", bind=True).digest
    path = ws.wiki_dir / "topics/b.md"
    valid = path.read_text()
    path.write_text(valid.replace("2-2", "1-2"))
    assert snapshot(ws).check("topics/root", bind=True).digest != binding
    for span in ("2-3", "2-1"):
        path.write_text(valid.replace("2-2", span))
        denied = snapshot(ws).check("topics/root")
        assert denied.reason == "invalid_span" and not denied.evidence
    path.write_text(valid)
    raw.unlink()
    assert snapshot(ws).check("topics/root").reason == "source_integrity"


def test_budgets_are_local_to_each_root(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "ws")
    leaves = tuple(f"topics/l{i}" for i in range(253))
    for k in leaves:
        note(ws, k)
    for i in range(3):
        note(ws, f"topics/g{i}", leaves[i * 100 : (i + 1) * 100])
    note(ws, "topics/within", ("topics/g0", "topics/g1", "topics/g2"))
    note(ws, "topics/extra", ("topics/within",))
    # 1 root, 3 intermediate pages and 252 leaves.
    note(ws, "topics/g2", leaves[200:252])
    note(ws, "topics/repeat", ("topics/g0",) * 10 + leaves[:14])
    note(ws, "topics/over", ("topics/g0",) * 10 + leaves[:15])
    for i in range(17):
        note(ws, f"topics/d{i}", (f"topics/d{i - 1}",) if i else ())
    view = snapshot(ws)
    for name in ("extra", "over", "d16"):
        assert view.check("topics/" + name).reason == "cycle_or_limit"
    for name in ("within", "repeat", "d15", "g0"):
        assert view.check("topics/" + name).reason is None
    assert len(view.check("topics/within").revisions) == 256


def test_seven_review_kinds_and_legacy_classification() -> None:
    fixture = json.loads((FIXTURES / "reviews.json").read_text())
    assert {row["kind"] for row in fixture} == {kind.value for kind in ReviewKind}
    for row in fixture:
        review = ReviewRecord.model_validate_json(json.dumps(row))
        assert review.model_dump(mode="json") == row
        legacy = dict(row, schema_version=1)
        del legacy["current_roots"]
        if row["kind"] in {"ingestion", "synthesis", "refresh"}:
            assert ReviewRecord.model_validate_json(json.dumps(legacy)).kind == review.kind
        else:
            with pytest.raises(ValidationError):
                ReviewRecord.model_validate_json(json.dumps(legacy))


def test_golden_support_binding(tmp_path: Path) -> None:
    ws = initialize_workspace(tmp_path / "ws")
    note(ws, "topics/leaf")
    note(ws, "topics/root", ("topics/leaf",))
    view = snapshot(ws)
    key = "topics/root"
    digest = view.check(key, bind=True).digest
    assert digest
    revision = Revision(key, "verify", actor="alice", evidence_digest=digest)
    text = revise(view.docs[key], revision, "", "", NOW)
    assert text == (FIXTURES / "verified.md").read_text()
    view.docs[key].path.write_text(text)
    assert snapshot(ws).check(key, bind=True).support == "matched"
