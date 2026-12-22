# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import hashlib
import re
import shutil
import tomllib
import unicodedata
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from bundlewalker.conventions import ConventionsStyle, load_conventions
from bundlewalker.errors import BundleWalkerError, ConfigurationError, UsageError, WorkspaceError
from bundlewalker.files import path_exists, path_is_dir, path_is_file, path_is_symlink
from bundlewalker.okf.derived import BUNDLE_METADATA_SEED, prepend_log_entry, regenerate_indexes
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.paths import normalize_workspace_config_path, paths_overlap, relative_parts

CONFIG_FILENAME = "bundlewalker.toml"
# What BundleWalker keeps for itself in a workspace: pending reviews, its lock, leftovers.
PRIVATE_DIRECTORY = ".bundlewalker"
MAX_WORKSPACE_CONFIG_BYTES = 1_048_576
DEFAULT_CONFIG_TEXT = (
    "version = 1\n"
    'wiki_dir = "wiki"\n'
    'raw_dir = "raw"\n'
    'conventions_file = "conventions.md"\n'
    "max_source_characters = 100000\n"
)

_SOURCE_CATEGORIES = ("sources", "topics", "entities", "syntheses")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_MINIMUM_DIGEST_PREFIX = 12
_INLINE_SOURCE_NAME_MAX = 255
_MAX_BYTES_OF_A_CHARACTER = 4


@dataclass(frozen=True, slots=True)
class AgentPolicy:
    """Minimum conditions for this workspace's offline MCP reader."""

    require_human_verification: bool = True
    require_freshness: bool = True
    allow_drafts: bool = False
    allow_unverified: bool = False
    require_source_evidence: bool = True

    @classmethod
    def from_table(cls, value: object) -> AgentPolicy:
        if not isinstance(value, dict):
            raise ConfigurationError("agent_policy must be a table")
        options = cast(dict[str, object], value)
        if any(
            key not in cls.__dataclass_fields__ or type(flag) is not bool
            for key, flag in options.items()
        ):
            raise ConfigurationError("agent_policy requires known boolean options")
        policy = cls(**cast(dict[str, bool], options))
        if policy.allow_unverified and policy.require_human_verification:
            raise ConfigurationError(
                "agent_policy cannot allow unverified pages and require human verification"
            )
        return policy


@dataclass(frozen=True, slots=True)
class WorkspaceConfig:
    version: int = 1
    wiki_dir: str = "wiki"
    raw_dir: str = "raw"
    conventions_file: str = "conventions.md"
    max_source_characters: int = 100_000
    agent_policy: AgentPolicy | None = None


@dataclass(frozen=True, slots=True)
class Workspace:
    root: Path
    config: WorkspaceConfig

    @property
    def wiki_dir(self) -> Path:
        return self.root / self.config.wiki_dir

    @property
    def raw_dir(self) -> Path:
        return self.root / self.config.raw_dir

    @property
    def conventions_file(self) -> Path:
        return self.root / self.config.conventions_file


@dataclass(frozen=True, slots=True)
class RawSource:
    input_path: Path
    content: bytes
    text: str
    sha256: str
    line_count: int
    extension: Literal[".md", ".txt"]
    slug: str
    stored_relative_path: Path
    concept_id: str


def discover_workspace(start: Path | None = None) -> Workspace:
    config_path = find_workspace_config(start)
    return Workspace(root=config_path.parent, config=load_workspace_config(config_path))


def find_workspace_config(start: Path | None = None) -> Path:
    candidate = (start or Path.cwd()).expanduser().resolve(strict=False)
    if path_is_file(candidate):
        candidate = candidate.parent
    for directory in (candidate, *candidate.parents):
        config_path = directory / CONFIG_FILENAME
        if path_is_file(config_path) and not path_is_symlink(config_path):
            return config_path
    raise WorkspaceError(f"could not find {CONFIG_FILENAME} from {candidate}")


