# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from datetime import UTC, datetime
from pathlib import Path

import pytest

import bundlewalker.okf.signals as signals_module
from bundlewalker.domain import OkfDocument
from bundlewalker.okf.fields import normalize_fields
from bundlewalker.okf.frontmatter import ParsedFrontmatter, parse_frontmatter
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.signals import CONTENT_DIGEST, content_digest, document_signals, evaluate

NOW = datetime(2026, 9, 2, tzinfo=UTC)


def test_current_verifications() -> None:
    now = datetime(2026, 9, 2, 10, tzinfo=UTC)
    raw = {
        "generated": {"by": "tool/1", "at": "2026-09-02T10:00:00Z"},
        "verified": [
            {"by": "human:user", "at": "2026-08-25"},
            {"by": "process:ci", "at": "2026-09-02T12:00:00+02:00"},
        ],
        "stale_after": "2026-09-02",
    }
    result = evaluate(normalize_fields(raw), now=now)
    assert (result.trust, result.current, result.historical, result.freshness) == (
        "machine-confirmed",
        1,
        1,
        "stale",
    )
    raw["verified"] = [{"by": "human:user", "at": "2026-09-02T10:00:00Z"}]
    assert evaluate(normalize_fields(raw), now=now).trust == "human-reviewed"
    raw["generated"] = {"by": "tool/1"}
    assert evaluate(normalize_fields(raw), now=now).trust == "unverified"


def _verified_page(root: Path, name: str = "guide") -> OkfDocument:
    """Write a page that a person verified as it is."""
    front, body = "type: Topic\ntitle: Guide\n", "The text.\n"
    digest = content_digest(name, parse_frontmatter(front).mapping, body)
    event = f"{{by: human:ann, at: 2026-09-01, {CONTENT_DIGEST}: {digest}}}"
    page = root / f"{name}.md"
    page.write_text(f"---\n{front}verified:\n- {event}\n---\n{body}")
    return OkfRepository(root).get(name)


@pytest.fixture
def parses(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every front matter that is parsed to compare it with a verification."""
    seen: list[str] = []

    def recording_parse(raw: str) -> ParsedFrontmatter:
        seen.append(raw)
        return parse_frontmatter(raw)

    monkeypatch.setattr(signals_module, "parse_frontmatter", recording_parse)
    return seen


def test_an_unchanged_page_is_compared_with_its_verification_once(
    tmp_path: Path, parses: list[str]
) -> None:
    first = document_signals(_verified_page(tmp_path), now=NOW)
    parses.clear()

    again = document_signals(OkfRepository(tmp_path).get("guide"), now=NOW)

    assert first == again
    assert (again.bound, again.trust) == (True, "human-reviewed")
    assert parses == []


def test_a_verification_does_not_outlive_the_content_it_confirms(tmp_path: Path) -> None:
    document = _verified_page(tmp_path)
    assert document_signals(document, now=NOW).bound
    text = document.path.read_text()

    document.path.write_text(text.replace("The text", "Another text"))
    # The document that was read before is outdated, and the page has a new revision.
    for read in (document, OkfRepository(tmp_path).get("guide")):
        signals = document_signals(read, now=NOW)
        assert (signals.bound, signals.trust) == (False, "unverified")

    document.path.write_text(text)
    assert document_signals(document, now=NOW).bound
    document.path.unlink()
    assert not document_signals(document, now=NOW).bound


def test_a_verification_does_not_move_to_a_copy_of_the_page(tmp_path: Path) -> None:
    document = _verified_page(tmp_path)
    assert document_signals(document, now=NOW).bound
    (tmp_path / "copy.md").write_bytes(document.path.read_bytes())

    copy = OkfRepository(tmp_path).get("copy")

    assert copy.digest == document.digest
    assert not document_signals(copy, now=NOW).bound


def test_a_verification_does_not_confirm_a_changed_body_in_memory(tmp_path: Path) -> None:
    document = _verified_page(tmp_path)
    assert document_signals(document, now=NOW).bound

    assert not document_signals(document.model_copy(update={"body": "Else.\n"}), now=NOW).bound
