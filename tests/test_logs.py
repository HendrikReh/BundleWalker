# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""The opt-in diagnostic log."""

import logging

import pytest

from bundlewalker.logs import debug_requested, enable_debug_log


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1", True),
        ("true", True),
        (" YES ", True),
        ("on", True),
        ("", False),
        ("0", False),
        ("false", False),
        ("no", False),
        ("off", False),
        ("maybe", False),
    ],
)
def test_debug_is_requested_only_by_an_affirmative_value(value: str, expected: bool) -> None:
    assert debug_requested({"BUNDLEWALKER_DEBUG": value}) is expected


def test_debug_is_not_requested_without_the_variable() -> None:
    assert debug_requested({}) is False


def test_the_diagnostic_log_is_silent_until_it_is_enabled(
    capsys: pytest.CaptureFixture[str],
) -> None:
    logging.getLogger("bundlewalker.example").debug("a private path")

    assert capsys.readouterr().err == ""


def test_the_enabled_log_writes_bundlewalker_records_to_standard_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    enable_debug_log()

    logging.getLogger("bundlewalker.example").debug("recovered %s", "a transaction")

    captured = capsys.readouterr()
    assert captured.err == "DEBUG bundlewalker.example: recovered a transaction\n"
    assert captured.out == ""


def test_enabling_the_log_twice_does_not_repeat_records(
    capsys: pytest.CaptureFixture[str],
) -> None:
    enable_debug_log()
    enable_debug_log()

    logging.getLogger("bundlewalker.example").debug("once")

    assert capsys.readouterr().err == "DEBUG bundlewalker.example: once\n"


def test_the_enabled_log_includes_the_traceback_of_a_logged_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    enable_debug_log()

    try:
        raise ValueError("example failure")
    except ValueError as error:
        logging.getLogger("bundlewalker.example").debug("failed", exc_info=error)

    error_output = capsys.readouterr().err
    assert error_output.startswith("DEBUG bundlewalker.example: failed\nTraceback")
    assert error_output.endswith("ValueError: example failure\n")


@pytest.mark.parametrize("name", ["httpx", "httpcore", "openai", "anthropic", "pydantic_ai", ""])
def test_enabling_the_log_leaves_every_other_library_quiet(
    name: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    enable_debug_log()

    logger = logging.getLogger(name)
    logger.debug("request body with the user's documents")

    assert logger.isEnabledFor(logging.DEBUG) is False
    assert capsys.readouterr().err == ""
