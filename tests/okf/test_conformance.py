# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

import pytest
from typer.testing import CliRunner

from bundlewalker.changes import build_prospective_wiki
from bundlewalker.cli import app
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.workspace import initialize_workspace
from tests.test_changes import (
    NOW,
    _ingest_context,  # pyright: ignore[reportPrivateUsage]
    _valid_ingest,  # pyright: ignore[reportPrivateUsage]
)


def test_foreign_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = initialize_workspace(tmp_path / "docs")
    root = ws.wiki_dir
    (root / "index.md").write_text(
        "---\nokf_version: '0.3'\n---\n# Curated\n\n* [Source](ref.md)\n"
    )
    (root / "ref.md").write_text("---\ntype: Source\n---\n[Later](later.md)")
    (root / "README.md").write_text("Notes")
    (root / "topics/index.md").unlink()
    assert len(OkfRepository(root).scan()) == 1
    assert has_errors(lint_bundle(root, ws))
    assert not has_errors(lint_bundle(root, ws, profile="okf"))
    monkeypatch.chdir(ws.root)
    result = CliRunner().invoke(app, ["lint", "--okf"])
    assert result.exit_code == 0, result.output
    assert "LINK001" in result.output
    assert CliRunner().invoke(app, ["lint", "--okf", "--semantic"]).exit_code == 2
    for name in ("log.md", "topics/index.md"):
        (root / name).write_text("---\ntitle: invalid\n---\n# Listing\n")
        assert has_errors(lint_bundle(root, profile="okf"))
        (root / name).unlink()


def test_preserve_foreign_listing(tmp_path: Path) -> None:
    ws, source, ctx = _ingest_context(tmp_path)
    (ws.root / source.stored_relative_path).write_bytes(source.content)
    index = ws.wiki_dir / "index.md"
    index.write_bytes(b"---\nokf_version: '0.3'\n---\n# Custom\n\nKeep these notes.\n")
    dest = tmp_path / "proposed"
    build_prospective_wiki(ws, _valid_ingest(source), ctx, dest, NOW)
    assert (dest / "index.md").read_bytes() == index.read_bytes()


def test_portable_validation_uses_exact_filenames(tmp_path: Path) -> None:
    (tmp_path / "Opaque.MD").write_bytes(b"\xff")
    (tmp_path / "Index.md").write_text("---\ntype: Topic\n---\n")
    (tmp_path / "A.md").write_text("---\ntype: Topic\n---\n")
    (tmp_path / "a.md").write_text("---\ntype: Topic\n---\n")
    assert not has_errors(lint_bundle(tmp_path, profile="okf"))


def test_optional_issues_are_advisory(tmp_path: Path) -> None:
    (tmp_path / "example.md").write_text(
        "---\ntype: Metric\nverified: {by: 'human:t'}\nstale_after: nonsense\n---\n"
    )
    findings = lint_bundle(tmp_path, profile="okf")
    assert not has_errors(findings)
    assert any(item.code == "FIELD001" for item in findings)


@pytest.mark.parametrize(
    "listing",
    [
        None,
        "# Knowledge Index\n\n* [Runbook](https://example.org) - keep this\n",
        "# Knowledge Index\n\n## Concepts\n\n* [Manual](https://example.org/help.md) - read\n",
        "# Knowledge Index\n\n## Directories\n\n* [Notes](notes/index.md) - private notes\n",
    ],
)
def test_review_preserves_custom_or_absent_root(tmp_path: Path, listing: str | None) -> None:
    from bundlewalker.domain import ReviewKind
    from bundlewalker.transactions import apply_pending_review, prepare_transaction

    ws, source, ctx = _ingest_context(tmp_path)
    root = ws.wiki_dir / "index.md"
    if listing is None:
        for index in ws.wiki_dir.rglob("index.md"):
            index.unlink()
    else:
        root.write_text(listing)
    tx = prepare_transaction(ws, _valid_ingest(source), ctx, source, NOW, kind=ReviewKind.INGESTION)
    apply_pending_review(ws, tx.transaction_id)
    if listing is None:
        assert not list(ws.wiki_dir.rglob("index.md"))
    else:
        assert root.read_bytes() == listing.encode()
