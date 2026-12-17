# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import pytest

from bundlewalker.paths import (
    belongs_to_another_program,
    can_name_a_file,
    is_os_metadata_name,
    normalize_workspace_config_path,
    paths_overlap,
    relative_parts,
)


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


@pytest.mark.parametrize(
    ("value", "parts"),
    [
        ("a", ("a",)),
        ("topics/agents", ("topics", "agents")),
        ("a/b/c/d", ("a", "b", "c", "d")),
        ("a/.b", ("a", ".b")),
        ("...", ("...",)),
        ("a/..b", ("a", "..b")),
        ("a b/\u00e4", ("a b", "\u00e4")),
        # A file system holds such names, so a path may have them. A concept ID may not.
        ("a\\b", ("a\\b",)),
        ("a\nb", ("a\nb",)),
        ("C:a", ("C:a",)),
    ],
)
def test_a_relative_path_in_its_normal_form_has_parts(value: str, parts: tuple[str, ...]) -> None:
    assert relative_parts(value) == parts


@pytest.mark.parametrize(
    "value",
    [
        "",
        ".",
        "..",
        "/",
        "/a",
        "//a",
        "a/",
        "a//b",
        "a/./b",
        "./a",
        "a/.",
        "a/..",
        "../a",
        "a/../b",
    ],
)
def test_a_path_that_is_absolute_or_not_in_its_normal_form_has_none(value: str) -> None:
    assert relative_parts(value) is None


@pytest.mark.parametrize("value", ["a\x00b", "a/\x00", "\x00", "\ud800/a", "a/\udfff"])
def test_text_that_no_file_system_takes_is_no_path(value: str) -> None:
    """The operating system refuses such text with an error that is no ``OSError``."""
    assert not can_name_a_file(value)
    assert relative_parts(value) is None
    assert normalize_workspace_config_path(value) is None


def test_a_file_name_that_is_no_text_is_still_a_path() -> None:
    """A directory listing gives a name that is not UTF-8 as escaped bytes, and it opens."""
    name = b"caf\xe9".decode("utf-8", errors="surrogateescape")

    assert can_name_a_file(name)
    assert relative_parts(f"topics/{name}") == ("topics", name)


@pytest.mark.parametrize(
    ("value", "normalized"),
    [
        ("wiki", "wiki"),
        ("store/wiki", "store/wiki"),
        ("archive/", "archive"),
        ("./wiki", "wiki"),
        ("store//wiki", "store/wiki"),
    ],
)
def test_a_configured_path_is_brought_into_its_normal_form(value: str, normalized: str) -> None:
    assert normalize_workspace_config_path(value) == normalized
    assert relative_parts(normalized) is not None


@pytest.mark.parametrize("value", ["", ".", "/wiki", "../wiki", "store/../../wiki", 7, None])
def test_a_configured_path_that_could_leave_the_workspace_is_refused(value: object) -> None:
    assert normalize_workspace_config_path(value) is None


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("wiki", "wiki"),
        ("wiki", "wiki/raw"),
        ("a/b", "a/b/c/d"),
        ("Wiki", "wiki/raw"),
        ("gr\u00f6\u00dfe", "GRO\u0308SSE"),
    ],
)
def test_paths_overlap_where_one_is_or_holds_the_other(first: str, second: str) -> None:
    assert paths_overlap(first, second)
    assert paths_overlap(second, first)


@pytest.mark.parametrize(
    ("first", "second"),
    [("wiki", "raw"), ("wiki", "wiki-raw"), ("a/wiki", "a/raw"), ("wiki", "raw/wiki")],
)
def test_paths_beside_each_other_do_not_overlap(first: str, second: str) -> None:
    assert not paths_overlap(first, second)
    assert not paths_overlap(second, first)
