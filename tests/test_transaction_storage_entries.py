# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Files that an operating system drops into transaction storage are not transaction entries.

Finder, Explorer and network file systems create bookkeeping files in any directory they
display. Recovery fails closed on entries it does not know, so it has to tell those files
apart from real tampering.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from bundlewalker.domain import (
    ReviewStatus,
)
from bundlewalker.errors import TransactionError
from bundlewalker.transactions import (
    TransactionDiagnosticStatus,
    apply_pending_review,
    discard_pending_review,
    get_pending_review,
    inspect_transaction_state,
    recover_transactions,
)
from bundlewalker.workspace import initialize_workspace
from tests.reviews import prepare_ingestion

NOW = datetime(2026, 7, 20, 9, 0, tzinfo=UTC)


_OS_METADATA_NAMES = [".DS_Store", "._transactions", ".localized", "Thumbs.db", "desktop.ini"]


@pytest.mark.parametrize("name", _OS_METADATA_NAMES)
def test_operating_system_files_in_transaction_storage_are_ignored(
    tmp_path: Path,
    name: str,
) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    first = prepare_ingestion(workspace)
    stray = first.transaction_dir.parent / name
    stray.write_bytes(b"\x00\x00\x00\x01Bud1")

    assert inspect_transaction_state(workspace) is TransactionDiagnosticStatus.PENDING
    recover_transactions(workspace)
    review = get_pending_review(workspace)
    assert review is not None
    assert review.status is ReviewStatus.PENDING
    discard_pending_review(workspace, first.transaction_id)

    assert inspect_transaction_state(workspace) is TransactionDiagnosticStatus.CLEAN
    second = prepare_ingestion(workspace, "other")
    apply_pending_review(workspace, second.transaction_id)
    assert get_pending_review(workspace) is None
    assert stray.read_bytes() == b"\x00\x00\x00\x01Bud1"


def test_an_unknown_file_in_transaction_storage_still_fails_closed(tmp_path: Path) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    prepared = prepare_ingestion(workspace)
    (prepared.transaction_dir.parent / "notes.txt").write_text("mine\n", encoding="utf-8")

    assert inspect_transaction_state(workspace) is TransactionDiagnosticStatus.MALFORMED
    with pytest.raises(TransactionError, match=r"invalid transaction entry: notes\.txt"):
        recover_transactions(workspace)


@pytest.mark.parametrize("kind", ["directory", "symlink"])
def test_only_regular_files_count_as_operating_system_files(tmp_path: Path, kind: str) -> None:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    prepared = prepare_ingestion(workspace)
    stray = prepared.transaction_dir.parent / ".DS_Store"
    if kind == "directory":
        stray.mkdir()
        (stray / "manifest.json").write_text("{}\n", encoding="utf-8")
    else:
        stray.symlink_to(prepared.transaction_dir)

    assert inspect_transaction_state(workspace) is TransactionDiagnosticStatus.MALFORMED
    with pytest.raises(TransactionError):
        recover_transactions(workspace)
