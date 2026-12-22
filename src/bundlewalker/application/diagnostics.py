# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import importlib.util
import logging
import os
import platform
import re
import shutil
import stat
import sys
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import metadata as importlib_metadata
from pathlib import Path

from bundlewalker import __version__
from bundlewalker.application import diagnostic_outcomes as outcomes
from bundlewalker.application.contracts import (
    DiagnosticCheck,
    DiagnosticCounts,
    DiagnosticResult,
    DiagnosticSeverity,
    SupportReport,
)
from bundlewalker.application.errors import ApplicationError, ApplicationErrorCode
from bundlewalker.compatibility import (
    CURRENT_WORKSPACE_FORMAT,
    CompatibilityStatus,
    MigrationStep,
    classify_workspace_version,
    workspace_format_version,
)
from bundlewalker.errors import BundleWalkerError
from bundlewalker.files import DIRECTORY_FLAGS, path_is_file, path_is_symlink
from bundlewalker.transactions import (
    TransactionDiagnosticStatus,
    inspect_transaction_state,
)
from bundlewalker.workflows.context import (
    open_workspace_directory,
    safe_configured_parts,
)
from bundlewalker.workspace import (
    CONFIG_FILENAME,
    MAX_WORKSPACE_CONFIG_BYTES,
    Workspace,
    WorkspaceConfig,
    workspace_config_from_mapping,
)

_LOGGER = logging.getLogger(__name__)

