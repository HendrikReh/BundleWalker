# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from datetime import UTC, datetime

import pytest
import yaml

from bundlewalker.domain import OkfMetadata
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.fields import parse_okf_instant
from bundlewalker.okf.frontmatter import load_frontmatter


def test_core_scalars_and_duplicate_keys() -> None:
    assert load_frontmatter("a: [on, off, yes, no, 012, 0o10, 1e3, '012', 2026-02-30]") == {
        "a": ["on", "off", "yes", "no", 12, 8, 1000.0, "012", "2026-02-30"]
    }
    for raw in ("a: {a: 1, a: 2}", "a: &x [*x]", "!!python/object:os.system {}"):
        with pytest.raises(yaml.YAMLError):
            load_frontmatter(raw)
    tags = ["on", "0o10", "012", "1e3"]
    written = render_document(OkfMetadata(type="Topic", tags=tags), "").split("---\n")[1]
    assert load_frontmatter(written) == yaml.safe_load(written) == {"type": "Topic", "tags": tags}


def test_timestamp_forms() -> None:
    assert parse_okf_instant("2026-09-02") == datetime(2026, 9, 2, tzinfo=UTC)
    assert parse_okf_instant("2026-09-02T12:00:00.1+02:00") == parse_okf_instant(
        "2026-09-02T10:00:00.1Z"
    )
    for value in ("2026-02-30", "2026-09-02 12:00:00", "2026-09-02T12:00:00+00:60"):
        assert parse_okf_instant(value) is None
