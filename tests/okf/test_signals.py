# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from datetime import UTC, datetime

from bundlewalker.okf.fields import normalize_fields
from bundlewalker.okf.signals import evaluate


def test_current_verifications() -> None:
    now = datetime(2026, 9, 2, 10, tzinfo=UTC)
    raw = {
        "generated": {"by": "tool/1", "at": "2026-09-02T10:00:00Z"},
        "verified": [
            {"by": "human:user", "at": "2026-08-25"},
            {"by": "process:ci", "at": "2026-09-02T12:00:00+02:00"},
        ],
        "stale_after": "2026-09-02",
    }
    result = evaluate(normalize_fields(raw), now=now)
    assert (result.trust, result.current, result.historical, result.freshness) == (
        "machine-confirmed",
        1,
        1,
        "stale",
    )
    raw["verified"] = [{"by": "human:user", "at": "2026-09-02T10:00:00Z"}]
    assert evaluate(normalize_fields(raw), now=now).trust == "human-reviewed"
    raw["generated"] = {"by": "tool/1"}
    assert evaluate(normalize_fields(raw), now=now).trust == "unverified"
