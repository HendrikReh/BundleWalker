# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import hashlib
import tracemalloc
from collections.abc import Callable
from pathlib import Path

import pytest

import bundlewalker.workspace as workspace_module
from bundlewalker.compatibility import read_workspace_format_version
from bundlewalker.conventions import ConventionsStyle, load_conventions
from bundlewalker.errors import ConfigurationError, UsageError, WorkspaceError
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.workspace import (
    DEFAULT_CONFIG_TEXT,
    Workspace,
    discover_workspace,
    initialize_workspace,
    load_inline_source,
    load_raw_source,
    load_workspace_config,
    parse_workspace_config,
    stable_source_paths,
)


def _write_source_concept(
    workspace_root: Path,
    *,
    concept_id: str,
    digest: str,
    raw_path: str,
) -> None:
    path = workspace_root / "wiki" / f"{concept_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "---\n"
        "type: Source\n"
        "title: Existing source\n"
        "description: An existing immutable source.\n"
        f"resource: urn:bundlewalker:source:sha256:{digest}\n"
        f"source_sha256: {digest}\n"
        f"raw_path: {raw_path}\n"
        "tags: []\n"
        "---\n\n"
        "# Existing source\n",
        encoding="utf-8",
    )
    regenerate_indexes(workspace_root / "wiki")


def test_initialize_writes_exact_default_config_and_discovery_walks_upward(
    tmp_path: Path,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    nested = workspace.wiki_dir / "topics" / "nested"
    nested.mkdir()

    discovered = discover_workspace(nested)

    assert (workspace.root / "bundlewalker.toml").read_text(encoding="utf-8") == (
        DEFAULT_CONFIG_TEXT
    )
    assert workspace.conventions_file.read_text(encoding="utf-8") == load_conventions(
        ConventionsStyle.DEFAULT
    )
    assert discovered == workspace
    assert discovered.config.version == 1
    assert discovered.config.max_source_characters == 100_000


def test_initialize_declares_the_okf_version_in_the_root_index(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    assert (workspace.wiki_dir / "index.md").read_text(encoding="utf-8") == (
        '---\nokf_version: "0.3"\n---\n\n'
        "# Knowledge Index\n\n"
        "## Directories\n\n"
        "* [Entities](entities/index.md) - Browse Entities concepts.\n"
        "* [Sources](sources/index.md) - Browse Sources concepts.\n"
        "* [Syntheses](syntheses/index.md) - Browse Syntheses concepts.\n"
        "* [Topics](topics/index.md) - Browse Topics concepts.\n"
    )
    assert (workspace.wiki_dir / "topics" / "index.md").read_text(encoding="utf-8") == "# Topics\n"
    assert lint_bundle(workspace.wiki_dir, workspace) == []


@pytest.mark.parametrize("style", list(ConventionsStyle))
def test_initialize_writes_selected_conventions_and_remains_lint_clean(
    tmp_path: Path,
    style: ConventionsStyle,
) -> None:
    workspace = initialize_workspace(
        tmp_path / style.value,
        conventions_style=style,
    )

    assert workspace.conventions_file.read_text(encoding="utf-8") == load_conventions(style)
    assert not has_errors(lint_bundle(workspace.wiki_dir, workspace))


@pytest.mark.parametrize("preexisting_root", [False, True])
def test_initialize_rolls_back_a_conventions_loader_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    preexisting_root: bool,
) -> None:
    root = tmp_path / "knowledge"
    if preexisting_root:
        root.mkdir()
    sibling = tmp_path / "keep.txt"
    sibling.write_text("keep", encoding="utf-8")

    def fail_loader(_style: ConventionsStyle) -> str:
        raise WorkspaceError("could not load conventions style: research-agent")

    monkeypatch.setattr(workspace_module, "load_conventions", fail_loader)

    with pytest.raises(WorkspaceError, match="could not load conventions style"):
        initialize_workspace(
            root,
            conventions_style=ConventionsStyle.RESEARCH_AGENT,
        )

    if preexisting_root:
        assert root.is_dir()
        assert list(root.iterdir()) == []
    else:
        assert not root.exists()
    assert sibling.read_text(encoding="utf-8") == "keep"


def test_discovery_rejects_paths_outside_a_workspace(tmp_path: Path) -> None:
    with pytest.raises(WorkspaceError, match=r"bundlewalker\.toml"):
        discover_workspace(tmp_path)


def test_initialize_preserves_a_folder_created_by_another_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path.resolve() / "new"
    mkdir = Path.mkdir

    def competing_mkdir(
        path: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False
    ) -> None:
        if path == target:
            mkdir(path)
            (path / "keep").write_bytes(b"other process")
        mkdir(path, mode, parents, exist_ok)

    monkeypatch.setattr(Path, "mkdir", competing_mkdir)
    with pytest.raises(WorkspaceError):
        initialize_workspace(target)
    assert (target / "keep").read_bytes() == b"other process"


@pytest.mark.parametrize("occupied", ["bundlewalker.toml", "conventions.md", "raw", "wiki"])
def test_initialize_does_not_replace_a_concurrent_write_in_an_empty_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, occupied: str
) -> None:
    target = tmp_path / "empty"
    target.mkdir()

    def concurrent_write(style: ConventionsStyle) -> str:
        (target / occupied).write_bytes(b"keep")
        return load_conventions(style)

    monkeypatch.setattr(workspace_module, "load_conventions", concurrent_write)
    with pytest.raises(WorkspaceError):
        initialize_workspace(target)
    assert list(target.iterdir()) == [target / occupied]
    assert (target / occupied).read_bytes() == b"keep"


