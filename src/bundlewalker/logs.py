# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""BundleWalker's own diagnostic log, which stays off unless someone asks for it."""

from __future__ import annotations

import logging
import sys
from collections.abc import Mapping

LOGGER_NAME = "bundlewalker"
DEBUG_VARIABLE = "BUNDLEWALKER_DEBUG"
_AFFIRMATIVE = frozenset({"1", "true", "yes", "on"})


class _StandardErrorHandler(logging.Handler):
    """Write each record to whatever standard error is when the record arrives."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            sys.stderr.write(f"{self.format(record)}\n")
        except Exception:  # noqa: BLE001 - as the handlers of the standard library do
            self.handleError(record)


def debug_requested(environment: Mapping[str, str]) -> bool:
    """Return whether ``BUNDLEWALKER_DEBUG`` asks for the diagnostic log."""
    return environment.get(DEBUG_VARIABLE, "").strip().casefold() in _AFFIRMATIVE


def enable_debug_log() -> None:
    """Send BundleWalker's diagnostic log to standard error.

    Only the ``bundlewalker`` logger is switched on, and its records go nowhere else. HTTP and
    provider libraries log request bodies at debug level, and those hold the user's documents.
    """
    logger = logging.getLogger(LOGGER_NAME)
    if not any(isinstance(handler, _StandardErrorHandler) for handler in logger.handlers):
        handler = _StandardErrorHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
