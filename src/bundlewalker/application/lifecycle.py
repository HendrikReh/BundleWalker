# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from bundlewalker import __version__
from bundlewalker.application.contracts import (
    BackupResult,
    CompatibilityResult,
    QuarantinedEntryResult,
    RepairResult,
    RestoreResult,
    UpgradeResult,
)
from bundlewalker.application.errors import public_errors
from bundlewalker.backups import VerifiedBackup, create_workspace_backup, restore_workspace_backup
from bundlewalker.compatibility import (
    CURRENT_WORKSPACE_FORMAT,
    CompatibilityStatus,
    MigrationStep,
    WorkspaceCompatibility,
    inspect_workspace,
)
from bundlewalker.errors import (
    MigrationUnavailableError,
    WorkspaceCompatibilityError,
)
from bundlewalker.transactions import repair_transactions
from bundlewalker.upgrades import upgrade_workspace
from bundlewalker.workspace import discover_workspace


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _empty_migrations() -> Mapping[int, MigrationStep]:
    return {}


@dataclass(frozen=True, slots=True)
class LifecycleDependencies:
    """Injectable clock, version policy, and migration registry."""

    clock: Callable[[], datetime] = _utc_now
    bundlewalker_version: str = __version__
    target_version: int = CURRENT_WORKSPACE_FORMAT
    migrations: Mapping[int, MigrationStep] = field(default_factory=_empty_migrations)


class LifecycleApplication:
    """Synchronous adapter-neutral workspace lifecycle use cases."""

    def __init__(self, dependencies: LifecycleDependencies | None = None) -> None:
        self.dependencies = dependencies or LifecycleDependencies()

    def _inspect(self, start: Path | None) -> WorkspaceCompatibility:
        return inspect_workspace(
            start,
            target_version=self.dependencies.target_version,
            migrations=self.dependencies.migrations,
        )

    def status(self, start: Path | None = None) -> CompatibilityResult:
        with public_errors():
            inspected = self._inspect(start)
            return CompatibilityResult(
                installed_version=self.dependencies.bundlewalker_version,
                workspace_path=str(inspected.root),
                workspace_format=inspected.workspace_format_version,
                compatibility=inspected.status,
                readable=inspected.readable,
                writable=inspected.writable,
                upgrade_available=inspected.upgrade_available,
            )

    def backup(self, output: Path, start: Path | None = None) -> BackupResult:
        with public_errors():
            inspected = self._inspect(start)
            if inspected.status is not CompatibilityStatus.CURRENT:
                raise WorkspaceCompatibilityError(inspected.status)
            verified = create_workspace_backup(
                discover_workspace(inspected.root),
                output,
                clock=self.dependencies.clock,
                bundlewalker_version=self.dependencies.bundlewalker_version,
            )
            return _backup_result(verified)

    def restore(self, archive: Path, target: Path) -> RestoreResult:
        with public_errors():
            restored = restore_workspace_backup(archive, target)
            backup = restored.backup
            return RestoreResult(
                target_path=str(restored.workspace.root),
                archive_sha256=backup.archive_sha256,
                workspace_format=backup.manifest.workspace_format_version,
                file_count=backup.file_count,
                byte_count=backup.byte_count,
            )

    def repair(self, start: Path | None = None) -> RepairResult:
        """Set aside private transaction state that automatic recovery refuses to act on."""
        with public_errors():
            inspected = self._inspect(start)
            if inspected.status is not CompatibilityStatus.CURRENT:
                raise WorkspaceCompatibilityError(inspected.status)
            repair = repair_transactions(
                discover_workspace(inspected.root),
                occurred_at=self.dependencies.clock(),
            )
            return RepairResult(
                status=(
                    "repaired"
                    if repair.quarantined or repair.restored_wiki_from is not None
                    else "clean"
                ),
                workspace_path=str(inspected.root),
                restored_wiki=repair.restored_wiki_from is not None,
                quarantined=tuple(
                    QuarantinedEntryResult(
                        name=entry.name,
                        quarantine_path=str(entry.quarantine_path),
                        reason=entry.reason,
                    )
                    for entry in repair.quarantined
                ),
            )

    def upgrade(
        self,
        start: Path | None = None,
        *,
        backup_dir: Path | None = None,
    ) -> UpgradeResult:
        with public_errors():
            inspected = self._inspect(start)
            if inspected.status in {
                CompatibilityStatus.TOO_NEW,
                CompatibilityStatus.UNSUPPORTED,
            }:
                if inspected.workspace_format_version < self.dependencies.target_version:
                    raise MigrationUnavailableError(
                        "no complete workspace migration path is available"
                    )
                raise WorkspaceCompatibilityError(inspected.status)
            workspace = discover_workspace(inspected.root)
            outcome = upgrade_workspace(
                workspace,
                backup_dir=backup_dir or inspected.root.parent,
                target_version=self.dependencies.target_version,
                migrations=self.dependencies.migrations,
                clock=self.dependencies.clock,
            )
            return UpgradeResult(
                status=outcome.status,
                workspace_path=str(inspected.root),
                source_version=outcome.source_version,
                target_version=outcome.target_version,
                backup=_backup_result(outcome.backup) if outcome.backup is not None else None,
            )


def _backup_result(verified: VerifiedBackup) -> BackupResult:
    return BackupResult(
        archive_path=str(verified.archive_path),
        archive_sha256=verified.archive_sha256,
        created_at=verified.manifest.created_at,
        workspace_format=verified.manifest.workspace_format_version,
        file_count=verified.file_count,
        byte_count=verified.byte_count,
    )
