# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from pathlib import Path

import pytest

from scripts import check_reference as reference


def test_reference_drift_is_an_error(tmp_path: Path) -> None:
    target = tmp_path / "reference.md"
    target.write_text("obsolete\n")
    with pytest.raises(ValueError, match="stale"):
        reference.compare(target, "new\n")
    assert target.read_text() == "obsolete\n"


def test_invalid_guide_anchor(tmp_path: Path) -> None:
    page = tmp_path / "guide.md"
    page.write_text("# About\n[link](#absent)\n")
    with pytest.raises(ValueError, match="absent"):
        reference.links([page])


def test_guide_example_is_data_only() -> None:
    with pytest.raises(ValueError, match="example"):
        reference.example(
            "<!-- qualification-example -->\n" + chr(96) * 3 + "bash\nunknown\n" + chr(96) * 3
        )


def test_policy_fixture_uses_live_decisions(tmp_path: Path) -> None:
    rows = reference.policy(tmp_path)
    assert "| Draft | Yes | No | No |" in rows
    assert "| Verified original | Yes | Yes | Yes |" in rows
    assert "| Changed original | Yes | No | No |" in rows


def test_generated_reference_uses_registered_commands() -> None:
    lines = "\n".join(reference.cli())
    assert "bundlewalker review discard" in lines and "--refresh" in lines
