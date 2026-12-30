# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Closed, safe-by-construction error translation for every delivery adapter."""

import logging
import re
from collections.abc import Generator
from contextlib import contextmanager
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
# Messages of the core that are fixed texts, so that they can be shown to anyone as they are.
_SAFE_MESSAGES = frozenset(
    {
        "an agent model is required; pass --model MODEL or set BUNDLEWALKER_MODEL",
        "change set source_sha256 does not match the raw source",
        "query answer citations cannot include raw line spans",
        "question must not be empty",
        "refresh target metadata exceeds supported producer limits",
        "search limit must be between 1 and 10",
    }
)
# Messages of the core that go on with a name from the workspace, and what is shown instead.
_SAFE_BEGINNINGS = {
    "refresh target must be a canonical Synthesis concept ID ": (
        "refresh target must be a canonical Synthesis concept ID"
    ),
    "refresh target does not exist:": "refresh target does not exist",
    "refresh target is not a Synthesis:": "refresh target is not a Synthesis",
}
_ENVIRONMENT_VARIABLE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_MAX_DETAIL_CHARACTERS = 1_000
_LOGGER = logging.getLogger(__name__)
_MODEL_SETUP_MESSAGES = {
    ModelSetupProblem.UNKNOWN_MODEL: (
        "the agent model name is not known; check --model or BUNDLEWALKER_MODEL"
    ),
    ModelSetupProblem.MISSING_PACKAGE: "the provider package for the agent model is not installed",
}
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
    AgentFailure.BUDGET_EXHAUSTED: (
        "Model run limit reached. Reduce the input or scope before retrying.",
        False,
    ),
    AgentFailure.EVIDENCE_CHANGED: (
        "A page changed during the model run. Review it before trying again.",
        False,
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


# What each failure of the core is called in public. One that is missing here goes by the name of
# the class that it is derived from.
_PUBLIC: dict[type[BundleWalkerError], tuple[ApplicationErrorCode, str]] = {
    BundleWalkerError: (ApplicationErrorCode.WORKSPACE_ERROR, "BundleWalker operation failed"),
    UsageError: (ApplicationErrorCode.INVALID_INPUT, "invalid input"),
    ConfigurationError: (
        ApplicationErrorCode.CONFIGURATION_ERROR,
        "workspace configuration is invalid",
    ),
    AgentConfigurationError: (
        ApplicationErrorCode.CONFIGURATION_ERROR,
        "the agent model cannot be used; check the model name and the provider credentials",
    ),
    AgentRunError: (ApplicationErrorCode.MODEL_FAILED, "model-backed operation failed"),
    WorkspaceCompatibilityError: (
        ApplicationErrorCode.WORKSPACE_INCOMPATIBLE,
        "workspace format is not supported for this operation",
    ),
    WorkspaceError: (ApplicationErrorCode.WORKSPACE_ERROR, "workspace operation failed"),
    OkfError: (ApplicationErrorCode.OKF_ERROR, "knowledge bundle operation failed"),
    InvalidDocumentError: (
        ApplicationErrorCode.OKF_ERROR,
        "a wiki file is not a valid OKF document; run lint to find it",
    ),
    ChangeSetError: (ApplicationErrorCode.CHANGE_INVALID, "proposed change is invalid"),
    TransactionError: (ApplicationErrorCode.TRANSACTION_FAILED, "transaction operation failed"),
    WorkspaceBusyError: (ApplicationErrorCode.WORKSPACE_BUSY, "workspace is busy; try again"),
    ReviewPendingError: (
        ApplicationErrorCode.REVIEW_PENDING,
        "workspace already has a pending review",
    ),
    ReviewNotFoundError: (ApplicationErrorCode.REVIEW_NOT_FOUND, "review was not found"),
    ReviewMismatchError: (
        ApplicationErrorCode.REVIEW_ID_MISMATCH,
        "review ID does not match the pending review",
    ),
    ReviewStaleError: (ApplicationErrorCode.REVIEW_STALE, "review is stale"),
    ReviewLintError: (
        ApplicationErrorCode.CHANGE_INVALID,
        "the wiki would not pass lint with this review applied; run lint to find the cause",
    ),
    BackupError: (ApplicationErrorCode.BACKUP_FAILED, "workspace backup or restore failed"),
    BackupVerificationError: (
        ApplicationErrorCode.BACKUP_INVALID,
        "backup archive verification failed",
    ),
    RestoreTargetError: (
        ApplicationErrorCode.RESTORE_TARGET_INVALID,
        "restore target must be a new or empty directory",
    ),
    MigrationUnavailableError: (
        ApplicationErrorCode.MIGRATION_UNAVAILABLE,
        "no complete workspace migration path is available",
    ),
    MigrationExecutionError: (
        ApplicationErrorCode.MIGRATION_FAILED,
        "workspace migration failed; restore the verified pre-upgrade backup",
    ),
}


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


@contextmanager
def public_errors(
    unreadable: str | None = None,
    *,
    causes: tuple[type[Exception], ...] = (OSError,),
) -> Generator[None]:
    """Report the core failures of a block as public errors, in async and in sync code.

    With ``unreadable``, ``causes`` that no core failure wraps are reported too, under that
    safe message. Without it they pass through.
    """
    try:
        yield
    except BundleWalkerError as exc:
        raise translate_error(exc) from exc
    except causes as exc:
        if unreadable is None:
            raise
        raise ApplicationError(ApplicationErrorCode.OKF_ERROR, unreadable) from exc


def _local_detail(error: BundleWalkerError, safe_message: str) -> str | None:
    """Return the core message as one bounded line, unless it adds nothing.

    What the file system said comes last, if it is behind the error: that the disk is full or
    a permission is missing is the part that tells what to do.
    """
    detail = " ".join(str(error).split())
    reason = _reason_of_the_system(error)
    if reason is not None and reason not in detail:
        detail = f"{detail}: {reason}"
    if not detail or detail == safe_message:
        return None
    if len(detail) > _MAX_DETAIL_CHARACTERS:
        return detail[: _MAX_DETAIL_CHARACTERS - 1] + "…"
    return detail


def _reason_of_the_system(error: BaseException) -> str | None:
    cause = error.__cause__
    while cause is not None:
        if isinstance(cause, OSError) and cause.strerror:
            return cause.strerror
        cause = cause.__cause__
    return None


def _translate(error: BundleWalkerError) -> ApplicationError:
    code, name = next(_PUBLIC[kind] for kind in type(error).__mro__ if kind in _PUBLIC)
    message = _safe_message(error) or name
    match error:
        case ReviewPendingError() if _REVIEW_ID.fullmatch(error.review_id):
            return ApplicationError(
                code,
                f"{message}: {error.review_id}",
                review_id=error.review_id,
            )
        case MigrationExecutionError():
            return ApplicationError(
                code,
                message,
                backup_archive_path=str(error.backup_path),
                backup_archive_sha256=error.backup_sha256,
            )
        case AgentRunError():
            return ApplicationError(code, message, retryable=_AGENT_FAILURES[error.reason][1])
        case WorkspaceBusyError():
            return ApplicationError(code, message, retryable=True)
        case _:
            return ApplicationError(code, message)


def _safe_message(error: BundleWalkerError) -> str | None:
    """Return what may be shown to anyone of this very failure, if that is more than its kind."""
    message = str(error)
    if message in _SAFE_MESSAGES:
        return message
    for beginning, shown in _SAFE_BEGINNINGS.items():
        if message.startswith(beginning):
            return shown
    if isinstance(error, AgentConfigurationError):
        return _safe_model_setup_message(error)
    if isinstance(error, AgentRunError):
        return _AGENT_FAILURES[error.reason][0]
    return None


def _safe_model_setup_message(error: AgentConfigurationError) -> str | None:
    """Build the public text from the problem's kind; the core message stays local."""
    variable = error.variable
    if (
        error.problem is ModelSetupProblem.MISSING_VARIABLE
        and variable is not None
        and _ENVIRONMENT_VARIABLE.fullmatch(variable) is not None
    ):
        return f"the agent model needs the {variable} environment variable"
    return _MODEL_SETUP_MESSAGES.get(error.problem)
