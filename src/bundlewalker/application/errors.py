# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Closed, safe-by-construction error translation for every delivery adapter."""

import logging
import re
from dataclasses import dataclass, replace
from enum import StrEnum

from bundlewalker.errors import (
    AgentConfigurationError,
    AgentFailure,
    AgentRunError,
    BackupError,
    BackupVerificationError,
    BundleWalkerError,
    ChangeSetError,
    ConfigurationError,
    InvalidDocumentError,
    MigrationExecutionError,
    MigrationUnavailableError,
    ModelSetupProblem,
    OkfError,
    RestoreTargetError,
    ReviewLintError,
    ReviewMismatchError,
    ReviewNotFoundError,
    ReviewPendingError,
    ReviewStaleError,
    TransactionError,
    UsageError,
    WorkspaceBusyError,
    WorkspaceCompatibilityError,
    WorkspaceError,
)

_REVIEW_ID = re.compile(r"^[0-9a-f]{32}$")
_SAFE_USAGE_MESSAGES = frozenset(
    {
        "question must not be empty",
        "refresh target metadata exceeds supported producer limits",
        "search limit must be between 1 and 10",
    }
)
_SAFE_CONFIGURATION_MESSAGES = frozenset(
    {
        "an agent model is required; pass --model MODEL or set BUNDLEWALKER_MODEL",
    }
)
_SAFE_CHANGE_MESSAGES = frozenset(
    {
        "change set source_sha256 does not match the raw source",
    }
)
_SAFE_AGENT_MESSAGES = frozenset(
    {
        "query answer citations cannot include raw line spans",
    }
)
_ENVIRONMENT_VARIABLE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_MAX_DETAIL_CHARACTERS = 1_000
_LOGGER = logging.getLogger(__name__)
_MODEL_SETUP_MESSAGES = {
    ModelSetupProblem.UNKNOWN_MODEL: (
        "the agent model name is not known; check --model or BUNDLEWALKER_MODEL"
    ),
    ModelSetupProblem.MISSING_PACKAGE: "the provider package for the agent model is not installed",
}
_MODEL_SETUP_FALLBACK = (
    "the agent model cannot be used; check the model name and the provider credentials"
)
# The public message and whether trying again can help, for every kind of failed run.
_AGENT_FAILURES = {
    AgentFailure.CREDENTIALS_REJECTED: (
        "the model provider rejected the credentials or denied access to the model",
        False,
    ),
    AgentFailure.MODEL_NOT_FOUND: (
        "the model provider does not know the agent model; check the model name",
        False,
    ),
    AgentFailure.RATE_LIMITED: (
        "the model provider is limiting requests; try again later",
        True,
    ),
    AgentFailure.REQUEST_REJECTED: ("the model provider rejected the request", False),
    AgentFailure.PROVIDER_FAILED: (
        "the model provider reported a server error; try again later",
        True,
    ),
    AgentFailure.PROVIDER_UNREACHABLE: (
        "the model provider could not be reached; check the network connection",
        True,
    ),
    AgentFailure.OUTPUT_REJECTED: (
        "the model did not return a usable result; try again or use another model",
        True,
    ),
    AgentFailure.UNKNOWN: ("model-backed operation failed", True),
}


class ApplicationErrorCode(StrEnum):
    """The bounded error vocabulary exposed outside BundleWalker."""

    INVALID_INPUT = "invalid_input"
    CONFIGURATION_ERROR = "configuration_error"
    WORKSPACE_ERROR = "workspace_error"
    CONCEPT_NOT_FOUND = "concept_not_found"
    OKF_ERROR = "okf_error"
    CHANGE_INVALID = "change_invalid"
    MODEL_FAILED = "model_failed"
    REVIEW_PENDING = "review_pending"
    REVIEW_NOT_FOUND = "review_not_found"
    REVIEW_ID_MISMATCH = "review_id_mismatch"
    REVIEW_STALE = "review_stale"
    TRANSACTION_FAILED = "transaction_failed"
    WORKSPACE_BUSY = "workspace_busy"
    WORKSPACE_INCOMPATIBLE = "workspace_incompatible"
    BACKUP_INVALID = "backup_invalid"
    BACKUP_FAILED = "backup_failed"
    RESTORE_TARGET_INVALID = "restore_target_invalid"
    MIGRATION_UNAVAILABLE = "migration_unavailable"
    MIGRATION_FAILED = "migration_failed"
    DIAGNOSTIC_FAILED = "diagnostic_failed"


