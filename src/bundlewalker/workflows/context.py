# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Generator, Mapping
from contextlib import AbstractContextManager, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from bundlewalker.agents.budget import RunLimits, exhausted, selected
from bundlewalker.agents.common import AgentDependencies, AgentModel, resolve_model
from bundlewalker.errors import WorkspaceError
from bundlewalker.files import open_directory_below
from bundlewalker.okf.bundle import bundle_info
from bundlewalker.okf.derived import render_index
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.paths import relative_parts
from bundlewalker.retrieval import LexicalRetriever
from bundlewalker.workspace import Workspace


@dataclass(frozen=True, slots=True)
class ModelRun:
    """What one call of a model needs."""

    model: AgentModel
    dependencies: AgentDependencies


def prepare_model_run(
    workspace: Workspace,
    repository: OkfRepository,
    explicit_model: str | None,
    environment: Mapping[str, str] | None,
) -> ModelRun:
    dependencies = agent_dependencies(workspace, repository)
    return ModelRun(model=chosen_model(explicit_model, environment), dependencies=dependencies)


def chosen_model(explicit_model: str | None, environment: Mapping[str, str] | None) -> str:
    """Resolve a model against the given environment, or that of the process without one."""
    model = resolve_model(explicit_model, environment if environment is not None else os.environ)
    selected(model)
    return model


def agent_dependencies(workspace: Workspace, repository: OkfRepository) -> AgentDependencies:
    return AgentDependencies(
        repository=repository,
        retriever=LexicalRetriever(repository, workspace),
        conventions=read_context(
            workspace, workspace.config.conventions_file, "workspace conventions"
        ),
        root_index=root_context(workspace),
    )


def validate_repository_path(workspace: Workspace) -> None:
    """Verify that the configured wiki path has no linked directory component."""
    wiki_parts = safe_configured_parts(workspace.config.wiki_dir, "configured wiki path")
    with open_workspace_directory(workspace, wiki_parts, "configured wiki path"):
        pass


def safe_configured_parts(value: str, description: str) -> tuple[str, ...]:
    """Split one canonical, workspace-relative configured path."""
    parts = relative_parts(value)
    if parts is None:
        raise WorkspaceError(f"{description} is not a safe workspace-relative path")
    return parts


def open_workspace_directory(
    workspace: Workspace,
    parts: tuple[str, ...],
    description: str,
) -> AbstractContextManager[int]:
    """Open a workspace-anchored directory chain without following links."""
    return open_directory_below(
        workspace.root,
        parts,
        lambda reason: WorkspaceError(f"{description} {reason}"),
    )


@contextmanager
def _open_workspace_file(
    workspace: Workspace,
    parts: tuple[str, ...],
    description: str,
) -> Generator[int]:
    with open_workspace_directory(workspace, parts[:-1], description) as parent:
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor: int | None = None
        try:
            descriptor = os.open(parts[-1], flags, dir_fd=parent)
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode):
                raise OSError("not a regular file")
        except OSError as exc:
            if descriptor is not None:
                with suppress(OSError):
                    os.close(descriptor)
            if exc.errno in {None, errno.ELOOP}:
                reason = "contains a symlink or is not a regular file"
            else:
                reason = f"could not be opened: {exc.strerror}"
            raise WorkspaceError(f"{description} {reason}") from exc
        try:
            yield descriptor
        finally:
            with suppress(OSError):
                os.close(descriptor)


def read_context(workspace: Workspace, relative_path: str, description: str) -> str:
    """Read one regular UTF-8 workspace context file through anchored descriptors."""
    parts = safe_configured_parts(relative_path, description)
    with _open_workspace_file(workspace, parts, description) as descriptor:
        try:
            chunks: list[bytes] = []
            remaining = RunLimits().request_bytes
            while chunk := os.read(descriptor, min(65_536, remaining + 1)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise exhausted()
                chunks.append(chunk)
        except OSError as exc:
            raise WorkspaceError(f"could not read {description}") from exc
    try:
        return b"".join(chunks).decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise WorkspaceError(f"could not decode {description} as UTF-8") from exc


def root_context(workspace: Workspace) -> str:
    """Only a genuinely absent index permits a synthetic navigation page."""
    try:
        content = read_context(workspace, f"{workspace.config.wiki_dir}/index.md", "root index")
    except WorkspaceError as exc:
        if not isinstance(exc.__cause__, FileNotFoundError):
            raise
        root = workspace.wiki_dir
        listing = OkfRepository(root).children()
        repo = OkfRepository(root)
        return render_index(
            root,
            Path(),
            [root / name for name in listing.directories],
            [repo.get(item.concept_id) for item in listing.concepts],
        )
    bundle_info(content)
    return content
