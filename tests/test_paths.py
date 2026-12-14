# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import pytest

from bundlewalker.paths import belongs_to_another_program, is_os_metadata_name


@pytest.mark.parametrize(
    "name",
    [
        ".DS_Store",
        ".obsidian",
        ".git",
        ".gitignore",
        ".trash",
        ".stfolder",
        "._agents.md",
        ".agents.md.swp",
        ".#agents.md",
        ".hidden.md",
        "Thumbs.db",
        "desktop.ini",
    ],
)
def test_a_hidden_name_and_an_operating_system_file_belong_to_another_program(name: str) -> None:
    assert belongs_to_another_program(name)


@pytest.mark.parametrize(
    "name",
    [
        "agents.md",
        "index.md",
        "log.md",
        "topics",
        "a.b.md",
        "agents.md~",
        "README",
        "-",
        "_draft.md",
    ],
)
def test_any_other_name_is_part_of_the_wiki(name: str) -> None:
    assert not belongs_to_another_program(name)


def test_not_every_hidden_name_is_an_operating_system_file() -> None:
    assert is_os_metadata_name(".DS_Store")
    assert is_os_metadata_name("._agents.md")
    assert not is_os_metadata_name(".obsidian")
