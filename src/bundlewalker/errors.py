# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from pathlib import Path


class BundleWalkerError(Exception):
    exit_code: ClassVar[int] = 1


class UsageError(BundleWalkerError):
    exit_code: ClassVar[int] = 2


class ConfigurationError(UsageError):
    pass


class ModelSetupProblem(StrEnum):
    """Why the selected model cannot be set up, before any request is sent."""

    MISSING_VARIABLE = "missing_variable"
    UNKNOWN_MODEL = "unknown_model"
    MISSING_PACKAGE = "missing_package"
    OTHER = "other"


class AgentConfigurationError(ConfigurationError):
    """The selected model cannot be used: unknown name, missing credential or package.

    The message is for local display and may quote the agent library's set-up hint. Adapters
    that answer a remote client build their own text from ``problem`` and ``variable``.
    """

    def __init__(
        self,
        message: str,
        *,
        problem: ModelSetupProblem = ModelSetupProblem.OTHER,
        variable: str | None = None,
    ) -> None:
        self.problem = problem
        self.variable = variable
        super().__init__(message)


class WorkspaceCompatibilityError(ConfigurationError):
    def __init__(self, status: str) -> None:
        self.status = status
        super().__init__(f"workspace is not current: {status}")


class WorkspaceError(BundleWalkerError):
    pass


class BackupError(BundleWalkerError):
    pass


class BackupVerificationError(BackupError):
    pass


class RestoreTargetError(UsageError):
    pass


class MigrationUnavailableError(UsageError):
    pass


class MigrationExecutionError(BundleWalkerError):
    """A migration that stopped on its way, and the backup that was made before it began."""

    def __init__(self, message: str, *, backup_path: Path, backup_sha256: str) -> None:
        self.backup_path = backup_path
        self.backup_sha256 = backup_sha256
        super().__init__(message)


class OkfError(BundleWalkerError):
    pass


class InvalidDocumentError(OkfError):
    """One file in the bundle is not a valid OKF document; the others may be fine."""

    def __init__(self, problem: str, path: Path) -> None:
        self.problem = problem
        self.path = path
        super().__init__(f"{problem}: {path}")


class ChangeSetError(BundleWalkerError):
    pass


class AgentFailure(StrEnum):
    """The kind of a failed model-backed run, as far as it is known without provider text."""

    CREDENTIALS_REJECTED = "credentials_rejected"
    MODEL_NOT_FOUND = "model_not_found"
    RATE_LIMITED = "rate_limited"
    REQUEST_REJECTED = "request_rejected"
    PROVIDER_FAILED = "provider_failed"
    PROVIDER_UNREACHABLE = "provider_unreachable"
    BUDGET_EXHAUSTED = "budget_exhausted"
    EVIDENCE_CHANGED = "evidence_changed"
    OUTPUT_REJECTED = "output_rejected"
    UNKNOWN = "unknown"


class AgentRunError(BundleWalkerError):
    """A model-backed run did not produce a usable result."""

    def __init__(self, message: str, *, reason: AgentFailure = AgentFailure.UNKNOWN) -> None:
        self.reason = reason
        super().__init__(message)


class TransactionError(BundleWalkerError):
    pass


class WorkspaceBusyError(TransactionError):
    """Another process kept the workspace to itself for longer than a command waits.

    Nothing is wrong with the workspace and nothing was changed; the same call can simply
    be made again.
    """


class ReviewPendingError(TransactionError):
    def __init__(self, review_id: str) -> None:
        self.review_id = review_id
        super().__init__(f"workspace already has a pending review: {review_id}")


class ReviewNotFoundError(TransactionError):
    pass


class ReviewMismatchError(TransactionError):
    pass


class ReviewStaleError(TransactionError):
    pass


class ReviewLintError(TransactionError):
    """The wiki would not pass lint with the pending review applied to it.

    The proposal passed lint when it was prepared, so something outside of it has changed
    since, usually a raw source of an earlier review. Nothing was changed for the review. It
    is still pending, and can be applied once lint passes again.
    """
