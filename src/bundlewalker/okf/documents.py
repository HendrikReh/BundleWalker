# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import cast

import yaml
from pydantic import ValidationError

from bundlewalker.domain import OkfDocument, OkfMetadata
from bundlewalker.errors import InvalidDocumentError, OkfError
from bundlewalker.files import open_directory_below
from bundlewalker.okf.cache import DerivedCache
from bundlewalker.okf.discovery import NonConcept
from bundlewalker.okf.fields import items
from bundlewalker.okf.frontmatter import (
    CoreDumper,
    load_frontmatter,
    opens_with_fence,
    split_page,
)
from bundlewalker.okf.markdown import forget_readings, read_markdown
from bundlewalker.paths import can_name_a_file

RESERVED_NAMES = frozenset({"index.md", "log.md"})

# What parsing found is remembered by the text it was found in, never by path or modification
# time, so a changed file can never be answered from memory. Front matter and bodies are
# cached apart: YAML and Markdown parsing are what reading a wiki spends its time on, and one
# command reads the same documents many times. Costs are estimated bytes of memory. What is
# read out of a body is kept where bodies are parsed, in ``markdown``.
_METADATA_BY_FRONTMATTER = DerivedCache[str, OkfMetadata]()


def concept_path(root: Path, concept_id: str) -> Path:
    """Return where the document of a concept is kept, or fail if the ID could leave the bundle.

    This is the last guard before the file system. It refuses what could name a file outside
    the bundle and what the operating system does not take as a path; whether an ID is in
    its normal form is for ``OkfRepository`` to say, which finds no concept under any other.
    """
    if not can_name_a_file(concept_id):
        # Shown escaped: the text holds what a terminal or an encoder may not take either.
        raise OkfError(f"unsafe concept id: {concept_id!r}")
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
    return read_markdown(document.body).links


def clear_parse_cache() -> None:
    """Forget every front matter and everything read out of a body so far."""
    _METADATA_BY_FRONTMATTER.clear()
    forget_readings()


@contextmanager
def scan_reader(root: Path) -> Generator[Callable[[Path, Path], bytes]]:
    """Reuse only the current checked parent. Each regular file is opened and read anew."""
    with ExitStack() as stack:
        current: Path | None = None
        directory: int

        def read(path: Path, relative: Path) -> bytes:
            nonlocal current, directory
            if relative.is_absolute() or ".." in relative.parts or root / relative != path:
                raise InvalidDocumentError("document escapes bundle", path)
            parent = relative.parent
            if parent != current:
                stack.close()
                current = None
                directory = stack.enter_context(
                    open_directory_below(
                        root,
                        parent.parts,
                        lambda _: InvalidDocumentError("cannot read document", path),
                    )
                )
                current = parent
            try:
                fd = os.open(
                    relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
                )
                try:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        raise InvalidDocumentError("not a regular document", path)
                    with os.fdopen(fd, "rb", closefd=False) as stream:
                        content = stream.read()
                finally:
                    os.close(fd)
            except OSError as exc:
                raise InvalidDocumentError("cannot read document", path) from exc
            return content

        yield read


def parse_document(path: Path, root: Path, *, exact_names: bool = False) -> OkfDocument:
    relative = _relative_document_path(path, root)
    if (relative.name if exact_names else relative.name.casefold()) in RESERVED_NAMES:
        raise OkfError(f"reserved concept path: {relative.as_posix()}")

    try:
        content = path.read_bytes()
    except OSError as exc:
        raise InvalidDocumentError("cannot read document", path) from exc
    return parse_document_bytes(path, relative, content)


def _page_parts(path: Path, content: bytes) -> tuple[str, str]:
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidDocumentError("document is not UTF-8", path) from exc
    return _frontmatter_and_body(text, path)


def document_type(path: Path, content: bytes) -> str:
    """Validate the entire page, retaining only its type for aggregate counts."""
    frontmatter, _ = _page_parts(path, content)
    return _parse_metadata(frontmatter, path).type


def parse_document_bytes(path: Path, relative: Path, content: bytes) -> OkfDocument:
    """Parse bytes already read through a checked directory descriptor."""
    frontmatter, body = _page_parts(path, content)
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
        raw_metadata = load_frontmatter(frontmatter)
    except RecursionError as exc:
        raise InvalidDocumentError("frontmatter is nested too deeply", path) from exc
    except (yaml.YAMLError, ValueError, OverflowError) as exc:
        raise InvalidDocumentError("invalid frontmatter", path) from exc
    if not isinstance(raw_metadata, dict):
        raise InvalidDocumentError("frontmatter must be a mapping", path)
    raw_metadata = cast(dict[str, object], raw_metadata)
    kind = raw_metadata.get("type")
    if not isinstance(kind, str) or not kind.strip():
        raise NonConcept("invalid frontmatter", path)
    try:
        values = dict(raw_metadata)
        if "tags" in values:
            values["tags"] = [tag for tag in items(values["tags"]) if isinstance(tag, str)]
        for field in ("title", "description", "resource"):
            if field in values and not isinstance(values[field], str):
                values[field] = None
        metadata = OkfMetadata.model_validate(values)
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
    frontmatter = yaml.dump(
        metadata.model_dump(mode="python", exclude_unset=True),
        Dumper=CoreDumper,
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


def _frontmatter_and_body(text: str, path: Path) -> tuple[str, str]:
    if text.startswith("\N{BOM}"):
        # No editor shows it, so it would not be found by looking for what is missing.
        raise InvalidDocumentError("byte-order mark before the frontmatter", path)
    if not opens_with_fence(text):
        raise NonConcept("missing frontmatter", path)
    parts = split_page(text)
    if parts is None:
        raise InvalidDocumentError("missing frontmatter", path)
    return parts.frontmatter, parts.body
