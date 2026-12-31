# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import os
import stat
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path

import pytest

from bundlewalker.domain import OkfDocument
from bundlewalker.errors import InvalidDocumentError, OkfError
from bundlewalker.okf import repository as repository_module
from bundlewalker.okf.repository import OkfRepository, SkippedDocument
from tests.concepts import write_concept
from tests.other_programs import add_files_of_other_programs


@pytest.fixture
def wiki_root(tmp_path: Path) -> Path:
    root = tmp_path / "wiki"
    write_concept(
        root,
        "topics/typed-agents",
        title="Typed Agents",
        description="Patterns for checked agent workflows.",
        tags=("agents", "typing"),
    )
    write_concept(
        root,
        "topics/python",
        title="Python",
        description="A programming language.",
        tags=("language",),
        body="# Python\n\nTyped agents share a stable signal.\n",
    )
    write_concept(
        root,
        "topics/nested/tools",
        concept_type="Entity",
        title="Tools",
        description="Useful utilities.",
        body="# Tools\n\nA stable signal supports discovery.\n",
    )
    (root / "index.md").write_text("not valid frontmatter", encoding="utf-8")
    (root / "log.md").write_text("also not frontmatter", encoding="utf-8")
    (root / "topics" / "INDEX.md").write_text("reserved", encoding="utf-8")
    return root


def test_scan_ignores_reserved_files_and_returns_concept_id_order(
    wiki_root: Path,
) -> None:
    repository = OkfRepository(wiki_root)

    documents = repository.scan()

    assert list(documents) == [
        "topics/nested/tools",
        "topics/python",
        "topics/typed-agents",
    ]
    assert documents["topics/python"].metadata.title == "Python"


def test_list_returns_only_immediate_concepts(wiki_root: Path) -> None:
    repository = OkfRepository(wiki_root)

    summaries = repository.list("topics")

    assert [summary.concept_id for summary in summaries] == [
        "topics/python",
        "topics/typed-agents",
    ]
    assert summaries[0].type == "Topic"
    assert summaries[0].title == "Python"
    assert summaries[0].description == "A programming language."
    assert summaries[0].tags == ("language",)