def _populate_wiki(wiki_dir: Path, seed: Path | None, occurred_at: datetime | None) -> None:
    for category in _SOURCE_CATEGORIES:
        (wiki_dir / category).mkdir()

    if seed is None:
        (wiki_dir / "index.md").write_text(BUNDLE_METADATA_SEED, encoding="utf-8")
        regenerate_indexes(wiki_dir)
    else:
        # Only the private, validated copy is used here, never the source directory.
        shutil.copytree(seed, wiki_dir, dirs_exist_ok=True)
        regenerate_indexes(wiki_dir, preserve_custom=True)
    prepend_log_entry(
        wiki_dir,
        "Initialized the knowledge workspace.",
        date=occurred_at or datetime.now(UTC),
        kind="Initialization",
    )


def initialize_workspace(
    path: Path,
    *,
    conventions_style: ConventionsStyle = ConventionsStyle.DEFAULT,
    occurred_at: datetime | None = None,
    seed: Path | None = None,
) -> Workspace:
    root = path.expanduser().resolve(strict=False)
    missing = [root, *_missing_parents(root.parent)] if not path_exists(root) else []

    # A link that leads to itself is all that is still a link after it was resolved.
    if path_is_symlink(root) or (path_exists(root) and not path_is_dir(root)):
        raise UsageError(f"workspace target must be a new or empty directory: {root}")
    if path_exists(root):
        try:
            if any(root.iterdir()):
                raise UsageError(f"workspace target must be empty: {root}")
        except OSError as exc:
            raise WorkspaceError(f"could not inspect workspace target: {root}") from exc

    # A CLI and the manager can both observe an empty target. Record ownership only
    # after exclusive creation, so a failed attempt cannot undo the other one's work.
    directories: list[Path] = []
    files: list[Path] = []
    wiki_dir = root / "wiki"
    created_wiki = False
    try:
        for directory in reversed(missing):
            directory.mkdir()
            directories.append(directory)
        conventions_text = load_conventions(conventions_style)
        for filename, text in (
            (CONFIG_FILENAME, DEFAULT_CONFIG_TEXT),
            ("conventions.md", conventions_text),
        ):
            path = root / filename
            with path.open("x", encoding="utf-8") as file:
                files.append(path)
                file.write(text)
        raw_dir = root / "raw"
        raw_dir.mkdir()
        directories.append(raw_dir)
        wiki_dir.mkdir()
        created_wiki = True
        _populate_wiki(wiki_dir, seed, occurred_at)
        workspace = Workspace(root=root, config=load_workspace_config(root / CONFIG_FILENAME))
        findings = lint_bundle(workspace.wiki_dir, workspace)
        if has_errors(findings):
            codes = ", ".join(sorted({finding.code for finding in findings}))
            raise WorkspaceError(f"initialized workspace failed deterministic lint: {codes}")
        return workspace
    except BaseException as exc:
        if created_wiki:
            shutil.rmtree(wiki_dir, ignore_errors=True)
        for file_path in files:
            with suppress(OSError):
                file_path.unlink()
        for directory in reversed(directories):
            with suppress(OSError):
                directory.rmdir()
        if isinstance(exc, BundleWalkerError):
            raise
        if isinstance(exc, Exception):
            raise WorkspaceError(f"could not initialize workspace: {root}") from exc
        raise


