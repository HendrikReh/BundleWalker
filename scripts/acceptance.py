# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Rehearse the accepted design on an installed, non-editable candidate. Emit counts only."""

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from benchmarks.collect import verify

CASES = {
    "A01": [
        "interfaces/web/test_browse_api.py::test_current_selection_agrees_across_adapters",
        "interfaces/test_agent_access.py",
        "interfaces/test_mcp_stdio.py::test_offline_profiles_over_stdio",
        "cli/test_ask.py",
    ],
    "A02": [
        "application/test_evidence_decisions.py::test_current_refresh_can_replace_explicitly_read_citations",
        "application/test_evidence_decisions.py::test_current_rechecks_legacy_resolution",
        "workflows/test_ask.py::test_current_no_op_rechecks_after_render",
        "application/test_snapshots.py::test_relationships_recheck_originals",
        "application/test_evidence_decisions.py::test_current_proposal_checks_rendered_graph",
        "application/test_evidence_decisions.py::test_expiry_while_closing_file_guards",
        "application/test_evidence_decisions.py::test_lost_original_blocks_pending_synthesis",
        "application/test_evidence_decisions.py::test_verify_binds_the_copied_tree",
        "test_transactions.py::test_review_reports_materialized_links",
        "test_transactions.py::test_materialization_changes_stale_the_review",
        "okf/test_derived.py::test_tree_diff_preserves_crlf_changes",
        "application/test_evidence_decisions.py::test_current_rechecks_partial_reads",
        "workflows/test_lint.py::test_lint_rejects_mixed_originals",
        "workflows/test_lint.py::test_semantic_lint_guards_final_ledger",
        "application/test_evidence_decisions.py::test_expiry_at_publication",
        "agents/test_ingest.py::test_ingestion_does_not_retry_output_against_changed_evidence",
        "application/test_evidence_decisions.py::test_current_model_read_rejects_late_evidence_drift",
        "workflows/test_ask.py::test_cited_revision_cannot_change_after_a_tool_read",
        "workflows/test_ingest.py::test_ingestion_rejects_revised_model_context",
    ],
    "A03": [
        "application/test_evidence_decisions.py::test_material_dependency_and_reverification",
        "interfaces/web/test_maintenance.py::test_update_preserves_original_and_redirects_after_apply",
        "test_evidence.py",
    ],
    "A04": [
        "interfaces/test_mcp_tools.py::test_handoff_does_not_authorize_resolution",
        "interfaces/test_mcp_tools.py::test_handoff_cannot_commit_during_owner_decision",
        "interfaces/test_mcp_tools.py::test_exact_handoff_id_and_private_events",
        "interfaces/test_mcp_stdio.py::test_transition_profiles_over_stdio",
        "application/test_facade.py::test_handoff_rejects_another_pending_review",
        "test_production_lifecycle_rehearsal.py::test_harness_orchestration_passes_in_development_environment",
    ],
    "A05": [
        "agents/test_query.py::test_budget_stops_before_another_request",
        "interfaces/test_mcp_tools.py::test_model_grants_precede_context_and_never_grant_source_or_semantics",
        "application/test_audit.py",
    ],
    "A06": [
        "interfaces/web/test_managed.py::test_cancel_archive_during_flat_inventory",
        "application/test_snapshots.py::test_inventory_checks_skipped_work",
        "application/test_snapshots.py::test_snapshot_preparation_observes_cancellation",
        "application/test_snapshots.py::test_library_cancels_long_batches",
        "interfaces/web/test_managed.py::test_archive_joins_writer_before_close",
        "okf/test_repository.py::test_readable_scan_stops_during_discovery",
        "okf/test_repository.py::test_strict_scan_stops_between_batches",
        "test_coordination.py::test_cancelled_worker_releases_turn_when_callers_loop_stops",
        "test_coordination.py::test_cancel_during_lock_attempt_releases_without_entering",
        "application/test_admission.py",
        "interfaces/test_mcp_tools.py::test_cancellation_immediately_after_persistence_leaves_review_discoverable",
    ],
    "A07": [
        "test_transactions.py::test_same_byte_retarget_preserves_the_edit",
        "test_transactions.py::test_lost_link_target_leaves_the_review_inspectable",
        "test_transactions.py::test_rollback_keeps_edits_to_both_wikis",
        "test_transactions.py::test_swap_preserves_same_byte_link_edit",
        "test_transactions.py::test_recovery_preserves_same_byte_link_edit",
        "test_transactions.py::test_recovery_restores_unchanged_linked_base",
        "test_transaction_interruptions.py",
        "test_transaction_crash_recovery.py",
        "test_transaction_raw_storage.py",
    ],
    "A08": [
        "test_historical_compatibility.py",
        "test_compatibility.py",
        "cli/test_workspace.py",
        "test_production_lifecycle_rehearsal.py::test_harness_rehearses_a_copy_of_a_historical_workspace",
    ],
    "A09": [
        "application/test_snapshots.py::test_library_and_counts_share_only_identical_revision_work",
        "test_retrieval.py::test_cache_off_warm_evicted_or_unavailable_return_same_rankings",
        "interfaces/test_agent_access.py",
        "application/test_snapshots.py::test_two_roots_match_direct_search_after_eviction_edits_and_swaps",
    ],
}


