# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from bundlewalker import __version__
from bundlewalker.domain import OkfMetadata
from bundlewalker.okf import provenance
from bundlewalker.okf.provenance import (
    OKF_VERSION,
    format_timestamp,
    generated_record,
    producer_actor,
    recorded_generator,
)


def test_bundlewalker_targets_okf_0_3() -> None:
    assert OKF_VERSION == "0.3"


def test_producer_actor_uses_the_okf_producer_version_form() -> None:
    assert __version__
    assert producer_actor() == f"bundlewalker/{__version__}"


def test_producer_actor_stays_well_formed_without_package_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(provenance, "__version__", "")

    assert producer_actor() == "bundlewalker/unknown"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (datetime(2026, 7, 15, 12, tzinfo=UTC), "2026-07-15T12:00:00Z"),
        (
            datetime(2026, 7, 15, 14, 30, 5, 123456, tzinfo=timezone(timedelta(hours=2))),
            "2026-07-15T12:30:05.123456Z",
        ),
        (datetime(2026, 7, 15, 12), "2026-07-15T12:00:00Z"),
    ],
)
def test_format_timestamp_writes_an_rfc_3339_utc_date_time(
    value: datetime,
    expected: str,
) -> None:
    assert format_timestamp(value) == expected


def test_generated_record_has_the_okf_by_and_at_keys() -> None:
    assert generated_record(
        by="bundlewalker/1.2.3",
        at=datetime(2026, 7, 15, 12, tzinfo=UTC),
    ) == {"by": "bundlewalker/1.2.3", "at": "2026-07-15T12:00:00Z"}


@pytest.mark.parametrize(
    ("generated", "expected"),
    [
        ({"by": "bundlewalker/0.5.0", "at": "2026-07-15T12:00:00Z"}, "bundlewalker/0.5.0"),
        ({"by": "human:ahormati"}, "human:ahormati"),
        ({"at": "2026-07-15T12:00:00Z"}, None),
        ({"by": ""}, None),
        ({"by": 7}, None),
        ("bundlewalker/0.5.0", None),
        (["bundlewalker/0.5.0"], None),
        (None, None),
    ],
)
def test_recorded_generator_reads_only_a_well_formed_actor(
    generated: object,
    expected: str | None,
) -> None:
    metadata = OkfMetadata.model_validate({"type": "Topic", "generated": generated})

    assert recorded_generator(metadata) == expected


def test_recorded_generator_is_absent_for_a_page_without_generation_record() -> None:
    assert recorded_generator(OkfMetadata(type="Topic")) is None
