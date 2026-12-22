# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What every lint rule needs to report a finding."""

from bundlewalker.domain import (
    MAX_LINT_MESSAGE_CHARACTERS,
    MAX_LINT_PATH_CHARACTERS,
    FindingOrigin,
    LintFinding,
    Severity,
)

_SEVERITY_ORDER = {
    Severity.ERROR: 0,
    Severity.WARNING: 1,
    Severity.INFO: 2,
}


def finding(
    severity: Severity,
    code: str,
    message: str,
    path: str | None = None,
) -> LintFinding:
    return LintFinding(
        origin=FindingOrigin.DETERMINISTIC,
        severity=severity,
        code=code,
        message=_bounded(message, MAX_LINT_MESSAGE_CHARACTERS),
        path=_bounded(path, MAX_LINT_PATH_CHARACTERS) if path is not None else None,
    )


def finding_order(item: LintFinding) -> tuple[int, str, str, str, str]:
    """Sort findings by severity first; the same findings always end up in the same order."""
    return (
        _SEVERITY_ORDER[item.severity],
        item.code,
        item.path or "",
        item.message,
        item.origin.value,
    )


def _bounded(value: str, maximum: int) -> str:
    if len(value) <= maximum:
        return value
    return f"{value[: maximum - 1]}…"