@dataclass(unsafe_hash=True)
class ApplicationError(Exception):
    """A public, serializable failure without provider or filesystem detail.

    ``detail`` is the exception to that: it is the core failure's own message, which names
    local files and identifiers. It is for the person at this machine. An adapter that answers
    a browser or a model host must not send it; the command line prints it.

    Treat an instance as read-only. The class is not frozen, because Python and its libraries
    attach to an exception while it travels: a traceback as it leaves a ``with`` block, notes,
    a cause. A frozen exception fails at the first of those instead of arriving.
    """

    code: ApplicationErrorCode
    safe_message: str
    retryable: bool = False
    review_id: str | None = None
    backup_archive_path: str | None = None
    backup_archive_sha256: str | None = None
    detail: str | None = None

    def __str__(self) -> str:
        return self.safe_message


def translate_error(error: BundleWalkerError) -> ApplicationError:
    """Map bounded core failures to the one public error vocabulary.

    The core failure and where it was raised go to the diagnostic log, which is off unless the
    person running BundleWalker turned it on.
    """
    _LOGGER.debug("%s: %s", type(error).__name__, error, exc_info=error)
    translated = _translate(error)
    return replace(translated, detail=_local_detail(error, translated.safe_message))


def _local_detail(error: BundleWalkerError, safe_message: str) -> str | None:
    """Return the core message as one bounded line, unless it adds nothing."""
    detail = " ".join(str(error).split())
    if not detail or detail == safe_message:
        return None
    if len(detail) > _MAX_DETAIL_CHARACTERS:
        return detail[: _MAX_DETAIL_CHARACTERS - 1] + "…"
    return detail


