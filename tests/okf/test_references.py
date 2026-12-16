# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from bundlewalker.okf.bundle import BundleInfo
from bundlewalker.okf.references import Inventory, resolve_reference


def test_resolution_matrix() -> None:
    inventory = Inventory(
        {
            "metrics/new.md": "concept",
            "tables/t.md": "concept",
            "tables": "directory",
            "tables/my orders.md": "asset",
        }
    )

    def lookup(value: str, field: str = "superseded_by", legacy: bool = False):
        return resolve_reference(
            value,
            owner="metrics/old.md",
            field=field,
            bundle=BundleInfo() if legacy else BundleInfo(declared="0.3", version=(0, 3)),
            inventory=inventory,
        )

    assert lookup("new.md#claim").target == "metrics/new.md"
    assert lookup("../tables/my%20orders.md").kind == "asset"
    assert lookup("/tables/").kind == "directory"
    assert lookup("tables/t.md").kind == "missing"
    assert lookup("tables/t.md", legacy=True).fallback
    assert lookup("tables/t.md", "body", True).kind == "missing"
    for path in ("../../a", "/../a", "a%2fb", "a%00", "bad%gg"):
        assert lookup(path).kind == "invalid"
    for url in ("file:///tmp/x", "//remote/test", "urn:foo"):
        assert lookup(url).target is None