def test_initialize_refuses_a_link_that_leads_to_itself(tmp_path: Path) -> None:
    target = tmp_path / "knowledge"
    target.symlink_to(target)

    with pytest.raises(UsageError, match="new or empty directory"):
        initialize_workspace(target)

    assert target.is_symlink()


def test_workspace_configuration_has_a_bounded_parser(tmp_path: Path) -> None:
    root = tmp_path / "knowledge"
    root.mkdir()
    config = root / "bundlewalker.toml"
    config.write_bytes(b"#" * (workspace_module.MAX_WORKSPACE_CONFIG_BYTES + 1))

    with pytest.raises(ConfigurationError, match="supported size"):
        discover_workspace(root)


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        ("version = 2", "version must be 1"),
        ("version = true", "version must be 1"),
        ("version = 1.0", "version must be 1"),
        ("max_source_characters = 0", "max_source_characters must be a positive integer"),
        ("max_source_characters = true", "max_source_characters must be a positive integer"),
        ('max_source_characters = "9"', "max_source_characters must be a positive integer"),
        ("wiki_dir = 1", "wiki_dir must be a safe workspace-relative path"),
        ('raw_dir = "../raw"', "raw_dir must be a safe workspace-relative path"),
        ('conventions_file = "/etc"', "conventions_file must be a safe workspace-relative path"),
    ],
)
def test_a_setting_that_cannot_be_used_is_named(setting: str, message: str) -> None:
    key = setting.partition(" ")[0]
    lines = [
        setting if line.startswith(f"{key} ") else line for line in DEFAULT_CONFIG_TEXT.splitlines()
    ]
    assert setting in lines

    with pytest.raises(ConfigurationError, match=message):
        parse_workspace_config("\n".join(lines))


@pytest.mark.parametrize("change", ["missing", "unknown"])
def test_a_configuration_has_exactly_the_known_settings(change: str) -> None:
    text = (
        DEFAULT_CONFIG_TEXT.replace('raw_dir = "raw"\n', "")
        if change == "missing"
        else f'{DEFAULT_CONFIG_TEXT}model = "openai:example"\n'
    )
    assert text != DEFAULT_CONFIG_TEXT

    with pytest.raises(ConfigurationError, match="unexpected keys"):
        parse_workspace_config(text)


@pytest.mark.parametrize("problem", ["not text", "a directory"])
def test_a_configuration_that_cannot_be_read_is_named(tmp_path: Path, problem: str) -> None:
    config_path = tmp_path / "bundlewalker.toml"
    if problem == "not text":
        config_path.write_bytes(DEFAULT_CONFIG_TEXT.encode() + b"# \xff\n")
    else:
        config_path.mkdir()

    with pytest.raises(ConfigurationError) as raised:
        load_workspace_config(config_path)

    assert str(raised.value) == f"could not read workspace configuration: {config_path}"


