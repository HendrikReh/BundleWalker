# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Reviewed changes to a workspace, from the staged proposal to the replaced wiki.

A change is staged as an entry of the journal and waits there as the one pending review. An
apply accepts the review, stores its raw source and exchanges the wiki directory for the
staged one. It records every step before it takes it, so that the next command can finish or
undo what an interrupted process left behind.

The names below are what the rest of BundleWalker uses. Behind them:

- `operations` has the entry points, each of which takes the workspace lock.
- `prepare` stages a review, `reviews` shows it, and `commit` carries it out.
- `recovery` continues after an interruption. `swap` finds out which wiki tree is where, and
  `plan` decides what to do about it.
- `repair` sets aside what recovery refuses, and `diagnostics` only looks.
- `journal` has the records of an entry, and `storage` the directories that entries live in.
- `raw_files`, `live_wiki` and `other_programs` write to the workspace, and `disk` copies,
  compares and flushes trees.
"""

from __future__ import annotations

from bundlewalker.transactions.diagnostics import (
    TransactionDiagnosticStatus,
    inspect_transaction_state,
)
from bundlewalker.transactions.operations import (
    QuiescentWorkspace,
    apply_pending_review,
    discard_pending_review,
    ensure_no_pending_review,
    get_pending_review,
    prepare_transaction,
    quiescent_workspace,
    recover_transactions,
)
from bundlewalker.transactions.prepare import PreparedTransaction
from bundlewalker.transactions.repair import (
    QuarantinedTransactionEntry,
    TransactionRepair,
    repair_transactions,
)
from bundlewalker.transactions.reviews import TransactionReview

__all__ = [
    "PreparedTransaction",
    "QuarantinedTransactionEntry",
    "QuiescentWorkspace",
    "TransactionDiagnosticStatus",
    "TransactionRepair",
    "TransactionReview",
    "apply_pending_review",
    "discard_pending_review",
    "ensure_no_pending_review",
    "get_pending_review",
    "inspect_transaction_state",
    "prepare_transaction",
    "quiescent_workspace",
    "recover_transactions",
    "repair_transactions",
]
