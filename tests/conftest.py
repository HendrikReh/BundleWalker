# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fixtures shared by every test."""

import logging
from collections.abc import Generator

import pytest

from bundlewalker.okf.documents import clear_parse_cache


@pytest.fixture(autouse=True)
def diagnostic_log_is_off_unless_a_test_turns_it_on(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[None]:
    """Keep the opt-in debug log out of tests that did not ask for it, and reset it after."""
    monkeypatch.delenv("BUNDLEWALKER_DEBUG", raising=False)
    logger = logging.getLogger("bundlewalker")
    handlers, level, propagate = list(logger.handlers), logger.level, logger.propagate
    yield
    logger.handlers[:] = handlers
    logger.setLevel(level)
    logger.propagate = propagate


@pytest.fixture(autouse=True)
def every_test_parses_its_own_documents() -> None:
    """Start each test without what an earlier test left in the parse cache."""
    clear_parse_cache()