def fingerprint() -> str:
    digest = hashlib.sha256()
    paths = subprocess.check_output(
        [
            "git",
            "ls-files",
            "-co",
            "--exclude-standard",
            "-z",
            "--",
            "src",
            "frontend",
            "pyproject.toml",
            "uv.lock",
        ]
    )
    for name in sorted(set(paths.split(b"\0")) - {b""}):
        file = Path(os.fsdecode(name))
        if file.is_file():
            digest.update(name + b"\0" + hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def check(case: str, command: list[str], *, pytest: bool = False) -> dict[str, Any]:
    env = os.environ.copy()
    if case == "A09":
        env["BUNDLEWALKER_CACHE_MIB"] = "0"
    result = subprocess.run(command, capture_output=True, env=env, timeout=1800)
    outcome: dict[str, Any] = {"exit": result.returncode}
    ok = result.returncode == 0
    if pytest:
        counts = re.findall(
            rb"(\d+) (passed|failed|skipped|xfailed|xpassed|errors?)\b", result.stdout
        )
        passed = re.search(rb"(\d+) passed\b", result.stdout)
        outcome["passed"] = int(passed[1]) if passed else 0
        ok = ok and outcome["passed"] > 0 and {status for _, status in counts} == {b"passed"}
    outcome["ok"] = ok
    return outcome


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--run", required=True, type=str)
    args = parser.parse_args()
    if not re.fullmatch(r"[1-9]\d*-[1-9]\d*|local", args.run):
        parser.error("expected a run ID and attempt or local")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()

    def verify_candidate() -> None:
        try:
            verify(revision)
        except ValueError as exc:
            parser.error(str(exc))

    verify_candidate()
    fingerprint_before = fingerprint()
    print(
        json.dumps(
            {
                "base": revision,
                "product_sha256": fingerprint_before,
                "python": platform.python_version(),
                "system": platform.system(),
                "run": args.run,
            }
        ),
        flush=True,
    )
    py = sys.executable
    failed = False
    for case, tests in CASES.items():
        cmd = [
            py,
            "-m",
            "pytest",
            "-o",
            "addopts=",
            "-q",
            "--tb=no",
            "-m",
            "not eval",
            *["tests/" + test for test in tests],
        ]
        result = check(case, cmd, pytest=True)
        print(json.dumps({case: result}), flush=True)
        failed |= not result["ok"]
    extra = {
        "A10": [
            [
                py,
                "-m",
                "benchmarks.qualification",
                str(args.directory),
                "--revision",
                revision,
                "--run",
                args.run,
            ]
        ],
        "A11": [
            [
                py,
                "scripts/run_web_smoke.py",
                "--",
                "npm",
                "--prefix",
                "frontend",
                "run",
                "test:e2e",
            ],
            ["npm", "--prefix", "frontend", "run", "test:a11y"],
        ],
        "A12": [
            [py, "-m", "scripts.check_reference"],
            [
                py,
                "-m",
                "pytest",
                "-o",
                "addopts=",
                "-q",
                "--tb=no",
                "-m",
                "not eval",
                "tests/test_release_metadata.py",
                "-k",
                "performance_document or performance_contract or "
                "reviewed_benchmark or active_documentation_local_links",
            ],
        ],
    }
    for case, commands in extra.items():
        outcomes = [
            check(case, command, pytest=command[1:3] == ["-m", "pytest"]) for command in commands
        ]
        print(json.dumps({case: outcomes}), flush=True)
        failed |= not all(x["ok"] for x in outcomes)
    changed = fingerprint_before != fingerprint()
    verify_candidate()
    return int(failed or changed)


if __name__ == "__main__":
    raise SystemExit(main())