def stable_source_paths(
    workspace: Workspace,
    sha256: str,
    slug: str,
    extension: Literal[".md", ".txt"],
) -> tuple[Path, str]:
    if _SHA256.fullmatch(sha256) is None:
        raise WorkspaceError("source identity must be a lowercase SHA-256 digest")
    if _SLUG.fullmatch(slug) is None:
        raise WorkspaceError(f"invalid source slug: {slug}")
    if extension not in {".md", ".txt"}:
        raise WorkspaceError("source extension must be .md or .txt")

    existing = _source_identities(workspace)
    if duplicate := existing.get(sha256):
        return duplicate

    other_digests = tuple(existing)
    prefix_length = _MINIMUM_DIGEST_PREFIX
    while prefix_length < len(sha256):
        prefix = sha256[:prefix_length]
        if not any(digest.startswith(prefix) for digest in other_digests):
            break
        prefix_length += 1

    while True:
        prefix = sha256[:prefix_length]
        stored_path = Path(workspace.config.raw_dir) / f"{prefix}-{slug}{extension}"
        absolute_path = workspace.root / stored_path
        concept_id = f"sources/{prefix}-{slug}"
        concept_path = workspace.wiki_dir / f"{concept_id}.md"
        raw_available = not path_exists(absolute_path) or _file_matches_digest(
            absolute_path, sha256
        )
        concept_available = not path_exists(concept_path) and not path_is_symlink(concept_path)
        if raw_available and concept_available:
            return stored_path, concept_id
        if prefix_length == len(sha256):
            raise WorkspaceError(f"source destination is occupied: {stored_path.as_posix()}")
        prefix_length += 1


def load_raw_source(path: Path, workspace: Workspace) -> RawSource:
    candidate = path.expanduser()
    if path_is_symlink(candidate) or not path_is_file(candidate):
        raise WorkspaceError(f"source must be a regular file: {candidate}")
    if candidate.suffix not in {".md", ".txt"}:
        raise WorkspaceError("source extension must be .md or .txt")

    try:
        most_bytes = _MAX_BYTES_OF_A_CHARACTER * workspace.config.max_source_characters
        if candidate.stat().st_size > most_bytes:
            raise _source_too_long(workspace)
        content = candidate.read_bytes()
    except OSError as exc:
        raise WorkspaceError(f"could not read source file: {candidate}") from exc
    return _raw_source_from_content(candidate.resolve(strict=True), content, workspace)


def _source_too_long(workspace: Workspace) -> WorkspaceError:
    limit = workspace.config.max_source_characters
    return WorkspaceError(f"source exceeds the configured limit of {limit} characters")


def load_inline_source(source_name: str, content: str, workspace: Workspace) -> RawSource:
    if (
        not source_name
        or len(source_name) > _INLINE_SOURCE_NAME_MAX
        or source_name in {".", ".."}
        or "/" in source_name
        or "\\" in source_name
        or any(unicodedata.category(character) == "Cc" for character in source_name)
    ):
        raise WorkspaceError("inline source name must be one safe filename")
    name = Path(source_name)
    if name.suffix not in {".md", ".txt"}:
        raise WorkspaceError("source extension must be .md or .txt")
    return _raw_source_from_content(name, content.encode("utf-8"), workspace)


def _raw_source_from_content(
    input_path: Path,
    content: bytes,
    workspace: Workspace,
) -> RawSource:
    extension_value = input_path.suffix
    if extension_value not in {".md", ".txt"}:
        raise WorkspaceError("source extension must be .md or .txt")
    extension = cast(Literal[".md", ".txt"], extension_value)
    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise WorkspaceError(f"source must contain valid UTF-8: {input_path}") from exc
    if len(text) > workspace.config.max_source_characters:
        raise _source_too_long(workspace)

    digest = hashlib.sha256(content).hexdigest()
    slug = _slugify(input_path.stem)
    stored_path, concept_id = stable_source_paths(
        workspace,
        digest,
        slug,
        extension,
    )
    return RawSource(
        input_path=input_path,
        content=content,
        text=text,
        sha256=digest,
        line_count=len(text.splitlines()),
        extension=extension,
        slug=slug,
        stored_relative_path=stored_path,
        concept_id=concept_id,
    )


def parse_workspace_config(text: str, *, source: str = CONFIG_FILENAME) -> WorkspaceConfig:
    try:
        values = tomllib.loads(text)
    except ValueError as exc:
        raise ConfigurationError(f"could not read workspace configuration: {source}") from exc

    return workspace_config_from_mapping(values, source=source)


