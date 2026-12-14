# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

import pytest

from bundlewalker.domain import OkfDocument, OkfMetadata
from bundlewalker.errors import InvalidDocumentError, OkfError
from bundlewalker.okf import documents as documents_module
from bundlewalker.okf.documents import (
    clear_parse_cache,
    concept_path,
    document_digest,
    document_links,
    extract_links,
    parse_document,
    render_document,
)


def test_standard_okf_metadata_fields_are_modeled() -> None:
    metadata = OkfMetadata.model_validate(
        {
            "type": "Topic",
            "title": "Agents",
            "description": "Typed agent patterns.",
            "resource": "urn:bundlewalker:topic:agents",
            "tags": ["agents", "typing"],
            "timestamp": "2026-07-15T12:00:00Z",
            "owner": "Hendrik",
        }
    )

    assert metadata.title == "Agents"
    assert metadata.description == "Typed agent patterns."
    assert metadata.resource == "urn:bundlewalker:topic:agents"
    assert metadata.tags == ["agents", "typing"]
    assert metadata.timestamp == datetime.fromisoformat("2026-07-15T12:00:00+00:00")
    assert metadata.model_extra == {"owner": "Hendrik"}


def test_round_trip_preserves_extra_frontmatter(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    path = root / "topics" / "agents.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        "---\ntype: Topic\ntitle: Agents\nowner: Hendrik\n---\n\n# Agents\n\n"
        "See [Pydantic](/entities/pydantic.md).\n",
        encoding="utf-8",
    )
    parsed = parse_document(path, root)
    rendered = render_document(parsed.metadata, parsed.body)
    reparsed_path = root / "topics" / "round-trip.md"
    reparsed_path.write_text(rendered, encoding="utf-8")
    reparsed = parse_document(reparsed_path, root)
    assert reparsed.metadata.model_extra == {"owner": "Hendrik"}
    assert document_links(reparsed) == ("/entities/pydantic.md",)


def test_parsing_a_document_does_not_parse_its_markdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "wiki"
    path = root / "topics" / "agents.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        "---\ntype: Topic\n---\n\nSee [Pydantic](/entities/pydantic.md).\n",
        encoding="utf-8",
    )

    def unexpected_markdown_parse(_markdown: str) -> tuple[str, ...]:
        raise AssertionError("links are found only when something asks for them")

    monkeypatch.setattr(documents_module, "extract_links", unexpected_markdown_parse)

    parsed = parse_document(path, root)

    assert parsed.body == "\nSee [Pydantic](/entities/pydantic.md).\n"
    assert not hasattr(parsed, "links")


