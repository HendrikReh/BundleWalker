# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path, PurePath
from urllib.parse import unquote

import pytest

from bundlewalker.okf.derived import (
    prepend_log_entry,
    regenerate_indexes,
    split_bundle_metadata,
    tree_diff,
)
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.markdown import extract_links
from tests.other_programs import add_files_of_other_programs


def _write_concept(
    root: Path,
    concept_id: str,
    *,
    title: str,
    description: str,
    suffix: str = ".md",
) -> None:
    path = root / f"{concept_id}{suffix}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\ntype: Topic\ntitle: {title}\ndescription: {description}\ntags: []\n---\n\n# Notes\n",
        encoding="utf-8",
    )


def test_regenerate_indexes_creates_stable_okf_navigation(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    _write_concept(
        root,
        "root-note",
        title="Root Note",
        description="A top-level concept.",
    )
    _write_concept(
        root,
        "topics/zulu",
        title="Zulu",
        description="Sorted second by ID.",
    )
    _write_concept(
        root,
        "topics/alpha",
        title="Alpha",
        description="Sorted first by ID.",
    )
    _write_concept(
        root,
        "topics/nested/deep",
        title="Deep",
        description="Nested concept.",
    )
    (root / "entities").mkdir()
    (root / "topics" / "index.md").write_text("stale", encoding="utf-8")

    regenerate_indexes(root)

    assert (root / "index.md").read_text(encoding="utf-8") == (
        "# Knowledge Index\n\n"
        "## Directories\n\n"
        "* [Entities](entities/index.md) - Browse Entities concepts.\n"
        "* [Topics](topics/index.md) - Browse Topics concepts.\n\n"
        "## Concepts\n\n"
        "* [Root Note](root-note.md) - A top-level concept.\n"
    )
    assert (root / "topics" / "index.md").read_text(encoding="utf-8") == (
        "# Topics\n\n"
        "## Directories\n\n"
        "* [Nested](nested/index.md) - Browse Nested concepts.\n\n"
        "## Concepts\n\n"
        "* [Alpha](alpha.md) - Sorted first by ID.\n"
        "* [Zulu](zulu.md) - Sorted second by ID.\n"
    )
    assert (root / "topics" / "nested" / "index.md").read_text(encoding="utf-8") == (
        "# Nested\n\n## Concepts\n\n* [Deep](deep.md) - Nested concept.\n"
    )
    assert (root / "entities" / "index.md").read_text(encoding="utf-8") == ("# Entities\n")
    assert "---" not in (root / "index.md").read_text(encoding="utf-8")


def test_regenerate_indexes_keeps_bundle_metadata_byte_for_byte(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    _write_concept(
        root,
        "root-note",
        title="Root Note",
        description="A top-level concept.",
    )
    bundle_metadata = (
        "---\n"
        'okf_version: "0.3"\n'
        "title:   Acme retail analytics\n"
        "license: CC-BY-4.0   # reviewed by legal\n"
        "x-acme-owner: [data, platform]\n"
        "---\n"
    )
    (root / "index.md").write_text(f"{bundle_metadata}\n# Stale listing\n", encoding="utf-8")
    expected = (
        f"{bundle_metadata}\n"
        "# Knowledge Index\n\n"
        "## Concepts\n\n"
        "* [Root Note](root-note.md) - A top-level concept.\n"
    )

    regenerate_indexes(root)

    assert (root / "index.md").read_text(encoding="utf-8") == expected

    regenerate_indexes(root)

    assert (root / "index.md").read_text(encoding="utf-8") == expected


def test_regenerate_indexes_terminates_a_final_bundle_metadata_delimiter(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    (root / "index.md").write_text('---\nokf_version: "0.3"\n---', encoding="utf-8")

    regenerate_indexes(root)

    assert (root / "index.md").read_text(encoding="utf-8") == (
        '---\nokf_version: "0.3"\n---\n\n# Knowledge Index\n'
    )


def test_regenerate_indexes_replaces_an_unterminated_root_block(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    (root / "index.md").write_text("---\ntitle: never closed\n", encoding="utf-8")

    regenerate_indexes(root)

    assert (root / "index.md").read_text(encoding="utf-8") == "# Knowledge Index\n"


def test_regenerate_indexes_replaces_a_root_index_that_is_not_text(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    (root / "index.md").write_bytes(b"---\ntitle: \xff\n---\n\n# Knowledge Index\n")

    regenerate_indexes(root)

    assert (root / "index.md").read_text(encoding="utf-8") == "# Knowledge Index\n"


@pytest.mark.skipif(os.geteuid() == 0, reason="the superuser can read every file")
def test_regenerate_indexes_does_not_replace_a_root_index_that_it_cannot_read(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    index = root / "index.md"
    index.write_text("---\nlicense: CC-BY-4.0\n---\n\n# Knowledge Index\n", encoding="utf-8")
    before = index.read_bytes()
    index.chmod(0o200)

    with pytest.raises(PermissionError):
        regenerate_indexes(root)

    index.chmod(0o600)
    assert index.read_bytes() == before


def test_regenerate_indexes_never_keeps_frontmatter_below_the_bundle_root(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wiki"
    _write_concept(
        root,
        "topics/alpha",
        title="Alpha",
        description="A nested concept.",
    )
    (root / "topics" / "index.md").write_text(
        "---\ntitle: Not bundle metadata\n---\n\n# Topics\n",
        encoding="utf-8",
    )

    regenerate_indexes(root)

    assert (root / "topics" / "index.md").read_text(encoding="utf-8") == (
        "# Topics\n\n## Concepts\n\n* [Alpha](alpha.md) - A nested concept.\n"
    )


def test_the_work_on_indexes_grows_with_the_bundle_and_not_with_its_square(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = 0
    parent = PurePath.parent

    def counting(path: PurePath) -> PurePath:
        nonlocal asked
        asked += 1
        return parent.__get__(path)

    monkeypatch.setattr(PurePath, "parent", property(counting))

    def work(folders: int) -> tuple[int, int]:
        nonlocal asked
        root = tmp_path / str(folders)
        for number in range(folders):
            _write_concept(root, f"topics/{number}/page", title="Page", description="One.")
        asked = 0
        regenerate_indexes(root)
        regenerated, asked = asked, 0
        assert not has_errors(lint_bundle(root))
        return regenerated, asked

    for few, many in zip(work(20), work(80), strict=True):
        # Four times as many folders, each with one page.
        assert many < 6 * few


def test_split_bundle_metadata_returns_the_verbatim_block_and_the_rest() -> None:
    assert split_bundle_metadata('---\r\nokf_version: "0.3"\r\n---\r\n\r\n# Index\r\n') == (
        '---\r\nokf_version: "0.3"\r\n---\r\n',
        "\r\n# Index\r\n",
    )
    assert split_bundle_metadata("# Index\n\n---\n") == ("", "# Index\n\n---\n")
    assert split_bundle_metadata("") == ("", "")


def test_regenerate_indexes_preserves_and_encodes_real_targets(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    _write_concept(
        root,
        "topics/Case File",
        title=r"Case [Name] \ Guide",
        description="A mixed-case suffix.",
        suffix=".MD",
    )
    _write_concept(
        root,
        "topics/More [Notes]/Deep File",
        title="Deep File",
        description="A nested mixed-case suffix.",
        suffix=".Md",
    )

    regenerate_indexes(root)

    topics_index_path = root / "topics" / "index.md"
    topics_index = topics_index_path.read_text(encoding="utf-8")
    topics_targets = extract_links(topics_index)
    assert topics_targets == (
        "More%20%5BNotes%5D/index.md",
        "Case%20File.MD",
    )
    assert r"[Case \[Name\] \\ Guide](Case%20File.MD)" in topics_index
    for target in topics_targets:
        assert (topics_index_path.parent / unquote(target)).exists()

    nested_index_path = root / "topics" / "More [Notes]" / "index.md"
    nested_targets = extract_links(nested_index_path.read_text(encoding="utf-8"))
    assert nested_targets == ("Deep%20File.Md",)
    assert (nested_index_path.parent / unquote(nested_targets[0])).exists()


def test_prepend_log_entry_creates_newest_date_first(tmp_path: Path) -> None:
    root = tmp_path / "wiki"

    prepend_log_entry(
        root,
        "Initialized the workspace.",
        date=datetime(2026, 7, 14, 10, tzinfo=UTC),
        kind="Initialization",
    )
    prepend_log_entry(
        root,
        "Added agent notes.",
        date=datetime(2026, 7, 15, 9, tzinfo=UTC),
    )

    assert (root / "log.md").read_text(encoding="utf-8") == (
        "# Knowledge Update Log\n\n"
        "## 2026-07-15\n\n"
        "* **Update**: Added agent notes.\n\n"
        "## 2026-07-14\n\n"
        "* **Initialization**: Initialized the workspace.\n"
    )


def test_prepend_log_entry_inserts_same_day_entry_first(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    date = datetime(2026, 7, 15, 9, tzinfo=UTC)
    prepend_log_entry(root, "First update.", date=date)

    prepend_log_entry(
        root,
        "Later synthesis.",
        date=datetime(2026, 7, 15, 17, tzinfo=UTC),
        kind="Synthesis",
    )

    assert (root / "log.md").read_text(encoding="utf-8") == (
        "# Knowledge Update Log\n\n"
        "## 2026-07-15\n\n"
        "* **Synthesis**: Later synthesis.\n"
        "* **Update**: First update.\n"
    )


def test_prepend_log_entry_keeps_what_was_written_by_hand(tmp_path: Path) -> None:
    """Only headings and lines that began with an asterisk were kept; all else was dropped."""
    root = tmp_path / "wiki"
    root.mkdir()
    (root / "log.md").write_text(
        "# What happened in this wiki\n\n"
        "Kept by Dana and BundleWalker.\n\n"
        "## 2026-07-15\n\n"
        "Moved all meeting notes into one topic:\n\n"
        "- weekly notes\n"
        "- planning notes\n\n"
        "* **Update**: Added agent notes\n"
        "  from the second workshop.\n\n"
        "## 2026-07-14\n"
        "* **Initialization**: Initialized the workspace.\n\n"
        "[workshop]: https://example.com/workshop\n",
        encoding="utf-8",
    )

    prepend_log_entry(root, "Same day.", date=datetime(2026, 7, 15, tzinfo=UTC))
    prepend_log_entry(root, "A day later.", date=datetime(2026, 7, 16, tzinfo=UTC))

    assert (root / "log.md").read_text(encoding="utf-8") == (
        "# What happened in this wiki\n\n"
        "Kept by Dana and BundleWalker.\n\n"
        "## 2026-07-16\n\n"
        "* **Update**: A day later.\n\n"
        "## 2026-07-15\n\n"
        "* **Update**: Same day.\n\n"
        "Moved all meeting notes into one topic:\n\n"
        "- weekly notes\n"
        "- planning notes\n\n"
        "* **Update**: Added agent notes\n"
        "  from the second workshop.\n\n"
        "## 2026-07-14\n\n"
        "* **Initialization**: Initialized the workspace.\n\n"
        "[workshop]: https://example.com/workshop\n"
    )


def test_prepend_log_entry_keeps_a_log_without_dates(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    (root / "log.md").write_text("Started this wiki in spring.", encoding="utf-8")

    prepend_log_entry(root, "Added notes.", date=datetime(2026, 7, 15, tzinfo=UTC))

    assert (root / "log.md").read_text(encoding="utf-8") == (
        "Started this wiki in spring.\n\n## 2026-07-15\n\n* **Update**: Added notes.\n"
    )


def test_prepend_log_entry_puts_dates_in_order_with_all_that_is_below_them(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    (root / "log.md").write_text(
        "# Knowledge Update Log\n\n"
        "## 2026-07-13\n\nOldest.\n\n"
        "## 2026-07-16  \n\n"
        "## 2026-07-14\n\nMiddle.\n",
        encoding="utf-8",
    )

    prepend_log_entry(root, "Added notes.", date=datetime(2026, 7, 15, tzinfo=UTC))

    assert (root / "log.md").read_text(encoding="utf-8") == (
        "# Knowledge Update Log\n\n"
        "## 2026-07-16\n\n"
        "## 2026-07-15\n\n* **Update**: Added notes.\n\n"
        "## 2026-07-14\n\nMiddle.\n\n"
        "## 2026-07-13\n\nOldest.\n"
    )


def test_tree_diff_uses_wiki_paths_and_stable_file_order(tmp_path: Path) -> None:
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "a-deleted.md").write_text("gone\n", encoding="utf-8")
    (old / "m-changed.md").write_text("before\n", encoding="utf-8")
    (new / "m-changed.md").write_text("after\n", encoding="utf-8")
    (new / "z-created.md").write_text("new\n", encoding="utf-8")

    diff = tree_diff(old, new)

    assert diff.index("--- wiki/a-deleted.md") < diff.index("--- wiki/m-changed.md")
    assert diff.index("--- wiki/m-changed.md") < diff.index("--- /dev/null")
    assert "+++ /dev/null" in diff
    assert "--- /dev/null\n+++ wiki/z-created.md" in diff
    assert "-before\n+after\n" in diff


def test_tree_diff_preserves_crlf_changes(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "index.md").write_bytes(b"Index\r\n")
    (new / "index.md").write_bytes(b"Index\n")
    assert "-Index\r\n+Index\n" in tree_diff(old, new)


def test_tree_diff_ignores_unchanged_files(tmp_path: Path) -> None:
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "same.md").write_text("same\n", encoding="utf-8")
    (new / "same.md").write_text("same\n", encoding="utf-8")

    assert tree_diff(old, new) == ""


def test_tree_diff_separates_replacement_lines_without_final_newlines(
    tmp_path: Path,
) -> None:
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "changed.md").write_text("before", encoding="utf-8")
    (new / "changed.md").write_text("after", encoding="utf-8")

    diff = tree_diff(old, new)

    assert ("-before\n\\ No newline at end of file\n+after\n\\ No newline at end of file\n") in diff
    assert "-before+after" not in diff


def test_tree_diff_reports_adding_only_the_final_newline(tmp_path: Path) -> None:
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "changed.md").write_text("same", encoding="utf-8")
    (new / "changed.md").write_text("same\n", encoding="utf-8")

    diff = tree_diff(old, new)

    assert "-same\n\\ No newline at end of file\n+same\n" in diff


def test_tree_diff_reports_removing_only_the_final_newline(tmp_path: Path) -> None:
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "changed.md").write_text("same\n", encoding="utf-8")
    (new / "changed.md").write_text("same", encoding="utf-8")

    diff = tree_diff(old, new)

    assert "-same\n+same\n\\ No newline at end of file\n" in diff


def test_regenerate_indexes_leaves_the_directories_of_other_programs_alone(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wiki"
    _write_concept(root, "topics/agents", title="Agents", description="Tool-using systems.")
    added = add_files_of_other_programs(root)

    regenerate_indexes(root)

    assert sorted(path.relative_to(root).as_posix() for path in root.rglob("index.md")) == [
        "index.md",
        "topics/index.md",
    ]
    assert (root / "index.md").read_text(encoding="utf-8") == (
        "# Knowledge Index\n\n## Directories\n\n"
        "* [Topics](topics/index.md) - Browse Topics concepts.\n"
    )
    assert (root / "topics" / "index.md").read_text(encoding="utf-8") == (
        "# Topics\n\n## Concepts\n\n* [Agents](agents.md) - Tool-using systems.\n"
    )
    for relative, content in added.items():
        assert (root / relative).read_bytes() == content


def test_tree_diff_passes_over_what_other_programs_keep_in_a_wiki(tmp_path: Path) -> None:
    old = tmp_path / "old"
    new = tmp_path / "new"
    _write_concept(old, "topics/agents", title="Agents", description="Tool-using systems.")
    _write_concept(new, "topics/agents", title="Agents", description="Tool-using systems.")
    add_files_of_other_programs(old)
    (old / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
    (new / ".obsidian").mkdir()
    (new / ".obsidian" / "app.json").write_text("{}\n", encoding="utf-8")

    assert tree_diff(old, new) == ""
