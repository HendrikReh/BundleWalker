# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Fixtures shared by every test."""

import logging
from collections.abc import Generator

import pytest

import bundlewalker.coordination as coordination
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


@pytest.fixture
def impatient_for_the_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wait a twentieth of a second for a busy workspace instead of half a minute."""
    monkeypatch.setattr(coordination, "LOCK_WAIT_SECONDS", 0.05)


@pytest.fixture(autouse=True)
def every_test_parses_its_own_documents() -> None:
    """Start each test without what an earlier test left in the parse cache."""
    clear_parse_cache()