def _translate(error: BundleWalkerError) -> ApplicationError:
    if isinstance(error, ReviewPendingError):
        review_id = error.review_id if _REVIEW_ID.fullmatch(error.review_id) is not None else None
        return ApplicationError(
            ApplicationErrorCode.REVIEW_PENDING,
            (
                f"workspace already has a pending review: {review_id}"
                if review_id is not None
                else "workspace already has a pending review"
            ),
            review_id=review_id,
        )
    if isinstance(error, ReviewNotFoundError):
        return ApplicationError(
            ApplicationErrorCode.REVIEW_NOT_FOUND,
            "review was not found",
        )
    if isinstance(error, ReviewMismatchError):
        return ApplicationError(
            ApplicationErrorCode.REVIEW_ID_MISMATCH,
            "review ID does not match the pending review",
        )
    if isinstance(error, ReviewStaleError):
        return ApplicationError(
            ApplicationErrorCode.REVIEW_STALE,
            "review is stale",
        )
    if isinstance(error, ReviewLintError):
        return ApplicationError(
            ApplicationErrorCode.CHANGE_INVALID,
            "the wiki would not pass lint with this review applied; run lint to find the cause",
        )
    if isinstance(error, MigrationExecutionError):
        backup = error.backup
        return ApplicationError(
            ApplicationErrorCode.MIGRATION_FAILED,
            "workspace migration failed; restore the verified pre-upgrade backup",
            backup_archive_path=str(backup.archive_path) if backup is not None else None,
            backup_archive_sha256=backup.archive_sha256 if backup is not None else None,
        )
    if isinstance(error, MigrationUnavailableError):
        return ApplicationError(
            ApplicationErrorCode.MIGRATION_UNAVAILABLE,
            "no complete workspace migration path is available",
        )
    if isinstance(error, RestoreTargetError):
        return ApplicationError(
            ApplicationErrorCode.RESTORE_TARGET_INVALID,
            "restore target must be a new or empty directory",
        )
    if isinstance(error, BackupVerificationError):
        return ApplicationError(
            ApplicationErrorCode.BACKUP_INVALID,
            "backup archive verification failed",
        )
    if isinstance(error, BackupError):
        return ApplicationError(
            ApplicationErrorCode.BACKUP_FAILED,
            "workspace backup or restore failed",
        )
    if isinstance(error, WorkspaceCompatibilityError):
        return ApplicationError(
            ApplicationErrorCode.WORKSPACE_INCOMPATIBLE,
            "workspace format is not supported for this operation",
        )
    if isinstance(error, AgentConfigurationError):
        return ApplicationError(
            ApplicationErrorCode.CONFIGURATION_ERROR,
            _safe_model_setup_message(error),
        )
    if isinstance(error, ConfigurationError):
        return ApplicationError(
            ApplicationErrorCode.CONFIGURATION_ERROR,
            _exact_message_or_fallback(
                error,
                _SAFE_CONFIGURATION_MESSAGES,
                "workspace configuration is invalid",
            ),
        )
    if isinstance(error, UsageError):
        return ApplicationError(
            ApplicationErrorCode.INVALID_INPUT,
            _safe_usage_message(error),
        )
    if isinstance(error, WorkspaceError):
        return ApplicationError(
            ApplicationErrorCode.WORKSPACE_ERROR,
            "workspace operation failed",
        )
    if isinstance(error, InvalidDocumentError):
        return ApplicationError(
            ApplicationErrorCode.OKF_ERROR,
            "a wiki file is not a valid OKF document; run lint to find it",
        )
    if isinstance(error, OkfError):
        return ApplicationError(
            ApplicationErrorCode.OKF_ERROR,
            "knowledge bundle operation failed",
        )
    if isinstance(error, ChangeSetError):
        return ApplicationError(
            ApplicationErrorCode.CHANGE_INVALID,
            _exact_message_or_fallback(
                error,
                _SAFE_CHANGE_MESSAGES,
                "proposed change is invalid",
            ),
        )
    if isinstance(error, AgentRunError):
        message, retryable = _AGENT_FAILURES[error.reason]
        if str(error) in _SAFE_AGENT_MESSAGES:
            message = str(error)
        return ApplicationError(
            ApplicationErrorCode.MODEL_FAILED,
            message,
            retryable=retryable,
        )
    if isinstance(error, WorkspaceBusyError):
        return ApplicationError(
            ApplicationErrorCode.WORKSPACE_BUSY,
            "workspace is busy; try again",
            retryable=True,
        )
    if isinstance(error, TransactionError):
        return ApplicationError(
            ApplicationErrorCode.TRANSACTION_FAILED,
            "transaction operation failed",
        )
    return ApplicationError(
        ApplicationErrorCode.WORKSPACE_ERROR,
        "BundleWalker operation failed",
    )


def _safe_usage_message(error: UsageError) -> str:
    message = str(error)
    if message in _SAFE_USAGE_MESSAGES:
        return message
    if message.startswith("refresh target must be a canonical Synthesis concept ID "):
        return "refresh target must be a canonical Synthesis concept ID"
    if message.startswith("refresh target does not exist:"):
        return "refresh target does not exist"
    if message.startswith("refresh target is not a Synthesis:"):
        return "refresh target is not a Synthesis"
    return "invalid input"


def _safe_model_setup_message(error: AgentConfigurationError) -> str:
    """Build the public text from the problem's kind; the core message stays local."""
    variable = error.variable
    if (
        error.problem is ModelSetupProblem.MISSING_VARIABLE
        and variable is not None
        and _ENVIRONMENT_VARIABLE.fullmatch(variable) is not None
    ):
        return f"the agent model needs the {variable} environment variable"
    return _MODEL_SETUP_MESSAGES.get(error.problem, _MODEL_SETUP_FALLBACK)


def _exact_message_or_fallback(
    error: BundleWalkerError,
    allowed: frozenset[str],
    fallback: str,
) -> str:
    message = str(error)
    if message in allowed:
        return message
    return fallback