def workspace_config_from_mapping(
    values: Mapping[str, object],
    *,
    source: str = CONFIG_FILENAME,
) -> WorkspaceConfig:
    """Validate an already parsed current-format configuration mapping."""

    expected = {
        "version",
        "wiki_dir",
        "raw_dir",
        "conventions_file",
        "max_source_characters",
    }
    if set(values) - {"agent_policy"} != expected:
        raise ConfigurationError(f"workspace configuration has unexpected keys: {source}")

    version = values["version"]
    max_characters = values["max_source_characters"]
    if type(version) is not int or version != 1:
        raise ConfigurationError("workspace configuration version must be 1")
    if type(max_characters) is not int or max_characters < 1:
        raise ConfigurationError("max_source_characters must be a positive integer")

    path_values: dict[str, str] = {}
    for key in ("wiki_dir", "raw_dir", "conventions_file"):
        normalized = normalize_workspace_config_path(values[key])
        if normalized is None:
            raise ConfigurationError(f"{key} must be a safe workspace-relative path")
        path_values[key] = normalized
    _require_paths_apart(path_values)

    return WorkspaceConfig(
        version=version,
        wiki_dir=path_values["wiki_dir"],
        raw_dir=path_values["raw_dir"],
        conventions_file=path_values["conventions_file"],
        max_source_characters=max_characters,
        agent_policy=AgentPolicy.from_table(values["agent_policy"])
        if "agent_policy" in values
        else None,
    )


def _require_paths_apart(paths: Mapping[str, str]) -> None:
    """Fail where configured paths get in the way of each other or of what BundleWalker keeps.

    A review replaces the wiki directory as a whole, and everything in it is a document. So
    neither the raw sources nor the conventions can be in there, nor can it be among the raw
    sources, which no review changes. The conventions may be.
    """
    for key, path in paths.items():
        for own in (PRIVATE_DIRECTORY, CONFIG_FILENAME):
            if paths_overlap(path, own):
                raise ConfigurationError(f"{key} must not be or be in {own}: {path}")
    for key in ("raw_dir", "conventions_file"):
        if paths_overlap(paths["wiki_dir"], paths[key]):
            raise ConfigurationError(
                f"wiki_dir and {key} must be apart, neither in the other: "
                f"{paths['wiki_dir']} and {paths[key]}"
            )


def read_workspace_config(path: Path) -> bytes:
    """Read a configuration file, but never much more than it may have."""
    try:
        with path.open("rb") as file:
            content = file.read(MAX_WORKSPACE_CONFIG_BYTES + 1)
    except OSError as exc:
        raise ConfigurationError(f"could not read workspace configuration: {path}") from exc
    if len(content) > MAX_WORKSPACE_CONFIG_BYTES:
        raise ConfigurationError("workspace configuration exceeds the supported size")
    return content


def load_workspace_config(path: Path) -> WorkspaceConfig:
    content = read_workspace_config(path)
    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ConfigurationError(f"could not read workspace configuration: {path}") from exc
    return parse_workspace_config(text, source=str(path))


def _slugify(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", normalized.casefold()).strip("-")
    return slug or "source"


def _source_identities(workspace: Workspace) -> dict[str, tuple[Path, str]]:
    identities: dict[str, tuple[Path, str]] = {}
    for document in OkfRepository(workspace.wiki_dir).scan().values():
        if document.metadata.type != "Source":
            continue
        extra = document.metadata.model_extra or {}
        digest = extra.get("source_sha256")
        raw_path_value = extra.get("raw_path")
        if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
            continue
        if not isinstance(raw_path_value, str) or relative_parts(raw_path_value) is None:
            continue
        identities.setdefault(digest, (Path(raw_path_value), document.concept_id))
    return identities


def _file_matches_digest(path: Path, expected: str) -> bool:
    if path_is_symlink(path) or not path_is_file(path):
        return False
    try:
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest() == expected
    except OSError:
        return False


def _missing_parents(path: Path) -> list[Path]:
    missing: list[Path] = []
    current = path
    while not path_exists(current):
        missing.append(current)
        current = current.parent
    return missing
