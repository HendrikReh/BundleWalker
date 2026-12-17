# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from dataclasses import replace
from pathlib import Path

import pytest

from bundlewalker.changes import build_prospective_wiki
from bundlewalker.domain import ChangeOperation
from bundlewalker.errors import ChangeSetError
from bundlewalker.okf.editing import merge_provenance, patch_frontmatter
from bundlewalker.okf.frontmatter import parse_frontmatter
from tests import test_changes as builders
from tests.test_changes import NOW


def test_replacement_preserves_foreign_metadata(tmp_path: Path) -> None:
    ws, source, ctx = builders._ingest_context(tmp_path)  # pyright: ignore[reportPrivateUsage]
    (ws.root / source.stored_relative_path).write_bytes(source.content)
    target = ws.wiki_dir / "topics/agents.md"
    old = (
        "---\ntype: Topic\nresource: urn:catalog\nx-team-flag: on # annotation\n"
        "generated: {by: 'human:t', x-team-build: 42}\n"
        "verified: {by: 'human:t', at: 2026-01-01, x-ticket: 10}\n---\nText\n"
    )
    target.write_bytes(old.replace("\n", "\r\n").encode())
    ctx = replace(ctx, readable_concepts=frozenset({"topics/agents"}))
    draft = builders._draft(  # pyright: ignore[reportPrivateUsage]
        operation=ChangeOperation.REPLACE, base_digest=ctx.repository.get("topics/agents").digest
    )
    build_prospective_wiki(
        ws,
        builders._valid_ingest(  # pyright: ignore[reportPrivateUsage]
            source, draft
        ),
        ctx,
        tmp_path / "out",
        NOW,
    )
    new = (tmp_path / "out/topics/agents.md").read_bytes()
    assert b"resource: urn:catalog\r\nx-team-flag: on # annotation\r\n" in new
    assert b"x-team-build: 42" in new
    assert b"at: 2026-01-01, x-ticket: 10" in new


def test_source_extensions_follow_raw_span() -> None:
    key = "x-bundlewalker-raw-lines"
    a = {"resource": "/t.md", key: {"start": 1, "end": 2}}
    b = {"resource": "/t.md", key: {"start": 8, "end": 9}}
    import yaml

    old = parse_frontmatter(
        yaml.safe_dump({"sources": [{**a, "x-license": "a"}, {**b, "x-license": "b"}]})
    )
    merged = merge_provenance(old, {"sources": [b, a]})
    assert merged["sources"] == [{**b, "x-license": "b"}, {**a, "x-license": "a"}]
    assert parse_frontmatter(patch_frontmatter(old, merged)).mapping == merged
    with pytest.raises(ChangeSetError):
        merge_provenance(old, {"sources": [b]})