def test_children_lists_directories_and_concepts_from_one_scan(
    wiki_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scans = 0
    real_scan = OkfRepository.scan

    def counted_scan(self: OkfRepository) -> dict[str, OkfDocument]:
        nonlocal scans
        scans += 1
        return real_scan(self)

    monkeypatch.setattr(OkfRepository, "scan", counted_scan)
    repository = OkfRepository(wiki_root)

    root = repository.children()
    topics = repository.children("topics")
    nested = repository.children("topics/nested")
    missing = repository.children("entities")

    assert scans == 4
    assert (root.directories, root.concepts) == (("topics",), ())
    assert topics.directories == ("topics/nested",)
    assert [summary.concept_id for summary in topics.concepts] == [
        "topics/python",
        "topics/typed-agents",
    ]
    assert nested.directories == ()
    assert [summary.concept_id for summary in nested.concepts] == ["topics/nested/tools"]
    assert (missing.directories, missing.concepts) == ((), ())


def test_children_names_only_the_next_directory_level(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    write_concept(root, "a/b/c/deep", title="Deep", description="Three levels down.")
    write_concept(root, "a/b2/other", title="Other", description="A sibling branch.")
    write_concept(root, "ab/near", title="Near", description="A name that starts alike.")
    repository = OkfRepository(root)

    assert repository.children().directories == ("a", "ab")
    assert repository.children("a").directories == ("a/b", "a/b2")
    assert repository.children("a/b").directories == ("a/b/c",)
    assert repository.children("a/b").concepts == ()


def test_children_rejects_unsafe_directory(wiki_root: Path) -> None:
    with pytest.raises(OkfError, match="unsafe concept directory"):
        OkfRepository(wiki_root).children("../topics")


def test_get_missing_concept_raises_okf_error(wiki_root: Path) -> None:
    repository = OkfRepository(wiki_root)

    with pytest.raises(OkfError, match="concept not found: topics/missing"):
        repository.get("topics/missing")


def test_list_rejects_unsafe_directory(wiki_root: Path) -> None:
    repository = OkfRepository(wiki_root)

    with pytest.raises(OkfError, match="unsafe concept directory"):
        repository.list("../topics")


def test_scan_rejects_case_folded_path_collisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "wiki"
    write_concept(
        root,
        "topics/first",
        title="Street",
        description="First spelling.",
    )
    write_concept(
        root,
        "topics/second",
        title="Street duplicate",
        description="Second spelling.",
    )
    real_parse_document = repository_module.parse_document_bytes

    def parse_with_colliding_identity(path: Path, relative: Path, content: bytes) -> OkfDocument:
        document = real_parse_document(path, relative, content)
        concept_id = "topics/Straße" if document.concept_id.endswith("first") else "topics/STRASSE"
        return document.model_copy(update={"concept_id": concept_id})

    monkeypatch.setattr(repository_module, "parse_document_bytes", parse_with_colliding_identity)

    with pytest.raises(OkfError, match="case-folded concept path collision"):
        OkfRepository(root).scan()


def test_scan_readable_agrees_with_scan_for_a_valid_bundle(wiki_root: Path) -> None:
    repository = OkfRepository(wiki_root)

    readable = repository.scan_readable()

    assert readable.skipped == ()
    assert list(readable.documents) == list(repository.scan())
    assert readable.documents == repository.scan()


def test_scan_readable_skips_and_names_each_invalid_document(wiki_root: Path) -> None:
    (wiki_root / "topics" / "no-front-matter.md").write_text("# Notes\n", encoding="utf-8")
    (wiki_root / "topics" / "nested" / "bad-yaml.md").write_text(
        "---\ntype: [\n---\n",
        encoding="utf-8",
    )
    (wiki_root / "binary.md").write_bytes(b"---\ntype: Topic\n---\n\xff")
    (wiki_root / "topics" / "impossible-date.md").write_text(
        "---\ntype: Topic\ncreated: !!timestamp 2026-02-30\n---\n",
        encoding="utf-8",
    )
    repository = OkfRepository(wiki_root)

    readable = repository.scan_readable()

    assert list(readable.documents) == [
        "topics/nested/tools",
        "topics/python",
        "topics/typed-agents",
    ]
    assert readable.skipped == (
        SkippedDocument("binary.md", "document is not UTF-8"),
        SkippedDocument("topics/impossible-date.md", "invalid frontmatter"),
        SkippedDocument("topics/nested/bad-yaml.md", "invalid frontmatter"),
    )
    assert [skipped.concept_id for skipped in readable.skipped] == [
        "binary",
        "topics/impossible-date",
        "topics/nested/bad-yaml",
    ]
    with pytest.raises(OkfError):
        repository.scan()


def test_scan_readable_keeps_one_of_two_colliding_documents(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "wiki"
    write_concept(root, "topics/first", title="Street", description="First spelling.")
    write_concept(root, "topics/second", title="Street duplicate", description="Second.")
    real_parse_document = repository_module.parse_document_bytes

    def parse_with_colliding_identity(path: Path, relative: Path, content: bytes) -> OkfDocument:
        document = real_parse_document(path, relative, content)
        concept_id = "topics/Straße" if document.concept_id.endswith("first") else "topics/STRASSE"
        return document.model_copy(update={"concept_id": concept_id})

    monkeypatch.setattr(repository_module, "parse_document_bytes", parse_with_colliding_identity)

    readable = OkfRepository(root).scan_readable()

    assert list(readable.documents) == ["topics/Straße"]
    assert readable.skipped == (
        SkippedDocument(
            "topics/second.md",
            "concept path differs only by case from topics/Straße",
        ),
    )


@contextmanager
def _permissions(path: Path, mode: int) -> Generator[None]:
    before = stat.S_IMODE(path.stat().st_mode)
    path.chmod(mode)
    try:
        yield
    finally:
        path.chmod(before)


needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="the superuser can enter every directory"
)


@needs_permissions
def test_a_directory_that_cannot_be_listed_is_not_passed_over(wiki_root: Path) -> None:
    repository = OkfRepository(wiki_root)

    with _permissions(wiki_root / "topics" / "nested", 0o000):
        for read in (repository.scan, partial(repository.get, "topics/nested/tools")):
            with pytest.raises(InvalidDocumentError, match="cannot list directory"):
                read()
        readable = repository.scan_readable()
        python = repository.get("topics/python")

    assert list(readable.documents) == ["topics/python", "topics/typed-agents"]
    assert readable.skipped == (SkippedDocument("topics/nested", "cannot list directory"),)
    assert python == readable.documents["topics/python"]


@needs_permissions
def test_a_document_in_a_directory_that_cannot_be_entered_is_not_passed_over(
    wiki_root: Path,
) -> None:
    repository = OkfRepository(wiki_root)
    skipped = SkippedDocument("topics/nested/tools.md", "cannot read document")

    with _permissions(wiki_root / "topics" / "nested", 0o400):
        for read in (repository.scan, partial(repository.get, "topics/nested/tools")):
            with pytest.raises(InvalidDocumentError, match="cannot read document"):
                read()
        readable = repository.scan_readable()
        found = repository.find_readable("topics/nested/tools")

    assert list(readable.documents) == ["topics/python", "topics/typed-agents"]
    assert readable.skipped == (skipped,)
    assert found == skipped


@needs_permissions
def test_a_bundle_root_that_cannot_be_listed_is_no_empty_bundle(wiki_root: Path) -> None:
    repository = OkfRepository(wiki_root)

    with _permissions(wiki_root, 0o100):
        for read in (repository.scan, repository.scan_readable):
            with pytest.raises(OkfError, match="bundle root cannot be listed"):
                read()


def test_scan_readable_still_needs_a_bundle_directory(tmp_path: Path) -> None:
    with pytest.raises(OkfError, match="bundle root is not a directory"):
        OkfRepository(tmp_path / "missing").scan_readable()


@pytest.fixture
def parsed_paths(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Record every file that the repository parses."""
    parsed: list[Path] = []
    real_parse_document = repository_module.parse_document

    def recording_parse_document(path: Path, bundle_root: Path) -> OkfDocument:
        parsed.append(path)
        return real_parse_document(path, bundle_root)

    monkeypatch.setattr(repository_module, "parse_document", recording_parse_document)
    return parsed


def _write_case_twins(root: Path, first: str, second: str) -> None:
    """Write two concepts whose IDs differ only by case, or skip where that cannot be done."""
    write_concept(root, first, title="Street", description="First spelling.")
    write_concept(root, second, title="Street duplicate", description="Second spelling.")
    if len(list(root.rglob("*.md"))) != 2:
        pytest.skip("this file system keeps one of two names that differ only by case")


def test_get_reads_only_the_document_it_was_asked_for(
    wiki_root: Path,
    parsed_paths: list[Path],
) -> None:
    repository = OkfRepository(wiki_root)
    expected = repository.scan()["topics/python"]
    parsed_paths.clear()

    document = repository.get("topics/python")

    assert document == expected
    assert parsed_paths == [wiki_root / "topics" / "python.md"]


def test_get_needs_only_its_own_document_to_be_valid(wiki_root: Path) -> None:
    (wiki_root / "topics" / "broken.md").write_text("# Notes\n", encoding="utf-8")

    assert OkfRepository(wiki_root).get("topics/python").metadata.title == "Python"


def test_get_rejects_a_document_that_is_not_valid(wiki_root: Path) -> None:
    broken = wiki_root / "topics" / "broken.md"
    broken.write_text("# Notes\n", encoding="utf-8")

    with pytest.raises(InvalidDocumentError) as caught:
        OkfRepository(wiki_root).get("topics/broken")

    assert (caught.value.problem, caught.value.path) == ("missing frontmatter", broken)


@pytest.mark.parametrize(
    "concept_id",
    [
        "Topics/python",
        "topics/Python",
        "topics/PYTHON",
        "topics//python",
        "topics/python/",
        "./topics/python",
        "topics/./python",
        "topics/python.md",
        "topics",
        "topics/nested",
        "topics/nested/tools/more",
        "",
    ],
)
def test_get_finds_a_concept_only_under_the_id_that_a_scan_gives_it(
    wiki_root: Path,
    concept_id: str,
) -> None:
    repository = OkfRepository(wiki_root)

    assert concept_id not in repository.scan()
    assert repository.find_readable(concept_id) is None
    with pytest.raises(OkfError, match="concept not found"):
        repository.get(concept_id)


@pytest.mark.parametrize("concept_id", ["../topics/python", "/topics/python", "topics/index"])
def test_get_still_refuses_unsafe_and_reserved_ids(wiki_root: Path, concept_id: str) -> None:
    repository = OkfRepository(wiki_root)

    with pytest.raises(OkfError, match=r"unsafe concept id|reserved concept path"):
        repository.get(concept_id)
    with pytest.raises(OkfError, match=r"unsafe concept id|reserved concept path"):
        repository.find_readable(concept_id)


def test_get_finds_a_document_whose_suffix_is_upper_case(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    path = root / "topics" / "Notes.MD"
    path.parent.mkdir(parents=True)
    path.write_text("---\ntype: Topic\ntitle: Notes\n---\n\n# Notes\n", encoding="utf-8")
    repository = OkfRepository(root)

    document = repository.get("topics/Notes")

    assert list(repository.scan()) == ["topics/Notes"]
    assert document == repository.scan()["topics/Notes"]
    assert document.path == path


def test_get_does_not_look_below_a_linked_directory(wiki_root: Path) -> None:
    (wiki_root / "linked").symlink_to(wiki_root / "topics", target_is_directory=True)
    repository = OkfRepository(wiki_root)

    assert "linked/python" not in repository.scan()
    assert repository.find_readable("linked/python") is None
    with pytest.raises(OkfError, match="concept not found: linked/python"):
        repository.get("linked/python")


def test_get_reads_a_linked_file_as_a_scan_does(wiki_root: Path) -> None:
    (wiki_root / "topics" / "alias.md").symlink_to(wiki_root / "topics" / "python.md")
    repository = OkfRepository(wiki_root)

    assert repository.get("topics/alias") == repository.scan()["topics/alias"]


def test_get_refuses_a_linked_file_that_leaves_the_bundle(wiki_root: Path) -> None:
    outside = wiki_root.parent / "outside.md"
    outside.write_text("---\ntype: Topic\n---\n", encoding="utf-8")
    (wiki_root / "topics" / "alias.md").symlink_to(outside)
    repository = OkfRepository(wiki_root)

    with pytest.raises(InvalidDocumentError, match="document escapes bundle"):
        repository.get("topics/alias")
    assert repository.find_readable("topics/alias") == SkippedDocument(
        "topics/alias.md",
        "document escapes bundle",
    )


def test_get_still_needs_a_bundle_directory(tmp_path: Path) -> None:
    repository = OkfRepository(tmp_path / "missing")

    with pytest.raises(OkfError, match="bundle root is not a directory"):
        repository.get("topics/python")
    with pytest.raises(OkfError, match="bundle root is not a directory"):
        repository.find_readable("topics/python")


def test_get_asks_the_whole_bundle_when_concept_names_differ_only_by_case(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wiki"
    _write_case_twins(root, "topics/Straße", "topics/STRASSE")
    repository = OkfRepository(root)

    for concept_id in ("topics/Straße", "topics/STRASSE"):
        with pytest.raises(OkfError, match="case-folded concept path collision"):
            repository.get(concept_id)


def test_get_asks_the_whole_bundle_when_directory_names_differ_only_by_case(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wiki"
    _write_case_twins(root, "Straße/street", "STRASSE/street")
    repository = OkfRepository(root)

    for concept_id in ("Straße/street", "STRASSE/street"):
        with pytest.raises(OkfError, match="case-folded concept path collision"):
            repository.get(concept_id)


@pytest.mark.parametrize(
    ("directory", "twin"),
    [("topics", "PYTHON.md"), ("topics", "Python.MD"), ("", "Topics")],
    ids=["concept name", "concept name and suffix", "directory name"],
)
def test_a_name_that_differs_only_by_case_sends_the_lookup_to_a_whole_scan(
    wiki_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    directory: str,
    twin: str,
) -> None:
    """Works on a file system that cannot hold both names: the listing is what is faked."""
    real_listdir = os.listdir
    scans: list[str] = []

    def names_with_a_twin(listed: Path) -> list[str]:
        names = real_listdir(listed)
        return [*names, twin] if listed == wiki_root / directory else names

    def counted(name: str) -> None:
        real = getattr(OkfRepository, name)

        def counting(self: OkfRepository) -> object:
            scans.append(name)
            return real(self)

        monkeypatch.setattr(OkfRepository, name, counting)

    monkeypatch.setattr(repository_module.os, "listdir", names_with_a_twin)
    counted("scan")
    counted("scan_readable")
    repository = OkfRepository(wiki_root)

    assert repository.get("topics/python").metadata.title == "Python"
    assert scans == ["scan"]
    found = repository.find_readable("topics/python")
    assert isinstance(found, OkfDocument)
    assert found.metadata.title == "Python"
    assert scans == ["scan", "scan_readable"]
    assert repository.get("topics/nested/tools").metadata.title == "Tools"
    assert len(scans) == (3 if directory == "" else 2)


def test_find_readable_reads_only_the_document_it_was_asked_for(
    wiki_root: Path,
    parsed_paths: list[Path],
) -> None:
    (wiki_root / "topics" / "broken.md").write_text("# Notes\n", encoding="utf-8")
    repository = OkfRepository(wiki_root)

    found = repository.find_readable("topics/python")
    broken = repository.find_readable("topics/broken")
    missing = repository.find_readable("topics/missing")

    assert isinstance(found, OkfDocument)
    assert found.metadata.title == "Python"
    assert broken is None
    assert missing is None
    assert parsed_paths == [
        wiki_root / "topics" / "python.md",
        wiki_root / "topics" / "broken.md",
    ]


@pytest.mark.parametrize(
    ("first", "second"),
    [("topics/Straße", "topics/STRASSE"), ("Straße/street", "STRASSE/street")],
    ids=["concept names", "directory names"],
)
def test_find_readable_agrees_with_a_whole_scan(
    wiki_root: Path,
    first: str,
    second: str,
) -> None:
    (wiki_root / "topics" / "no-front-matter.md").write_text("# Notes\n", encoding="utf-8")
    (wiki_root / "binary.md").write_bytes(b"---\ntype: Topic\n---\n\xff")
    write_concept(wiki_root, first, title="Street", description="First spelling.")
    write_concept(wiki_root, second, title="Street duplicate", description="Second.")
    repository = OkfRepository(wiki_root)
    readable = repository.scan_readable()
    skipped = {entry.concept_id: entry for entry in readable.skipped}

    assert len(readable.documents) >= 4
    assert len(skipped) >= 1
    for concept_id, document in readable.documents.items():
        assert repository.find_readable(concept_id) == document
    for concept_id, entry in skipped.items():
        assert repository.find_readable(concept_id) == entry


def test_what_other_programs_keep_in_a_wiki_is_not_a_concept(wiki_root: Path) -> None:
    add_files_of_other_programs(wiki_root)
    repository = OkfRepository(wiki_root)
    concepts = ["topics/nested/tools", "topics/python", "topics/typed-agents"]

    assert list(repository.scan()) == concepts
    readable = repository.scan_readable()
    assert list(readable.documents) == concepts
    assert readable.skipped == ()
    assert repository.children().directories == ("topics",)
    assert [summary.concept_id for summary in repository.list("topics")] == concepts[1:]


@pytest.mark.parametrize(
    "concept_id",
    [
        ".trash/old-note",
        ".obsidian/plugins/dataview/README",
        "topics/._agents",
        "topics/.#agents",
    ],
)
def test_a_file_of_another_program_cannot_be_read_as_a_concept(
    wiki_root: Path,
    concept_id: str,
) -> None:
    add_files_of_other_programs(wiki_root)
    repository = OkfRepository(wiki_root)

    assert repository.find_readable(concept_id) is None
    with pytest.raises(OkfError, match="concept not found"):
        repository.get(concept_id)


def test_a_scan_does_not_look_into_the_directories_of_other_programs(
    wiki_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_files_of_other_programs(wiki_root)
    listed: list[str] = []
    original_scandir = os.scandir

    def recording_scandir(path: str | os.PathLike[str]) -> object:
        listed.append(Path(path).relative_to(wiki_root).as_posix())
        return original_scandir(path)

    monkeypatch.setattr(os, "scandir", recording_scandir)

    OkfRepository(wiki_root).scan()

    assert sorted(listed) == [".", "topics", "topics/nested"]


@pytest.mark.parametrize(
    "concept_id",
    ["topics\x00/python", "topics/py\x00thon", "\ud800/python", "topics/\udfff"],
)
def test_an_id_that_no_file_system_takes_is_unsafe(wiki_root: Path, concept_id: str) -> None:
    """Asking the operating system for such a name fails with an error that is no ``OSError``."""
    repository = OkfRepository(wiki_root)

    with pytest.raises(OkfError, match="unsafe concept id"):
        repository.get(concept_id)
    with pytest.raises(OkfError, match="unsafe concept id"):
        repository.find_readable(concept_id)


@pytest.mark.parametrize("directory", ["topics\x00", "\ud800"])
def test_a_directory_that_no_file_system_takes_is_unsafe(wiki_root: Path, directory: str) -> None:
    with pytest.raises(OkfError, match="unsafe concept directory"):
        OkfRepository(wiki_root).children(directory)


@pytest.mark.parametrize("tolerant", [False, True])
def test_scan_uses_checked_directory_for_regular_pages(
    wiki_root: Path, monkeypatch: pytest.MonkeyPatch, tolerant: bool
) -> None:
    repo = OkfRepository(wiki_root)
    expected = repo.scan()
    resolve = Path.resolve

    def checked(path: Path, *, strict: bool = False) -> Path:
        assert path.suffix != ".md", "a regular file must be opened through its parent"
        return resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", checked)
    assert (repo.scan_readable().documents if tolerant else repo.scan()) == expected
    page = wiki_root / "topics/python.md"
    page.write_bytes(page.read_bytes().replace(b"Python", b"Pytest"))
    current = repo.scan_readable().documents if tolerant else repo.scan()
    assert current["topics/python"].metadata.title == "Pytest"


def test_strict_scan_stops_between_batches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import threading

    from bundlewalker.cancellation import stop_requested

    for i in range(130):
        (tmp_path / f"{i}.md").write_text("---\ntype: Topic\ntitle: Page\n---\nBody\n")
    original = repository_module.parse_document_bytes
    signal = threading.Event()
    reads = 0

    def parse(path: Path, relative: Path, content: bytes) -> OkfDocument:
        nonlocal reads
        reads += 1
        signal.set()
        return original(path, relative, content)

    monkeypatch.setattr(repository_module, "parse_document_bytes", parse)
    token = stop_requested.set(signal)
    try:
        with pytest.raises(asyncio.CancelledError):
            OkfRepository(tmp_path).scan()
    finally:
        stop_requested.reset(token)
    assert 0 < reads <= 64


@pytest.mark.parametrize("stage", ["listing", "stat"])
def test_readable_scan_stops_during_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    import asyncio
    import threading

    from bundlewalker.cancellation import stop_requested

    for i in range(130):
        (tmp_path / f"{i}.md").touch()
    signal = threading.Event()
    inspected = 0
    from bundlewalker.okf import tree

    def visit() -> None:
        nonlocal inspected
        signal.set()
        inspected += 1

    if stage == "stat":
        original = Path.lstat

        def inspect(path: Path) -> os.stat_result:
            if path.suffix == ".md":
                visit()
            return original(path)

        monkeypatch.setattr(Path, "lstat", inspect)
    else:

        def skip(name: str) -> bool:
            visit()
            return False

        monkeypatch.setattr(tree, "belongs_to_another_program", skip)

    token = stop_requested.set(signal)
    try:
        with pytest.raises(asyncio.CancelledError):
            OkfRepository(tmp_path).scan_readable()
    finally:
        stop_requested.reset(token)
    assert 0 < inspected <= 64