ONE_GIB = 1024**3
MAX_MODEL_PREFIX_CHARACTERS = 128
_EXPECTED_MCP_ENTRYPOINT = "bundlewalker.interfaces.mcp:main"
_PACKAGE_IDENTITY = re.compile(r"^(?=.*[0-9])[A-Za-z0-9][A-Za-z0-9.!+_-]{0,79}$")
_TRANSACTION_OUTCOMES: Mapping[TransactionDiagnosticStatus, DiagnosticCheck] = {
    TransactionDiagnosticStatus.CLEAN: outcomes.TRANSACTIONS_CLEAN,
    TransactionDiagnosticStatus.PENDING: outcomes.TRANSACTIONS_PENDING,
    TransactionDiagnosticStatus.BUSY: outcomes.TRANSACTIONS_BUSY,
    TransactionDiagnosticStatus.INTERRUPTED: outcomes.TRANSACTIONS_INTERRUPTED,
    TransactionDiagnosticStatus.MALFORMED: outcomes.TRANSACTIONS_MALFORMED,
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _distribution_available(name: str) -> bool:
    try:
        importlib_metadata.distribution(name)
    except importlib_metadata.PackageNotFoundError:
        return False
    return True


def _console_script_targets(name: str) -> tuple[str, ...]:
    return tuple(
        entry_point.value
        for entry_point in importlib_metadata.entry_points(
            group="console_scripts",
            name=name,
        )
    )


def _find_command(name: str) -> str | None:
    """Return the path of an installed command, first of the one that belongs to this program.

    It lies beside the interpreter. That directory is not on the search path of a program that
    was started by its absolute path, as tools in an environment of their own are.
    """
    beside = shutil.which(name, path=os.path.dirname(sys.executable or ""))
    return beside or shutil.which(name)


def _disk_free(path: Path) -> int:
    return shutil.disk_usage(path).free


@dataclass(frozen=True, slots=True)
class DiagnosticsDependencies:
    environment: Mapping[str, str] | None = None
    bundlewalker_version: str = __version__
    python_version: tuple[int, int, int] = (
        sys.version_info.major,
        sys.version_info.minor,
        sys.version_info.micro,
    )
    platform_name: str = platform.system()
    clock: Callable[[], datetime] = _utc_now
    module_available: Callable[[str], bool] = _module_available
    distribution_available: Callable[[str], bool] = _distribution_available
    console_script_targets: Callable[[str], tuple[str, ...]] = _console_script_targets
    executable_lookup: Callable[[str], str | None] = _find_command
    permission_check: Callable[[Path, int], bool] = os.access
    disk_free: Callable[[Path], int] = _disk_free
    transaction_inspector: Callable[[Workspace], TransactionDiagnosticStatus] = (
        inspect_transaction_state
    )
    workspace_target_version: int = CURRENT_WORKSPACE_FORMAT
    workspace_migrations: Mapping[int, MigrationStep] | None = None


@dataclass(frozen=True, slots=True)
class _WorkspaceConfigSnapshot:
    root: Path
    root_device: int
    root_inode: int
    content: bytes


def _normalized_platform(name: str) -> str:
    normalized = name.strip().casefold()
    if normalized == "darwin":
        return "macos"
    if normalized in {"linux", "windows"}:
        return normalized
    return "other"


def _normalized_bundlewalker_version(version: str) -> str | None:
    normalized = version.strip()
    if _PACKAGE_IDENTITY.fullmatch(normalized) is None:
        return None
    return normalized


def _result(
    bundlewalker_version: str,
    python_version: tuple[int, int, int],
    platform_name: str,
    checks: tuple[DiagnosticCheck, ...],
) -> DiagnosticResult:
    counts = DiagnosticCounts(
        passed=sum(check.severity is DiagnosticSeverity.PASS for check in checks),
        warnings=sum(check.severity is DiagnosticSeverity.WARNING for check in checks),
        failures=sum(check.severity is DiagnosticSeverity.FAILURE for check in checks),
    )
    overall = (
        DiagnosticSeverity.FAILURE
        if counts.failures
        else DiagnosticSeverity.WARNING
        if counts.warnings
        else DiagnosticSeverity.PASS
    )
    return DiagnosticResult(
        overall=overall,
        bundlewalker_version=_normalized_bundlewalker_version(bundlewalker_version) or "unknown",
        python_version=".".join(str(value) for value in python_version),
        platform=_normalized_platform(platform_name),
        counts=counts,
        checks=checks,
    )


def _runtime_checks(dependencies: DiagnosticsDependencies) -> tuple[DiagnosticCheck, ...]:
    version = _normalized_bundlewalker_version(dependencies.bundlewalker_version)
    supported_python = dependencies.python_version[:2] in {(3, 13), (3, 14)}
    supported_platform = _normalized_platform(dependencies.platform_name) in {"macos", "linux"}
    return (
        outcomes.BUNDLEWALKER_UNAVAILABLE if version is None else outcomes.BUNDLEWALKER_AVAILABLE,
        outcomes.PYTHON_SUPPORTED if supported_python else outcomes.PYTHON_UNSUPPORTED,
        outcomes.PLATFORM_SUPPORTED if supported_platform else outcomes.PLATFORM_UNSUPPORTED,
    )


def _workspace_checks(
    start: Path | None,
    dependencies: DiagnosticsDependencies,
) -> tuple[tuple[DiagnosticCheck, ...], Workspace | None]:
    """Check the workspace step by step. After one that fails, the others are skipped."""
    config_path = _find_nearest_workspace_config(start)
    if isinstance(config_path, DiagnosticCheck):
        return (
            config_path,
            outcomes.CONFIGURATION_SKIPPED,
            outcomes.FORMAT_SKIPPED,
            outcomes.STRUCTURE_SKIPPED,
            outcomes.PERMISSIONS_SKIPPED,
        ), None
    try:
        snapshot = _read_selected_workspace_config(config_path)
        config = _inspect_selected_workspace_config(snapshot, dependencies)
    except (BundleWalkerError, OSError):
        return (
            outcomes.DISCOVERY_FOUND,
            outcomes.CONFIGURATION_INVALID,
            outcomes.FORMAT_SKIPPED,
            outcomes.STRUCTURE_SKIPPED,
            outcomes.PERMISSIONS_SKIPPED,
        ), None
    if isinstance(config, DiagnosticCheck):
        return (
            outcomes.DISCOVERY_FOUND,
            outcomes.CONFIGURATION_OF_OTHER_FORMAT,
            config,
            outcomes.STRUCTURE_SKIPPED,
            outcomes.PERMISSIONS_SKIPPED,
        ), None

    workspace = Workspace(root=snapshot.root, config=config)
    usable = (
        outcomes.DISCOVERY_FOUND,
        outcomes.CONFIGURATION_VALID,
        outcomes.FORMAT_CURRENT,
    )
    try:
        structure_valid = _workspace_root_matches_snapshot(snapshot) and _workspace_structure_valid(
            workspace
        )
    except (BundleWalkerError, OSError):
        structure_valid = False
    if not structure_valid:
        return (*usable, outcomes.STRUCTURE_INVALID, outcomes.PERMISSIONS_SKIPPED), None
    try:
        permissions_valid = _workspace_permissions_valid(workspace, dependencies.permission_check)
    except OSError:
        permissions_valid = False
    permissions = outcomes.PERMISSIONS_VALID if permissions_valid else outcomes.PERMISSIONS_INVALID
    return (*usable, outcomes.STRUCTURE_VALID, permissions), workspace


def _find_nearest_workspace_config(start: Path | None) -> Path | DiagnosticCheck:
    """Return the configuration file to check, or the outcome of not finding a usable one."""
    try:
        candidate = (start if start is not None else Path.cwd()).expanduser()
    except (OSError, RuntimeError):
        return outcomes.DISCOVERY_NOT_FOUND

    if candidate.name == CONFIG_FILENAME:
        try:
            candidate = candidate.parent.resolve(strict=False) / CONFIG_FILENAME
        except OSError:
            return outcomes.DISCOVERY_NOT_FOUND

    try:
        candidate_metadata = candidate.lstat()
    except FileNotFoundError:
        candidate_metadata = None
    except OSError:
        return outcomes.DISCOVERY_UNSAFE

    if candidate.name == CONFIG_FILENAME:
        if candidate_metadata is None:
            return outcomes.DISCOVERY_NOT_FOUND
        regular = stat.S_ISREG(candidate_metadata.st_mode)
        return candidate if regular else outcomes.DISCOVERY_UNSAFE

    try:
        candidate = candidate.resolve(strict=False)
        search_root = candidate.parent if path_is_file(candidate) else candidate
    except OSError:
        return outcomes.DISCOVERY_UNSAFE
    for directory in (search_root, *search_root.parents):
        config_path = directory / CONFIG_FILENAME
        try:
            config_metadata = config_path.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            return outcomes.DISCOVERY_UNSAFE
        regular = stat.S_ISREG(config_metadata.st_mode)
        return config_path if regular else outcomes.DISCOVERY_UNSAFE
    return outcomes.DISCOVERY_NOT_FOUND


def _inspect_selected_workspace_config(
    snapshot: _WorkspaceConfigSnapshot,
    dependencies: DiagnosticsDependencies,
) -> WorkspaceConfig | DiagnosticCheck:
    """Return the configuration, or the outcome for a format that this version does not use."""
    try:
        text = snapshot.content.decode("utf-8", errors="strict")
        parsed = tomllib.loads(text)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise BundleWalkerError("workspace configuration is invalid") from exc
    version = workspace_format_version(parsed)
    status = classify_workspace_version(
        version,
        target_version=dependencies.workspace_target_version,
        migrations=dependencies.workspace_migrations,
    )
    if status is CompatibilityStatus.CURRENT:
        return workspace_config_from_mapping(parsed)
    if status is CompatibilityStatus.UPGRADEABLE:
        return outcomes.FORMAT_UPGRADEABLE
    if status is CompatibilityStatus.TOO_NEW:
        return outcomes.FORMAT_TOO_NEW
    return outcomes.FORMAT_UNSUPPORTED


def _read_selected_workspace_config(config_path: Path) -> _WorkspaceConfigSnapshot:
    root_descriptor = os.open(config_path.parent, DIRECTORY_FLAGS)
    try:
        root_metadata = os.fstat(root_descriptor)
        if not stat.S_ISDIR(root_metadata.st_mode):
            raise OSError
        config_descriptor = os.open(
            CONFIG_FILENAME,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
            dir_fd=root_descriptor,
        )
        try:
            if not stat.S_ISREG(os.fstat(config_descriptor).st_mode):
                raise OSError
            content = bytearray()
            remaining = MAX_WORKSPACE_CONFIG_BYTES + 1
            while remaining:
                chunk = os.read(config_descriptor, min(65_536, remaining))
                if not chunk:
                    break
                content.extend(chunk)
                remaining -= len(chunk)
            if len(content) > MAX_WORKSPACE_CONFIG_BYTES:
                raise BundleWalkerError("workspace configuration exceeds the supported size")
        finally:
            os.close(config_descriptor)
    finally:
        os.close(root_descriptor)
    return _WorkspaceConfigSnapshot(
        root=config_path.parent,
        root_device=root_metadata.st_dev,
        root_inode=root_metadata.st_ino,
        content=bytes(content),
    )


def _workspace_root_matches_snapshot(snapshot: _WorkspaceConfigSnapshot) -> bool:
    metadata = snapshot.root.lstat()
    return stat.S_ISDIR(metadata.st_mode) and (
        metadata.st_dev,
        metadata.st_ino,
    ) == (snapshot.root_device, snapshot.root_inode)


def _workspace_structure_valid(workspace: Workspace) -> bool:
    root_metadata = workspace.root.lstat()
    if path_is_symlink(workspace.root) or not stat.S_ISDIR(root_metadata.st_mode):
        return False

    config_path = workspace.root / CONFIG_FILENAME
    if not _regular_unlinked_file(config_path):
        return False

    wiki_parts = safe_configured_parts(workspace.config.wiki_dir, "configured wiki path")
    raw_parts = safe_configured_parts(workspace.config.raw_dir, "configured raw path")
    conventions_parts = safe_configured_parts(
        workspace.config.conventions_file, "configured conventions path"
    )
    with open_workspace_directory(workspace, wiki_parts, "configured wiki path"):
        pass
    with open_workspace_directory(workspace, raw_parts, "configured raw path"):
        pass
    with open_workspace_directory(
        workspace,
        conventions_parts[:-1],
        "configured conventions path",
    ):
        pass
    return _regular_unlinked_file(workspace.conventions_file)


def _regular_unlinked_file(path: Path) -> bool:
    metadata = path.lstat()
    return not path_is_symlink(path) and stat.S_ISREG(metadata.st_mode)


def _workspace_permissions_valid(
    workspace: Workspace,
    permission_check: Callable[[Path, int], bool],
) -> bool:
    required_checks = (
        (workspace.root, (os.R_OK, os.W_OK, os.X_OK)),
        (workspace.root / CONFIG_FILENAME, (os.R_OK, os.W_OK)),
        (workspace.wiki_dir, (os.R_OK, os.W_OK, os.X_OK)),
        (workspace.raw_dir, (os.R_OK, os.W_OK, os.X_OK)),
        (workspace.conventions_file, (os.R_OK, os.W_OK)),
    )
    return all(permission_check(path, mode) for path, modes in required_checks for mode in modes)


def _configuration_checks(
    environment: Mapping[str, str],
) -> tuple[DiagnosticCheck, DiagnosticCheck]:
    model_present, openai_provider = _model_configuration_facts(
        environment.get("BUNDLEWALKER_MODEL", "")
    )
    if not model_present:
        return outcomes.MODEL_MISSING, outcomes.CREDENTIAL_SKIPPED
    if not openai_provider:
        return outcomes.MODEL_CONFIGURED, outcomes.CREDENTIAL_OF_OTHER_PROVIDER
    if environment.get("OPENAI_API_KEY", "").strip():
        return outcomes.MODEL_CONFIGURED, outcomes.CREDENTIAL_CONFIGURED
    return outcomes.MODEL_CONFIGURED, outcomes.CREDENTIAL_MISSING


def _model_configuration_facts(model_value: str) -> tuple[bool, bool]:
    bounded_value = model_value[:MAX_MODEL_PREFIX_CHARACTERS]
    meaningful_start = next(
        (index for index, character in enumerate(bounded_value) if not character.isspace()),
        None,
    )
    if meaningful_start is None:
        return False, False
    bounded_prefix = bounded_value[meaningful_start:].strip()
    separator_index = bounded_prefix.find(":")
    provider_prefix = (
        bounded_prefix[:separator_index].strip().casefold() if separator_index >= 0 else ""
    )
    return True, provider_prefix == "openai"


def _transaction_check(
    workspace: Workspace | None,
    inspector: Callable[[Workspace], TransactionDiagnosticStatus],
) -> DiagnosticCheck:
    if workspace is None:
        return outcomes.TRANSACTIONS_SKIPPED
    try:
        state = inspector(workspace)
    except (BundleWalkerError, OSError):
        return outcomes.TRANSACTIONS_UNREADABLE
    for status, outcome in _TRANSACTION_OUTCOMES.items():
        if state is status:  # A plain string would be equal to a status without being one.
            return outcome
    raise TypeError("transaction inspector returned an invalid status")


def _mcp_package_check(
    distribution_available: Callable[[str], bool],
    module_available: Callable[[str], bool],
) -> DiagnosticCheck:
    try:
        installed = distribution_available("mcp") and module_available("mcp")
    except (ImportError, AttributeError, ValueError, OSError):
        installed = False
    return outcomes.MCP_PACKAGE_AVAILABLE if installed else outcomes.MCP_PACKAGE_UNAVAILABLE


def _mcp_entrypoint_check(
    targets: Callable[[str], tuple[str, ...]],
    lookup: Callable[[str], str | None],
) -> DiagnosticCheck:
    try:
        installed = (
            targets("bundlewalker-mcp") == (_EXPECTED_MCP_ENTRYPOINT,)
            and lookup("bundlewalker-mcp") is not None
        )
    except (ImportError, AttributeError, ValueError, OSError):
        installed = False
    return outcomes.MCP_ENTRYPOINT_AVAILABLE if installed else outcomes.MCP_ENTRYPOINT_UNAVAILABLE


def _storage_check(
    start: Path | None,
    workspace: Workspace | None,
    disk_free: Callable[[Path], int],
) -> DiagnosticCheck:
    try:
        target = workspace.root if workspace is not None else start or Path.cwd()
    except (OSError, RuntimeError):
        return outcomes.DISK_SPACE_UNKNOWN
    try:
        free = disk_free(target)
    except OSError:
        return outcomes.DISK_SPACE_UNKNOWN
    return outcomes.DISK_SPACE_AVAILABLE if free >= ONE_GIB else outcomes.DISK_SPACE_LOW


class DiagnosticsApplication:
    def __init__(self, dependencies: DiagnosticsDependencies | None = None) -> None:
        self.dependencies = dependencies or DiagnosticsDependencies()

    def run(self, start: Path | None = None) -> DiagnosticResult:
        try:
            return self._run(start)
        except ApplicationError:
            raise
        except Exception as exc:
            _LOGGER.debug("diagnostic run failed", exc_info=exc)
            raise ApplicationError(
                ApplicationErrorCode.DIAGNOSTIC_FAILED,
                "diagnostic operation failed",
            ) from exc

    def _run(self, start: Path | None = None) -> DiagnosticResult:
        environment = (
            os.environ if self.dependencies.environment is None else self.dependencies.environment
        )
        workspace_checks, workspace = _workspace_checks(start, self.dependencies)
        checks = (
            *_runtime_checks(self.dependencies),
            *workspace_checks,
            *_configuration_checks(environment),
            _transaction_check(workspace, self.dependencies.transaction_inspector),
            _mcp_package_check(
                self.dependencies.distribution_available,
                self.dependencies.module_available,
            ),
            _mcp_entrypoint_check(
                self.dependencies.console_script_targets,
                self.dependencies.executable_lookup,
            ),
            _storage_check(start, workspace, self.dependencies.disk_free),
        )
        return _result(
            self.dependencies.bundlewalker_version,
            self.dependencies.python_version,
            self.dependencies.platform_name,
            checks,
        )

    def support_report(self, result: DiagnosticResult) -> SupportReport:
        try:
            return SupportReport(generated_at=self.dependencies.clock(), result=result)
        except Exception as exc:
            _LOGGER.debug("support report could not be built", exc_info=exc)
            raise ApplicationError(
                ApplicationErrorCode.DIAGNOSTIC_FAILED,
                "diagnostic operation failed",
            ) from exc
