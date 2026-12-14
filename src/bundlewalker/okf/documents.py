# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from collections.abc import Iterable, Iterator
from hashlib import sha256
from pathlib import Path, PurePosixPath

import yaml
from markdown_it import MarkdownIt
from markdown_it.token import Token
from pydantic import ValidationError

from bundlewalker.domain import OkfDocument, OkfMetadata
from bundlewalker.errors import InvalidDocumentError, OkfError
from bundlewalker.okf.cache import BoundedCache

RESERVED_NAMES = frozenset({"index.md", "log.md"})

_MARKDOWN = MarkdownIt("commonmark")

# What parsing found is remembered by the text it was found in, never by path or modification
# time, so a changed file can never be answered from memory. Front matter and bodies are
# cached apart: YAML and Markdown parsing are what reading a wiki spends its time on, and one
# command reads the same documents many times. Costs are estimated bytes of memory.
_METADATA_BY_FRONTMATTER = BoundedCache[str, OkfMetadata](budget=64 * 1024 * 1024)
_LINKS_BY_BODY_DIGEST = BoundedCache[bytes, tuple[str, ...]](budget=32 * 1024 * 1024)


def concept_path(root: Path, concept_id: str) -> Path:
    relative = PurePosixPath(f"{concept_id}.md")
    if relative.is_absolute() or ".." in relative.parts:
        raise OkfError(f"unsafe concept id: {concept_id}")
    if relative.name.casefold() in RESERVED_NAMES:
        raise OkfError(f"reserved concept path: {concept_id}")
    candidate = root.joinpath(*relative.parts)
    resolved_parent = candidate.parent.resolve(strict=False)
    resolved_root = root.resolve(strict=False)
    if not resolved_parent.is_relative_to(resolved_root):
        raise OkfError(f"concept escapes bundle: {concept_id}")
    return candidate


def document_digest(content: bytes) -> str:
    return sha256(content).hexdigest()


def document_links(document: OkfDocument) -> tuple[str, ...]:
    """Return the link targets in a document's body.

    Finding them means parsing the Markdown, which costs far more than everything else that
    reading a document involves. Most uses of a document never look at its links, so they are
    not part of the parsed document.
    """
    key = sha256(document.body.encode("utf-8", "surrogatepass")).digest()
    links = _LINKS_BY_BODY_DIGEST.get(key)
    if links is None:
        links = extract_links(document.body)
        cost = 256 + sum(64 + len(link) for link in links)
        _LINKS_BY_BODY_DIGEST.put(key, links, cost)
    return links


def clear_parse_cache() -> None:
    """Forget every front matter and every list of links found so far."""
    _METADATA_BY_FRONTMATTER.clear()
    _LINKS_BY_BODY_DIGEST.clear()


def extract_links(markdown: str) -> tuple[str, ...]:
    links: list[str] = []
    for token in _walk_tokens(_MARKDOWN.parse(markdown)):
        if token.type == "link_open" and isinstance(href := token.attrGet("href"), str):
            links.append(href)
    return tuple(links)


def parse_document(path: Path, root: Path) -> OkfDocument:
    relative = _relative_document_path(path, root)
    if relative.name.casefold() in RESERVED_NAMES:
        raise OkfError(f"reserved concept path: {relative.as_posix()}")

    try:
        content = path.read_bytes()
    except OSError as exc:
        raise InvalidDocumentError("cannot read document", path) from exc
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidDocumentError("document is not UTF-8", path) from exc

    frontmatter, body = _split_frontmatter(text, path)
    return OkfDocument(
        concept_id=relative.with_suffix("").as_posix(),
        path=path,
        metadata=_parse_metadata(frontmatter, path),
        body=body,
        digest=document_digest(content),
    )


def _parse_metadata(frontmatter: str, path: Path) -> OkfMetadata:
    remembered = _METADATA_BY_FRONTMATTER.get(frontmatter)
    if remembered is not None and (metadata := _independent_copy(remembered)) is not None:
        return metadata

    try:
        raw_metadata: object = yaml.safe_load(frontmatter)
    except RecursionError as exc:
        raise InvalidDocumentError("frontmatter is nested too deeply", path) from exc
    except (yaml.YAMLError, ValueError, OverflowError) as exc:
        # PyYAML reports a value that it cannot build, such as the date 2026-02-30 or an
        # integer with more digits than Python converts, with an error that is not its own.
        raise InvalidDocumentError("invalid frontmatter", path) from exc
    if not isinstance(raw_metadata, dict):
        raise InvalidDocumentError("frontmatter must be a mapping", path)
    try:
        metadata = OkfMetadata.model_validate(raw_metadata)
    except ValidationError as exc:
        raise InvalidDocumentError("invalid frontmatter", path) from exc

    if (to_remember := _independent_copy(metadata)) is not None:
        # Measured: the parsed form of 140 characters of front matter takes about 1.5 KiB.
        cost = 1_024 + 8 * len(frontmatter)
        _METADATA_BY_FRONTMATTER.put(frontmatter, to_remember, cost)
    return metadata


def _independent_copy(metadata: OkfMetadata) -> OkfMetadata | None:
    """Copy metadata so that changing the copy cannot change what the cache remembers."""
    try:
        return metadata.model_copy(deep=True)
    except RecursionError:
        # Values nested almost as deeply as Python allows: parse such front matter each time.
        return None


def render_document(metadata: OkfMetadata, body: str) -> str:
    frontmatter = yaml.safe_dump(
        metadata.model_dump(mode="python", exclude_unset=True),
        sort_keys=False,
        allow_unicode=True,
    )
    return f"---\n{frontmatter}---\n{body}"


def _relative_document_path(path: Path, root: Path) -> Path:
    absolute_path = path.absolute()
    absolute_root = root.absolute()
    try:
        relative = absolute_path.relative_to(absolute_root)
    except ValueError as exc:
        raise InvalidDocumentError("document escapes bundle", path) from exc

    resolved_path = path.resolve(strict=False)
    resolved_root = root.resolve(strict=False)
    if not resolved_path.is_relative_to(resolved_root):
        raise InvalidDocumentError("document escapes bundle", path)
    return relative


def _split_frontmatter(text: str, path: Path) -> tuple[str, str]:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        raise InvalidDocumentError("missing frontmatter", path)
    for index, line in enumerate(lines[1:], start=1):
        if line.rstrip("\r\n") == "---":
            return "".join(lines[1:index]), "".join(lines[index + 1 :])
    raise InvalidDocumentError("missing frontmatter", path)


def _walk_tokens(tokens: Iterable[Token]) -> Iterator[Token]:
    for token in tokens:
        yield token
        if token.children:
            yield from _walk_tokens(token.children)
