# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Everything that a diagnostic check can say, in the order of the catalog.

``diagnostics`` finds out which outcome applies. The texts are part of the doctor output and
of support reports, so they name no path, model or other value of the workspace.
"""

from bundlewalker.application.contracts import (
    DIAGNOSTIC_CHECK_CATALOG,
    DiagnosticCheck,
    DiagnosticSeverity,
)

_CATEGORY = dict(DIAGNOSTIC_CHECK_CATALOG)
_REINSTALL = "Reinstall BundleWalker in the active Python environment."
_NO_WORKSPACE = "because a usable workspace is unavailable."
_SET_ASIDE = (
    "run `bundlewalker workspace repair PATH`; it sets the state aside without deleting it."
)


def _outcome(
    code: str, severity: DiagnosticSeverity, summary: str, remediation: tuple[str, ...]
) -> DiagnosticCheck:
    return DiagnosticCheck(
        code=code,
        category=_CATEGORY[code],
        severity=severity,
        summary=summary,
        remediation=remediation,
    )


def _pass(code: str, summary: str) -> DiagnosticCheck:
    return _outcome(code, DiagnosticSeverity.PASS, summary, ())


def _warning(code: str, summary: str, *remediation: str) -> DiagnosticCheck:
    return _outcome(code, DiagnosticSeverity.WARNING, summary, remediation)


def _failure(code: str, summary: str, *remediation: str) -> DiagnosticCheck:
    return _outcome(code, DiagnosticSeverity.FAILURE, summary, remediation)


BUNDLEWALKER_AVAILABLE = _pass(
    "runtime.bundlewalker", "BundleWalker package identity is available."
)
BUNDLEWALKER_UNAVAILABLE = _failure(
    "runtime.bundlewalker", "BundleWalker package identity is unavailable.", _REINSTALL
)

PYTHON_SUPPORTED = _pass("runtime.python", "The active Python version is supported.")
PYTHON_UNSUPPORTED = _failure(
    "runtime.python",
    "The active Python version is not supported.",
    "Use Python 3.13 or Python 3.14.",
)

PLATFORM_SUPPORTED = _pass("runtime.platform", "The active operating system is supported.")
PLATFORM_UNSUPPORTED = _warning(
    "runtime.platform", "The active operating system is not supported.", "Use macOS or Linux."
)

DISCOVERY_FOUND = _pass("workspace.discovery", "A BundleWalker workspace configuration was found.")
DISCOVERY_NOT_FOUND = _failure(
    "workspace.discovery",
    "No usable BundleWalker workspace was found.",
    "Run `bundlewalker init PATH` or pass an existing workspace to `bundlewalker doctor PATH`.",
)
DISCOVERY_UNSAFE = _failure(
    "workspace.discovery",
    "An unsafe BundleWalker workspace configuration was found.",
    "Replace bundlewalker.toml with a regular non-linked configuration file.",
)

CONFIGURATION_VALID = _pass("workspace.configuration", "Workspace configuration is valid.")
CONFIGURATION_INVALID = _failure(
    "workspace.configuration",
    "Workspace configuration is invalid or unreadable.",
    "Restore a valid bundlewalker.toml configuration.",
)
CONFIGURATION_SKIPPED = _warning(
    "workspace.configuration",
    "Workspace configuration was not checked because discovery failed.",
)
CONFIGURATION_OF_OTHER_FORMAT = _warning(
    "workspace.configuration",
    "Current-format configuration parsing was not attempted for this workspace.",
)

_COMPATIBLE_VERSION = (
    "Run `bundlewalker workspace status PATH` with a compatible BundleWalker version."
)
FORMAT_CURRENT = _pass("workspace.compatibility", "The workspace format is current.")
FORMAT_UPGRADEABLE = _failure(
    "workspace.compatibility",
    "The workspace format requires an explicit upgrade.",
    "Run `bundlewalker workspace upgrade PATH` after reviewing the upgrade plan.",
)
FORMAT_TOO_NEW = _failure(
    "workspace.compatibility",
    "The workspace format is newer than this BundleWalker version supports.",
    _COMPATIBLE_VERSION,
)
FORMAT_UNSUPPORTED = _failure(
    "workspace.compatibility", "The workspace format is unsupported.", _COMPATIBLE_VERSION
)
FORMAT_SKIPPED = _warning(
    "workspace.compatibility",
    "Workspace compatibility was not checked because configuration is unavailable.",
)

STRUCTURE_VALID = _pass("workspace.structure", "Workspace structure is valid.")
STRUCTURE_INVALID = _failure(
    "workspace.structure",
    "Workspace structure is missing, linked, or has an unexpected kind.",
    "Restore the required workspace structure without symlinked managed paths.",
)
STRUCTURE_SKIPPED = _warning(
    "workspace.structure", f"Workspace structure was not checked {_NO_WORKSPACE}"
)

PERMISSIONS_VALID = _pass(
    "workspace.permissions", "Required workspace paths passed non-mutating access checks."
)
PERMISSIONS_INVALID = _failure(
    "workspace.permissions",
    "Required workspace paths are not readable, writable, and traversable.",
    "Correct workspace permissions before running write operations.",
)
PERMISSIONS_SKIPPED = _warning(
    "workspace.permissions", f"Workspace permissions were not checked {_NO_WORKSPACE}"
)

MODEL_CONFIGURED = _pass(
    "configuration.model", "An agent model is configured through BUNDLEWALKER_MODEL."
)
MODEL_MISSING = _warning(
    "configuration.model",
    "No agent model is configured.",
    "Set BUNDLEWALKER_MODEL to a supported provider model.",
)

CREDENTIAL_CONFIGURED = _pass("configuration.credential", "The OpenAI credential is configured.")
CREDENTIAL_MISSING = _warning(
    "configuration.credential",
    "The OpenAI credential is not configured.",
    "Set OPENAI_API_KEY before running model-backed operations.",
)
CREDENTIAL_OF_OTHER_PROVIDER = _warning(
    "configuration.credential",
    "Credential verification is unavailable for the configured provider.",
    "Review the configured provider documentation for credential requirements.",
)
CREDENTIAL_SKIPPED = _warning(
    "configuration.credential",
    "Provider credentials were not checked because no model is configured.",
)

TRANSACTIONS_CLEAN = _pass(
    "transactions.state", "No pending or interrupted transaction state was found."
)
TRANSACTIONS_PENDING = _warning(
    "transactions.state",
    "A valid pending review requires a decision.",
    "Run `bundlewalker review show`.",
    "Run `bundlewalker review apply <REVIEW_ID>` to accept it.",
    "Run `bundlewalker review discard <REVIEW_ID>` to reject it.",
)
TRANSACTIONS_BUSY = _warning(
    "transactions.state",
    "The workspace is busy with another operation.",
    "Rerun `bundlewalker doctor PATH` after the active operation finishes.",
)
TRANSACTIONS_INTERRUPTED = _failure(
    "transactions.state",
    "Interrupted transaction state requires recovery.",
    "Run a normal BundleWalker workspace command to trigger recovery.",
    f"If recovery keeps failing, {_SET_ASIDE}",
)
TRANSACTIONS_MALFORMED = _failure(
    "transactions.state",
    "Transaction state is malformed or ambiguous.",
    "Run `bundlewalker review show`; a damaged pending review is reported as stale "
    "and can be discarded.",
    f"If commands keep failing, {_SET_ASIDE}",
)
TRANSACTIONS_UNREADABLE = _failure(
    "transactions.state",
    "Transaction state could not be inspected safely.",
    "Run a normal BundleWalker workspace command to recover interrupted state.",
)
TRANSACTIONS_SKIPPED = _warning(
    "transactions.state", f"Transaction state was not checked {_NO_WORKSPACE}"
)

MCP_PACKAGE_AVAILABLE = _pass("mcp.package", "The MCP package is available.")
MCP_PACKAGE_UNAVAILABLE = _failure(
    "mcp.package",
    "The MCP package is unavailable or inconsistent.",
    "Reinstall BundleWalker with its MCP dependencies.",
)

MCP_ENTRYPOINT_AVAILABLE = _pass("mcp.entrypoint", "The bundlewalker-mcp entry point is available.")
MCP_ENTRYPOINT_UNAVAILABLE = _failure(
    "mcp.entrypoint", "The bundlewalker-mcp entry point is unavailable.", _REINSTALL
)

DISK_SPACE_AVAILABLE = _pass("storage.disk", "At least 1 GiB of disk space is available.")
DISK_SPACE_LOW = _warning(
    "storage.disk",
    "Less than 1 GiB of disk space is available.",
    "Free disk space before running write operations.",
)
DISK_SPACE_UNKNOWN = _warning(
    "storage.disk",
    "Available disk space could not be inspected.",
    "Check available disk space before running write operations.",
)