def test_parse_document_populates_identity_and_exact_byte_digest(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    path = root / "topics" / "café.md"
    path.parent.mkdir(parents=True)
    content = "---\ntype: Topic\ntitle: Café\n---\n\n# Café\n"
    encoded = content.encode("utf-8")
    path.write_bytes(encoded)

    parsed = parse_document(path, root)

    assert parsed.concept_id == "topics/café"
    assert parsed.path == path
    assert parsed.body == "\n# Café\n"
    assert parsed.digest == hashlib.sha256(encoded).hexdigest()
    assert document_digest(encoded) == hashlib.sha256(encoded).hexdigest()


def test_render_document_is_deterministic_and_preserves_unicode() -> None:
    metadata = OkfMetadata.model_validate({"type": "Topic", "title": "Café", "owner": "Hendrik"})

    assert render_document(metadata, "\n# Café\n") == (
        "---\ntype: Topic\ntitle: Café\nowner: Hendrik\n---\n\n# Café\n"
    )


def test_extract_links_walks_inline_token_children() -> None:
    markdown = (
        "See **[Pydantic](/entities/pydantic.md)** and [the guide](https://example.com/guide).\n"
    )

    assert extract_links(markdown) == (
        "/entities/pydantic.md",
        "https://example.com/guide",
    )


@pytest.mark.parametrize("name", ["index.md", "INDEX.md", "log.md"])
def test_parse_document_rejects_reserved_filenames(tmp_path: Path, name: str) -> None:
    root = tmp_path / "wiki"
    path = root / name
    root.mkdir()
    path.write_text("---\ntype: Topic\n---\n", encoding="utf-8")

    with pytest.raises(OkfError, match="reserved concept path"):
        parse_document(path, root)


@pytest.mark.parametrize("concept_id", ["index", "topics/index", "LOG"])
def test_concept_path_rejects_reserved_filenames(tmp_path: Path, concept_id: str) -> None:
    with pytest.raises(OkfError, match="reserved concept path"):
        concept_path(tmp_path / "wiki", concept_id)


@pytest.mark.parametrize("concept_id", ["../escape", "topics/../../escape", "/escape"])
def test_concept_path_rejects_unsafe_ids(tmp_path: Path, concept_id: str) -> None:
    with pytest.raises(OkfError, match="unsafe concept id"):
        concept_path(tmp_path / "wiki", concept_id)


def test_concept_path_rejects_symlinked_parent_that_escapes_bundle(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "topics").symlink_to(outside, target_is_directory=True)

    with pytest.raises(OkfError, match="concept escapes bundle"):
        concept_path(root, "topics/escape")


def test_parse_document_rejects_path_outside_root(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    path = tmp_path / "outside.md"
    path.write_text("---\ntype: Topic\n---\n", encoding="utf-8")

    with pytest.raises(OkfError, match="document escapes bundle"):
        parse_document(path, root)


def test_parse_document_rejects_symlink_that_escapes_bundle(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    target = outside / "escape.md"
    target.write_text("---\ntype: Topic\n---\n", encoding="utf-8")
    path = root / "escape.md"
    path.symlink_to(target)

    with pytest.raises(OkfError, match="document escapes bundle"):
        parse_document(path, root)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("# Missing\n", "missing frontmatter"),
        ("---\n- Topic\n---\n", "frontmatter must be a mapping"),
        ("---\ntype: ''\n---\n", "invalid frontmatter"),
    ],
)
def test_parse_document_rejects_invalid_frontmatter(
    tmp_path: Path, content: str, message: str
) -> None:
    root = tmp_path / "wiki"
    path = root / "topics" / "invalid.md"
    path.parent.mkdir(parents=True)
    path.write_text(content, encoding="utf-8")

    with pytest.raises(OkfError, match=message):
        parse_document(path, root)


def test_parse_document_rejects_malformed_utf8(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    path = root / "topics" / "invalid.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"---\ntype: Topic\n---\n\xff")

    with pytest.raises(OkfError, match="document is not UTF-8"):
        parse_document(path, root)


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (b"# Missing\n", "missing frontmatter"),
        (b"---\n- Topic\n---\n", "frontmatter must be a mapping"),
        (b"---\ntype: ''\n---\n", "invalid frontmatter"),
        (b"---\ntype: [\n---\n", "invalid frontmatter"),
        (b"---\ntype: Topic\n---\n\xff", "document is not UTF-8"),
        (b"---\ntype: Topic\ncreated: 2026-02-30\n---\n", "invalid frontmatter"),
        (b"---\ntype: Topic\ntimestamp: 2026-13-45 10:00:00\n---\n", "invalid frontmatter"),
        (
            b"---\ntype: Topic\nextra: " + b"[" * 5_000 + b"]" * 5_000 + b"\n---\n",
            "frontmatter is nested too deeply",
        ),
    ],
    ids=[
        "no front matter",
        "front matter is a list",
        "empty type",
        "unclosed list",
        "not UTF-8",
        "impossible date",
        "impossible timestamp",
        "nested too deeply",
    ],
)
def test_an_invalid_document_names_its_problem_and_its_file(
    tmp_path: Path,
    content: bytes,
    problem: str,
) -> None:
    root = tmp_path / "wiki"
    path = root / "topics" / "invalid.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(content)

    with pytest.raises(InvalidDocumentError) as caught:
        parse_document(path, root)

    assert caught.value.problem == problem
    assert caught.value.path == path
    assert str(caught.value) == f"{problem}: {path}"