@pytest.mark.parametrize("name", ["source.MD", "source.rst", "source"])
def test_load_raw_source_rejects_unsupported_extensions(
    tmp_path: Path,
    name: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    source = tmp_path / name
    source.write_text("content", encoding="utf-8")

    with pytest.raises(WorkspaceError, match=r"\.md.*\.txt"):
        load_raw_source(source, workspace)


def test_load_raw_source_rejects_unsupported_extensions_before_reading(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    source = tmp_path / "source.pdf"
    source.write_text("content", encoding="utf-8")

    def fail_read_bytes(_path: Path) -> bytes:
        raise AssertionError("unsupported source files must not be read")

    monkeypatch.setattr(Path, "read_bytes", fail_read_bytes)

    with pytest.raises(WorkspaceError, match=r"\.md.*\.txt"):
        load_raw_source(source, workspace)


def test_load_raw_source_rejects_directories_and_symlinks(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    directory = tmp_path / "directory.md"
    directory.mkdir()
    regular = tmp_path / "regular.md"
    regular.write_text("content", encoding="utf-8")
    symlink = tmp_path / "symlink.md"
    symlink.symlink_to(regular)

    with pytest.raises(WorkspaceError, match="regular file"):
        load_raw_source(directory, workspace)
    with pytest.raises(WorkspaceError, match="regular file"):
        load_raw_source(symlink, workspace)


def test_load_raw_source_requires_strict_utf8(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    source = tmp_path / "invalid.txt"
    source.write_bytes(b"valid\xffinvalid")

    with pytest.raises(WorkspaceError, match="UTF-8"):
        load_raw_source(source, workspace)


def test_load_raw_source_enforces_character_limit_not_byte_limit(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    accepted = tmp_path / "accepted.txt"
    accepted.write_text("é" * 100_000, encoding="utf-8")
    rejected = tmp_path / "rejected.txt"
    rejected.write_text("é" * 100_001, encoding="utf-8")

    assert len(load_raw_source(accepted, workspace).text) == 100_000
    with pytest.raises(WorkspaceError, match="100000"):
        load_raw_source(rejected, workspace)


def test_load_raw_source_does_not_read_a_file_that_is_too_large_in_any_case(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole file was read into memory, whatever its size, and refused afterwards."""
    workspace = initialize_workspace(tmp_path / "knowledge")
    source = tmp_path / "notes.txt"
    source.write_text("\N{OPEN BOOK}" * 100_000, encoding="utf-8")
    assert source.stat().st_size == 400_000
    assert len(load_raw_source(source, workspace).text) == 100_000

    with source.open("ab") as file:
        file.write(b"x")

    def read_bytes(path: Path) -> bytes:
        raise AssertionError(f"read {path}")

    monkeypatch.setattr(Path, "read_bytes", read_bytes)

    with pytest.raises(WorkspaceError, match="configured limit of 100000 characters"):
        load_raw_source(source, workspace)


def test_load_raw_source_hashes_exact_bytes_and_derives_stable_identity(
    tmp_path: Path,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    source = tmp_path / "Über  Agents!.md"
    content = b"first\r\nsecond\n"
    source.write_bytes(content)

    loaded = load_raw_source(source, workspace)
    digest = hashlib.sha256(content).hexdigest()

    assert loaded.input_path == source.resolve()
    assert loaded.content == content
    assert loaded.text == "first\r\nsecond\n"
    assert loaded.sha256 == digest
    assert loaded.line_count == 2
    assert loaded.extension == ".md"
    assert loaded.slug == "uber-agents"
    assert loaded.stored_relative_path == Path(f"raw/{digest[:12]}-uber-agents.md")
    assert loaded.concept_id == f"sources/{digest[:12]}-uber-agents"


def test_load_inline_source_builds_the_same_identity_from_supplied_utf8(
    tmp_path: Path,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    source = load_inline_source("Überblick.md", "Grüße\n", workspace)

    assert source.content == "Grüße\n".encode()
    assert source.text == "Grüße\n"
    assert source.extension == ".md"
    assert source.slug == "uberblick"
    assert source.line_count == 1
    assert source.sha256 == hashlib.sha256(source.content).hexdigest()
    assert source.input_path == Path("Überblick.md")
    assert source.stored_relative_path.parent == Path("raw")


@pytest.mark.parametrize(
    "name",
    [
        "../notes.md",
        "folder/notes.md",
        r"folder\\notes.md",
        "bad\x7fname.md",
        ".",
        "..",
        "notes.pdf",
    ],
)
def test_load_inline_source_rejects_paths_and_unsupported_names(
    tmp_path: Path,
    name: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    with pytest.raises(WorkspaceError):
        load_inline_source(name, "content\n", workspace)


def test_load_inline_source_enforces_configured_character_limit(
    tmp_path: Path,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    config_path = workspace.root / "bundlewalker.toml"
    config_path.write_text(
        DEFAULT_CONFIG_TEXT.replace("max_source_characters = 100000", "max_source_characters = 2"),
        encoding="utf-8",
    )
    workspace = discover_workspace(workspace.root)

    assert load_inline_source("accepted.txt", "éé", workspace).text == "éé"
    with pytest.raises(WorkspaceError, match="2"):
        load_inline_source("rejected.txt", "ééé", workspace)


def test_load_inline_source_does_not_read_a_filesystem_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")

    def fail_read_bytes(_path: Path) -> bytes:
        raise AssertionError("inline sources must not read from the filesystem")

    monkeypatch.setattr(Path, "read_bytes", fail_read_bytes)

    assert load_inline_source("notes.md", "content\n", workspace).text == "content\n"


def test_stable_source_paths_resolves_duplicate_by_full_digest(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    digest = hashlib.sha256(b"same bytes").hexdigest()
    raw_path = f"raw/{digest[:16]}-original.txt"
    _write_source_concept(
        workspace.root,
        concept_id=f"sources/{digest[:16]}-original",
        digest=digest,
        raw_path=raw_path,
    )

    stored_path, concept_id = stable_source_paths(
        workspace,
        digest,
        "different-name",
        ".txt",
    )

    assert stored_path == Path(raw_path)
    assert concept_id == f"sources/{digest[:16]}-original"


def test_stable_source_paths_lengthens_colliding_digest_prefix(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    incoming_digest = "0123456789ab0" + "a" * 51
    existing_digest = "0123456789ab1" + "b" * 51
    _write_source_concept(
        workspace.root,
        concept_id="sources/0123456789ab1-existing",
        digest=existing_digest,
        raw_path="raw/0123456789ab1-existing.md",
    )

    stored_path, concept_id = stable_source_paths(
        workspace,
        incoming_digest,
        "incoming",
        ".md",
    )

    assert stored_path == Path("raw/0123456789ab0-incoming.md")
    assert concept_id == "sources/0123456789ab0-incoming"


def test_stable_source_paths_avoids_an_occupied_custom_concept_id(
    tmp_path: Path,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    digest = "abcdef1234560" + "a" * 51
    occupied = workspace.wiki_dir / f"sources/{digest[:12]}-incoming.md"
    occupied.write_text(
        "---\n"
        "type: Experimental\n"
        "title: Existing custom concept\n"
        "description: A permissive OKF type already owns this concept ID.\n"
        "---\n\n"
        "# Existing custom concept\n",
        encoding="utf-8",
    )
    regenerate_indexes(workspace.wiki_dir)

    stored_path, concept_id = stable_source_paths(
        workspace,
        digest,
        "incoming",
        ".md",
    )

    assert stored_path == Path(f"raw/{digest[:13]}-incoming.md")
    assert concept_id == f"sources/{digest[:13]}-incoming"


def test_a_raw_file_that_an_undone_apply_left_behind_is_used_again(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    content = b"Already stored, but no document names it.\n"
    digest = hashlib.sha256(content).hexdigest()
    stored = workspace.raw_dir / f"{digest[:12]}-incoming.md"
    stored.write_bytes(content)

    stored_path, concept_id = stable_source_paths(workspace, digest, "incoming", ".md")

    assert stored_path == Path(f"raw/{digest[:12]}-incoming.md")
    assert concept_id == f"sources/{digest[:12]}-incoming"


@pytest.mark.parametrize("occupant", ["another file", "a directory", "a link"])
def test_a_raw_path_that_something_else_has_is_not_used(tmp_path: Path, occupant: str) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    content = b"The content of the new source.\n"
    digest = hashlib.sha256(content).hexdigest()
    taken = workspace.raw_dir / f"{digest[:12]}-incoming.md"
    if occupant == "another file":
        taken.write_bytes(b"Other content.\n")
    elif occupant == "a directory":
        taken.mkdir()
    else:
        # Not even a link to the same content is the raw source itself.
        target = workspace.raw_dir / "same-content.md"
        target.write_bytes(content)
        taken.symlink_to(target)

    stored_path, concept_id = stable_source_paths(workspace, digest, "incoming", ".md")

    assert stored_path == Path(f"raw/{digest[:13]}-incoming.md")
    assert concept_id == f"sources/{digest[:13]}-incoming"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_sha256", "not a digest"),
        ("source_sha256", "[1, 2]"),
        ("raw_path", "../outside.md"),
        ("raw_path", "7"),
    ],
)
def test_a_source_document_without_a_usable_identity_is_no_duplicate(
    tmp_path: Path, field: str, value: str
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    digest = hashlib.sha256(b"same bytes").hexdigest()
    _write_source_concept(
        workspace.root,
        concept_id="sources/existing",
        digest=digest,
        raw_path="raw/existing.md",
    )
    document = workspace.wiki_dir / "sources" / "existing.md"
    usable = {"source_sha256": digest, "raw_path": "raw/existing.md"}[field]
    text = document.read_text(encoding="utf-8")
    assert f"\n{field}: {usable}\n" in text
    document.write_text(text.replace(f"\n{field}: {usable}\n", f"\n{field}: {value}\n"), "utf-8")

    _, concept_id = stable_source_paths(workspace, digest, "incoming", ".md")

    assert concept_id == f"sources/{digest[:12]}-incoming"


@pytest.mark.parametrize("configured_raw_dir", ["archive", "archive/"])
def test_lint_uses_the_workspace_configured_raw_directory(
    tmp_path: Path,
    configured_raw_dir: str,
) -> None:
    initialized = initialize_workspace(tmp_path / "knowledge")
    config_path = initialized.root / "bundlewalker.toml"
    config_path.write_text(
        DEFAULT_CONFIG_TEXT.replace('raw_dir = "raw"', f'raw_dir = "{configured_raw_dir}"'),
        encoding="utf-8",
    )
    initialized.raw_dir.rename(initialized.root / "archive")
    workspace = discover_workspace(initialized.root)
    assert workspace.config.raw_dir == "archive"
    content = b"configured source\n"
    digest = hashlib.sha256(content).hexdigest()
    raw_path = workspace.raw_dir / f"{digest[:12]}-configured.txt"
    raw_path.write_bytes(content)
    _write_source_concept(
        workspace.root,
        concept_id=f"sources/{digest[:12]}-configured",
        digest=digest,
        raw_path=raw_path.relative_to(workspace.root).as_posix(),
    )

    findings = lint_bundle(workspace.wiki_dir, workspace)

    assert not has_errors(findings)
    assert not any(finding.code == "SOURCE001" for finding in findings)


@pytest.mark.parametrize("key", ["wiki_dir", "raw_dir", "conventions_file"])
@pytest.mark.parametrize("escape", ["\\u0000", "\\uD800"], ids=["a NUL character", "a surrogate"])
def test_a_configured_path_that_no_file_system_takes_is_refused_when_it_is_loaded(
    tmp_path: Path,
    key: str,
    escape: str,
) -> None:
    """Such a path made every later command end in an error of the operating system."""
    workspace = initialize_workspace(tmp_path / "knowledge")
    values = {"wiki_dir": "wiki", "raw_dir": "raw", "conventions_file": "conventions.md"}
    config_path = workspace.root / "bundlewalker.toml"
    config_path.write_text(
        DEFAULT_CONFIG_TEXT.replace(f'{key} = "{values[key]}"', f'{key} = "x{escape}y"'),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError):
        discover_workspace(workspace.root)


def _configure(workspace: Workspace, **paths: str) -> None:
    """Write a configuration with other paths, whatever is at these."""
    text = DEFAULT_CONFIG_TEXT
    for key, default in (
        ("wiki_dir", "wiki"),
        ("raw_dir", "raw"),
        ("conventions_file", "conventions.md"),
    ):
        text = text.replace(f'{key} = "{default}"', f'{key} = "{paths.get(key, default)}"')
    (workspace.root / "bundlewalker.toml").write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("paths", "named"),
    [
        ({"wiki_dir": "knowledge", "raw_dir": "knowledge"}, ("wiki_dir", "raw_dir")),
        ({"raw_dir": "wiki/raw"}, ("wiki_dir", "raw_dir")),
        ({"wiki_dir": "raw/deeply/nested/wiki"}, ("wiki_dir", "raw_dir")),
        ({"raw_dir": "Wiki"}, ("wiki_dir", "raw_dir")),
        ({"wiki_dir": "Gr\u00f6\u00dfe", "raw_dir": "gro\u0308sse/raw"}, ("wiki_dir", "raw_dir")),
        ({"conventions_file": "wiki/conventions.md"}, ("wiki_dir", "conventions_file")),
        ({"wiki_dir": "conventions.md/wiki"}, ("wiki_dir", "conventions_file")),
        ({"wiki_dir": ".bundlewalker"}, ("wiki_dir", ".bundlewalker")),
        ({"raw_dir": ".bundlewalker/scratch"}, ("raw_dir", ".bundlewalker")),
        ({"conventions_file": ".BundleWalker/rules.md"}, ("conventions_file", ".bundlewalker")),
        ({"conventions_file": "bundlewalker.toml"}, ("conventions_file", "bundlewalker.toml")),
    ],
)
def test_configured_paths_that_get_in_each_others_way_are_refused_when_they_are_loaded(
    tmp_path: Path,
    paths: dict[str, str],
    named: tuple[str, str],
) -> None:
    """Such a workspace was loaded, and then its reviews failed, or its backups."""
    workspace = initialize_workspace(tmp_path / "knowledge")
    _configure(workspace, **paths)

    with pytest.raises(ConfigurationError) as raised:
        discover_workspace(workspace.root)

    for name in named:
        assert name in str(raised.value)


@pytest.mark.parametrize(
    "paths",
    [
        {"wiki_dir": "knowledge/wiki", "raw_dir": "knowledge/raw"},
        {"wiki_dir": "wiki", "raw_dir": "wiki-raw"},
        {"wiki_dir": "notes", "raw_dir": "raw/notes", "conventions_file": "raw/rules/style.md"},
        {"conventions_file": "raw/conventions.md"},
        {"wiki_dir": ".knowledge", "raw_dir": ".bundlewalker-raw"},
    ],
)
def test_configured_paths_that_keep_apart_are_loaded(
    tmp_path: Path,
    paths: dict[str, str],
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge")
    _configure(workspace, **paths)

    config = discover_workspace(workspace.root).config

    assert {key: getattr(config, key) for key in paths} == paths


@pytest.mark.parametrize("read", [load_workspace_config, read_workspace_format_version])
def test_a_huge_configuration_is_refused_without_reading_all_of_it(
    tmp_path: Path, read: Callable[[Path], object]
) -> None:
    config = tmp_path / "bundlewalker.toml"
    with config.open("wb") as file:
        file.truncate(64 * workspace_module.MAX_WORKSPACE_CONFIG_BYTES)

    tracemalloc.start()
    try:
        with pytest.raises(ConfigurationError, match="supported size"):
            read(config)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < 4 * workspace_module.MAX_WORKSPACE_CONFIG_BYTES