DOCUMENT = (
    "---\ntype: Topic\ntitle: Agents\ntags:\n- agents\nowner:\n  team: [a, b]\n---\n\n"
    "# Agents\n\nSee [Pydantic](/entities/pydantic.md).\n"
)


def _write(root: Path, concept_id: str, content: str = DOCUMENT) -> Path:
    path = root / f"{concept_id}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
def yaml_loads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every front matter that reaches the YAML parser."""
    seen: list[str] = []
    real_load = documents_module.yaml.safe_load

    def recording_load(stream: str) -> object:
        seen.append(stream)
        return real_load(stream)

    monkeypatch.setattr(documents_module.yaml, "safe_load", recording_load)
    return seen


def test_the_same_front_matter_is_parsed_once_wherever_it_is(
    tmp_path: Path,
    yaml_loads: list[str],
) -> None:
    root = tmp_path / "wiki"
    first_path = _write(root, "topics/agents")
    second_path = _write(root, "entities/copy")

    first = parse_document(first_path, root)
    again = parse_document(first_path, root)
    second = parse_document(second_path, root)

    assert len(yaml_loads) == 1
    assert first == again
    assert first.metadata is not again.metadata
    assert (second.concept_id, second.path) == ("entities/copy", second_path)
    assert second.metadata == first.metadata
    assert (second.body, second.digest) == (first.body, first.digest)


def test_documents_that_share_front_matter_keep_their_own_body_and_digest(
    tmp_path: Path,
    yaml_loads: list[str],
) -> None:
    root = tmp_path / "wiki"
    other_content = DOCUMENT.replace("# Agents", "# Typed agents")
    first = parse_document(_write(root, "topics/agents"), root)
    second = parse_document(_write(root, "topics/typed", other_content), root)

    assert len(yaml_loads) == 1
    assert second.metadata == first.metadata
    assert second.body == "\n# Typed agents\n\nSee [Pydantic](/entities/pydantic.md).\n"
    assert second.digest == hashlib.sha256(other_content.encode("utf-8")).hexdigest()
    assert second.digest != first.digest


def test_a_parsed_document_can_be_changed_without_changing_the_next_one(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    path = _write(root, "topics/agents")

    first = parse_document(path, root)
    first.metadata.tags.append("changed")
    first.metadata.title = "Changed"
    assert first.metadata.model_extra is not None
    first.metadata.model_extra["owner"]["team"].append("c")
    second = parse_document(path, root)
    second.metadata.tags.append("changed again")
    third = parse_document(path, root)

    for document in (second, third):
        assert document.metadata.title == "Agents"
        assert document.metadata.model_extra == {"owner": {"team": ["a", "b"]}}
    assert second.metadata.tags == ["agents", "changed again"]
    assert third.metadata.tags == ["agents"]


def test_a_document_parsed_again_renders_to_the_same_text(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    content = "---\ntype: Topic\nowner: Hendrik\n---\n\n# Agents\n"
    path = _write(root, "topics/agents", content)

    first = parse_document(path, root)
    second = parse_document(path, root)

    assert render_document(first.metadata, first.body) == content
    assert render_document(second.metadata, second.body) == content
    assert second.metadata.model_fields_set == {"type", "owner"}


def test_changed_front_matter_is_parsed_again(tmp_path: Path, yaml_loads: list[str]) -> None:
    root = tmp_path / "wiki"
    path = _write(root, "topics/agents")

    before = parse_document(path, root)
    path.write_text(DOCUMENT.replace("title: Agents", "title: Typed agents"), encoding="utf-8")
    after = parse_document(path, root)

    assert len(yaml_loads) == 2
    assert (before.metadata.title, after.metadata.title) == ("Agents", "Typed agents")
    assert before.digest != after.digest


def test_an_invalid_document_is_rejected_every_time(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    unclosed = _write(root, "topics/unclosed", "---\ntype: [\n---\n")
    untyped = _write(root, "topics/untyped", "---\ntitle: Agents\n---\n")

    for _ in range(2):
        for path in (unclosed, untyped):
            with pytest.raises(InvalidDocumentError, match="invalid frontmatter"):
                parse_document(path, root)


def test_metadata_that_cannot_be_copied_is_parsed_every_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    yaml_loads: list[str],
) -> None:
    root = tmp_path / "wiki"
    path = _write(root, "topics/agents")

    def too_deep(_self: OkfMetadata, *, deep: bool = False) -> OkfMetadata:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(OkfMetadata, "model_copy", too_deep)

    first = parse_document(path, root)
    second = parse_document(path, root)

    assert first == second
    assert first.metadata.model_extra == {"owner": {"team": ["a", "b"]}}
    assert len(yaml_loads) == 2


def test_a_copy_that_fails_later_falls_back_to_parsing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    yaml_loads: list[str],
) -> None:
    root = tmp_path / "wiki"
    path = _write(root, "topics/agents")
    first = parse_document(path, root)

    def too_deep(_self: OkfMetadata, *, deep: bool = False) -> OkfMetadata:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(OkfMetadata, "model_copy", too_deep)

    second = parse_document(path, root)

    assert first == second
    assert len(yaml_loads) == 2


def test_clearing_the_parse_cache_makes_the_next_parse_start_over(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    yaml_loads: list[str],
) -> None:
    root = tmp_path / "wiki"
    path = _write(root, "topics/agents")
    parsed = parse_document(path, root)
    assert document_links(parsed) == ("/entities/pydantic.md",)
    markdown_parses: list[str] = []
    real_extract_links = documents_module.extract_links

    def recording_extract_links(markdown: str) -> tuple[str, ...]:
        markdown_parses.append(markdown)
        return real_extract_links(markdown)

    monkeypatch.setattr(documents_module, "extract_links", recording_extract_links)

    clear_parse_cache()

    assert document_links(parse_document(path, root)) == ("/entities/pydantic.md",)
    assert len(yaml_loads) == 2
    assert len(markdown_parses) == 1


def test_the_links_of_the_same_body_are_found_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "wiki"
    first = parse_document(_write(root, "topics/agents"), root)
    second = parse_document(
        _write(root, "entities/copy", DOCUMENT.replace("title: Agents", "title: Copy")),
        root,
    )
    markdown_parses: list[str] = []
    real_extract_links = documents_module.extract_links

    def recording_extract_links(markdown: str) -> tuple[str, ...]:
        markdown_parses.append(markdown)
        return real_extract_links(markdown)

    monkeypatch.setattr(documents_module, "extract_links", recording_extract_links)

    assert document_links(first) == ("/entities/pydantic.md",)
    assert document_links(first) == ("/entities/pydantic.md",)
    assert document_links(second) == ("/entities/pydantic.md",)
    assert markdown_parses == [first.body]


def test_links_come_from_the_body_that_a_document_has_now(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    parsed = parse_document(_write(root, "topics/agents"), root)
    edited = parsed.model_copy(update={"body": "See [the guide](/topics/guide.md).\n"})

    assert document_links(parsed) == ("/entities/pydantic.md",)
    assert document_links(edited) == ("/topics/guide.md",)
    assert document_links(parsed) == ("/entities/pydantic.md",)


def test_links_are_found_in_a_body_that_cannot_be_encoded() -> None:
    document = OkfDocument(
        concept_id="topics/odd",
        path=Path("topics/odd.md"),
        metadata=OkfMetadata(type="Topic"),
        body="An unpaired surrogate \ud800 and [a link](/topics/guide.md).\n",
        digest="a" * 64,
    )

    assert document_links(document) == ("/topics/guide.md",)
    assert document_links(document) == ("/topics/guide.md",)
