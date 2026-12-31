# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from tests.historical_fixtures import HistoricalFixtures

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "scripts/rehearse_production_lifecycle.py"


def _load_harness() -> ModuleType:
    spec = importlib.util.spec_from_file_location("production_lifecycle_rehearsal", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


HARNESS = _load_harness()


TOOLS_OF_0_4_0 = {
    "apply_review",
    "ask",
    "discard_review",
    "get_pending_review",
    "lint",
    "prepare_ingestion",
    "prepare_refresh",
    "prepare_synthesis",
    "search_concepts",
    "workspace_status",
}
TOOLS_OF_0_6_0 = TOOLS_OF_0_4_0 | {"concept_evidence"}
# This checkout must offer the tools of the newest row in the harness. A change of the tools
# therefore needs a new row before the release that contains it.
REHEARSAL_VERSION = ".".join(str(part) for part in HARNESS.TOOLS_SINCE[-1][0])


def _rehearsal_distribution_version(_: str) -> str:
    return REHEARSAL_VERSION


def _portable_workspace(root: Path) -> Path:
    root.mkdir()
    (root / "bundlewalker.toml").write_text("version = 1\n", encoding="utf-8")
    (root / "conventions.md").write_text("# Conventions\n", encoding="utf-8")
    (root / "raw").mkdir()
    (root / "wiki" / "topics").mkdir(parents=True)
    (root / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
    return root


def _entrypoint(name: str) -> str:
    entrypoint = shutil.which(name)
    assert entrypoint is not None
    return entrypoint


@pytest.fixture
def rehearse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., tuple[int, dict[str, Any]]]:
    """Run the harness against this checkout as if it were the newest known release."""
    monkeypatch.setattr(HARNESS, "distribution_version", _rehearsal_distribution_version)

    def run(*extra: str, cli: str = "bundlewalker") -> tuple[int, dict[str, Any]]:
        run_root = tmp_path / "run"
        exit_code = HARNESS.main(
            [
                "--version",
                REHEARSAL_VERSION,
                "--run-root",
                str(run_root),
                "--evidence-dir",
                str(run_root / "evidence"),
                "--bundlewalker",
                _entrypoint(cli),
                "--bundlewalker-mcp",
                _entrypoint("bundlewalker-mcp"),
                *extra,
            ]
        )
        evidence = json.loads((run_root / "evidence/evidence.json").read_text(encoding="utf-8"))
        return exit_code, evidence

    return run


@pytest.mark.parametrize(
    "value",
    ["0.4.0rc1", "0.4.0rc19", "0.4.0", "0.4.1rc1", "0.10.0", "0.10.0rc2", "1.0.0", "12.3.45"],
)
def test_version_validation_accepts_releases_and_candidates(value: str) -> None:
    assert HARNESS.validate_release_version(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "",
        "0.10",
        "0.10.0.1",
        "0.10.0a2",
        "0.10.0rc0",
        "0.10.0rc01",
        "0.010.0",
        "v0.10.0",
        " 0.10.0",
        "0.10.0 ",
        "0.10.0\n",
        "0.10.0; echo unsafe",
        "0.10.0+local",
        "\u0661.0.0",
    ],
)
def test_version_validation_rejects_every_other_shape(value: str) -> None:
    with pytest.raises(ValueError, match="exact release or release candidate"):
        HARNESS.validate_release_version(value)


@pytest.mark.parametrize("value", ["0.3.9", "0.3.0rc1", "0.0.1"])
def test_version_validation_rejects_releases_before_the_first_public_one(value: str) -> None:
    with pytest.raises(ValueError, match=r"from 0\.4\.0 on"):
        HARNESS.validate_release_version(value)


@pytest.mark.parametrize(
    ("version", "tools"),
    [
        ("0.4.0rc3", TOOLS_OF_0_4_0),
        ("0.5.0", TOOLS_OF_0_4_0),
        ("0.6.0rc1", TOOLS_OF_0_6_0),
        ("0.6.0", TOOLS_OF_0_6_0),
        ("0.10.0", TOOLS_OF_0_6_0),
    ],
)
def test_expected_tools_follow_the_version(version: str, tools: set[str]) -> None:
    assert HARNESS.expected_tools(version) == tools


def test_sanitization_replaces_run_root_recursively_and_bounds_output(tmp_path: Path) -> None:
    root = tmp_path / "private-root"
    nested = {
        "path": str(root / "workspace"),
        "items": [f"before {root}/archive.zip after", {"plain": "safe"}],
    }

    assert HARNESS.sanitize_value(nested, root) == {
        "path": "$RUN_ROOT/workspace",
        "items": ["before $RUN_ROOT/archive.zip after", {"plain": "safe"}],
    }
    bounded = HARNESS.bounded_text("x" * 25_000 + str(root), root)
    assert len(bounded) <= HARNESS.MAX_CAPTURE_CHARACTERS + len(HARNESS.TRUNCATION_MARKER)
    assert str(root) not in bounded
    assert HARNESS.TRUNCATION_MARKER in bounded


def test_run_command_records_safe_success_and_failure(tmp_path: Path) -> None:
    success = HARNESS.run_command(
        [sys.executable, "-c", "print('ok')"],
        cwd=tmp_path,
        run_root=tmp_path,
    )
    failure = HARNESS.run_command(
        [sys.executable, "-c", "import sys; print('bad', file=sys.stderr); sys.exit(7)"],
        cwd=tmp_path,
        run_root=tmp_path,
    )

    assert success["exit_code"] == 0
    assert success["stdout"] == "ok\n"
    assert failure["exit_code"] == 7
    assert failure["stderr"] == "bad\n"
    assert success["cwd"] == "$RUN_ROOT"
    assert isinstance(success["elapsed_seconds"], float)


def test_write_evidence_is_atomic_sanitized_and_newline_terminated(tmp_path: Path) -> None:
    root = tmp_path / "run"
    output = root / "evidence" / "evidence.json"

    HARNESS.write_evidence(
        output,
        {"result": "passed", "workspace": str(root / "original")},
        root,
    )

    assert not output.with_suffix(".json.tmp").exists()
    assert output.read_text(encoding="utf-8").endswith("\n")
    assert json.loads(output.read_text(encoding="utf-8")) == {
        "result": "passed",
        "workspace": "$RUN_ROOT/original",
    }


def test_doctor_report_preservation_rejects_external_symlink(tmp_path: Path) -> None:
    run_root = tmp_path / "run"
    raw_dir = run_root / "raw-doctor"
    raw_dir.mkdir(parents=True)
    outside = tmp_path / "outside.json"
    outside.write_text('{"private": "external"}\n', encoding="utf-8")
    raw_report = raw_dir / "doctor.json"
    raw_report.symlink_to(outside)
    evidence_report = run_root / "evidence" / "doctor.json"

    with pytest.raises(HARNESS.RehearsalFailure, match="regular file inside the run root"):
        HARNESS._preserve_doctor_report(
            raw_report,
            evidence_report,
            run_root=run_root,
            category="doctor",
        )

    assert outside.read_text(encoding="utf-8") == '{"private": "external"}\n'
    assert raw_report.is_symlink()
    assert raw_report.resolve() == outside.resolve()
    assert not evidence_report.exists()


def test_doctor_report_preservation_keeps_raw_and_publishes_only_sanitized_evidence(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "run"
    raw_dir = run_root / "raw-doctor"
    raw_dir.mkdir(parents=True)
    raw_report = raw_dir / "original-raw.json"
    raw_payload = {
        "workspace": str(run_root / "original"),
        "nested": [{"path": str(run_root / "original" / "wiki")}],
    }
    raw_text = json.dumps(raw_payload) + "\n"
    raw_report.write_text(raw_text, encoding="utf-8")
    evidence_dir = run_root / "evidence"
    evidence_report = evidence_dir / "original-doctor.json"

    HARNESS._preserve_doctor_report(
        raw_report,
        evidence_report,
        run_root=run_root,
        category="doctor_report",
    )

    assert raw_report.read_text(encoding="utf-8") == raw_text
    assert evidence_report.parent == evidence_dir
    assert not evidence_report.is_relative_to(raw_dir)
    assert not (evidence_dir / raw_report.name).exists()
    assert json.loads(evidence_report.read_text(encoding="utf-8")) == {
        "workspace": "$RUN_ROOT/original",
        "nested": [{"path": "$RUN_ROOT/original/wiki"}],
    }


def test_doctor_report_preservation_keeps_post_read_replacement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_root = tmp_path / "run"
    raw_dir = run_root / "raw-doctor"
    raw_dir.mkdir(parents=True)
    raw_report = raw_dir / "doctor.json"
    owned = '{"owned": true}\n'
    raw_report.write_text(owned, encoding="utf-8")
    verified_report = raw_dir / "verified.json"
    replacement = '{"replacement": "must remain"}\n'
    evidence_report = run_root / "evidence" / "doctor.json"
    original_loads = HARNESS.json.loads

    def replace_after_read(value: str | bytes | bytearray) -> object:
        payload: object = original_loads(value)
        raw_report.rename(verified_report)
        raw_report.write_text(replacement, encoding="utf-8")
        return payload

    monkeypatch.setattr(HARNESS.json, "loads", replace_after_read)

    with pytest.raises(HARNESS.RehearsalFailure, match="doctor report changed") as failure:
        HARNESS._preserve_doctor_report(
            raw_report,
            evidence_report,
            run_root=run_root,
            category="doctor_report",
        )

    assert failure.value.category == "doctor_report"
    assert "must remain" not in failure.value.message
    assert raw_report.read_text(encoding="utf-8") == replacement
    assert verified_report.read_text(encoding="utf-8") == owned
    assert not evidence_report.exists()


def test_doctor_report_preservation_rejects_nonregular_file(tmp_path: Path) -> None:
    run_root = tmp_path / "run"
    raw_report = run_root / "raw-doctor" / "doctor.json"
    raw_report.mkdir(parents=True)
    evidence_report = run_root / "evidence" / "doctor.json"

    with pytest.raises(HARNESS.RehearsalFailure, match="regular file inside the run root"):
        HARNESS._preserve_doctor_report(
            raw_report,
            evidence_report,
            run_root=run_root,
            category="doctor",
        )

    assert raw_report.is_dir()
    assert not evidence_report.exists()


def test_doctor_report_preservation_rejects_oversized_raw_report(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "run"
    raw_dir = run_root / "raw-doctor"
    raw_dir.mkdir(parents=True)
    raw_report = raw_dir / "doctor.json"
    raw_report.write_bytes(b'{"value":"' + b"x" * HARNESS.MAX_DOCTOR_REPORT_BYTES + b'"}')
    evidence_report = run_root / "evidence" / "doctor.json"

    with pytest.raises(HARNESS.RehearsalFailure, match="raw doctor report exceeds"):
        HARNESS._preserve_doctor_report(
            raw_report,
            evidence_report,
            run_root=run_root,
            category="doctor",
        )

    assert raw_report.is_file()
    assert raw_report.stat().st_size > HARNESS.MAX_DOCTOR_REPORT_BYTES
    assert not evidence_report.exists()


def test_doctor_report_preservation_rejects_oversized_sanitized_report(
    tmp_path: Path,
) -> None:
    run_root = tmp_path / "run"
    raw_dir = run_root / "raw-doctor"
    raw_dir.mkdir(parents=True)
    raw_report = raw_dir / "doctor.json"
    raw_report.write_text(
        json.dumps({"items": [0] * 180_000}, separators=(",", ":")),
        encoding="utf-8",
    )
    assert raw_report.stat().st_size < HARNESS.MAX_DOCTOR_REPORT_BYTES
    evidence_report = run_root / "evidence" / "doctor.json"

    with pytest.raises(HARNESS.RehearsalFailure, match="sanitized doctor report exceeds"):
        HARNESS._preserve_doctor_report(
            raw_report,
            evidence_report,
            run_root=run_root,
            category="doctor",
        )

    assert raw_report.is_file()
    assert raw_report.stat().st_size < HARNESS.MAX_DOCTOR_REPORT_BYTES
    assert not evidence_report.exists()


def test_portable_tree_digest_is_stable_and_excludes_private_state(tmp_path: Path) -> None:
    first = _portable_workspace(tmp_path / "first")
    second = _portable_workspace(tmp_path / "second")
    (first / ".bundlewalker").mkdir()
    (first / ".bundlewalker" / "private.json").write_text("private", encoding="utf-8")

    assert HARNESS.portable_tree_sha256(first) == HARNESS.portable_tree_sha256(second)
    (second / "wiki" / "index.md").write_text("# Changed\n", encoding="utf-8")
    assert HARNESS.portable_tree_sha256(first) != HARNESS.portable_tree_sha256(second)


def test_portable_tree_digest_unambiguously_frames_entries(tmp_path: Path) -> None:
    single_entry = _portable_workspace(tmp_path / "single-entry")
    split_entries = _portable_workspace(tmp_path / "split-entries")
    (single_entry / "raw" / "a").write_bytes(b"alpha\0file\0raw/b\0omega")
    (split_entries / "raw" / "a").write_bytes(b"alpha")
    (split_entries / "raw" / "b").write_bytes(b"omega")

    assert HARNESS.portable_tree_sha256(single_entry) != HARNESS.portable_tree_sha256(split_entries)


@pytest.mark.parametrize("name", ["bundlewalker.toml", "conventions.md"])
def test_portable_tree_digest_requires_regular_file_roots(tmp_path: Path, name: str) -> None:
    workspace = _portable_workspace(tmp_path / name)
    root = workspace / name
    root.unlink()
    root.mkdir()

    with pytest.raises(HARNESS.RehearsalFailure, match="regular file"):
        HARNESS.portable_tree_sha256(workspace)


@pytest.mark.parametrize("name", ["raw", "wiki"])
def test_portable_tree_digest_requires_directory_roots(tmp_path: Path, name: str) -> None:
    workspace = _portable_workspace(tmp_path / name)
    root = workspace / name
    if name == "wiki":
        (root / "index.md").unlink()
        (root / "topics").rmdir()
    root.rmdir()
    root.write_text("not a directory\n", encoding="utf-8")

    with pytest.raises(HARNESS.RehearsalFailure, match="directory"):
        HARNESS.portable_tree_sha256(workspace)


def test_portable_tree_digest_refuses_missing_roots_and_symlinks(tmp_path: Path) -> None:
    incomplete = tmp_path / "incomplete"
    incomplete.mkdir()
    with pytest.raises(HARNESS.RehearsalFailure, match="portable workspace surface"):
        HARNESS.portable_tree_sha256(incomplete)

    workspace = _portable_workspace(tmp_path / "linked")
    target = tmp_path / "outside.txt"
    target.write_text("outside", encoding="utf-8")
    (workspace / "raw" / "linked.txt").symlink_to(target)
    with pytest.raises(HARNESS.RehearsalFailure, match="symlink"):
        HARNESS.portable_tree_sha256(workspace)


def test_digest_parsing_and_independent_file_hashing(tmp_path: Path) -> None:
    archive = tmp_path / "workspace.zip"
    archive.write_bytes(b"archive")
    digest = HARNESS.file_sha256(archive)

    assert len(digest) == 64
    assert HARNESS.parse_reported_sha256(f"Backup: x\nSHA-256: {digest}\n") == digest
    with pytest.raises(HARNESS.RehearsalFailure, match="exactly one SHA-256"):
        HARNESS.parse_reported_sha256("no digest")
    with pytest.raises(HARNESS.RehearsalFailure, match="exactly one SHA-256"):
        HARNESS.parse_reported_sha256(f"SHA-256: {digest}\nSHA-256: {digest}\n")


def test_entrypoint_and_tool_contracts_are_exact(tmp_path: Path) -> None:
    environment = tmp_path / "venv"
    executable = environment / "bin" / "bundlewalker"
    executable.parent.mkdir(parents=True)
    executable.write_text("entrypoint", encoding="utf-8")

    assert HARNESS.require_environment_entrypoint(executable, environment) == executable.resolve()
    with pytest.raises(HARNESS.RehearsalFailure, match="isolated environment"):
        HARNESS.require_environment_entrypoint(Path(os.devnull), environment)
    expected = frozenset(TOOLS_OF_0_6_0)
    assert HARNESS.require_exact_tools(sorted(expected), expected) == sorted(expected)
    for wrong in (expected - {"ask"}, expected | {"surprise"}, [*sorted(expected), "ask"]):
        with pytest.raises(HARNESS.RehearsalFailure, match="MCP tool inventory"):
            HARNESS.require_exact_tools(list(wrong), expected)


def test_require_success_rejects_nonzero_exit_codes() -> None:
    HARNESS.require_success({"exit_code": 0}, category="archive")

    with pytest.raises(HARNESS.RehearsalFailure, match="command failed with exit 7"):
        HARNESS.require_success({"exit_code": 7}, category="archive")


def test_failed_phase_is_recorded_and_later_phases_are_skipped(tmp_path: Path) -> None:
    evidence = HARNESS.new_evidence("0.4.0rc2")

    def fail() -> dict[str, object]:
        raise HARNESS.RehearsalFailure("backup", "synthetic failure")

    with pytest.raises(HARNESS.RehearsalFailure, match="synthetic failure"):
        HARNESS.execute_phases(
            evidence,
            [("backup", fail), ("restore", lambda: {"unreachable": True})],
        )

    assert evidence["phases"] == [
        {
            "name": "backup",
            "status": "failed",
            "failure_category": "backup",
            "message": "synthetic failure",
        },
        {
            "name": "restore",
            "status": "skipped",
            "reason": "blocked by failed phase backup",
        },
    ]


def test_unexpected_phase_failure_is_safe_and_skips_later_phases() -> None:
    evidence = HARNESS.new_evidence("0.4.0rc2")

    def fail() -> dict[str, object]:
        raise RuntimeError("private exception detail")

    with pytest.raises(RuntimeError, match="private exception detail"):
        HARNESS.execute_phases(
            evidence,
            [("backup", fail), ("restore", lambda: {"unreachable": True})],
        )

    assert evidence["phases"] == [
        {
            "name": "backup",
            "status": "failed",
            "failure_category": "harness_internal",
            "message": "unexpected internal failure in phase backup (RuntimeError)",
        },
        {
            "name": "restore",
            "status": "skipped",
            "reason": "blocked by failed phase backup",
        },
    ]
    assert "private exception detail" not in json.dumps(evidence)


def test_harness_orchestration_passes_in_development_environment(
    tmp_path: Path, rehearse: Callable[..., tuple[int, dict[str, Any]]]
) -> None:
    exit_code, evidence = rehearse("--check-mcp-transition")
    assert evidence["mcp_handoff"] == {
        "request": "apply",
        "survived_restart": True,
        "owner_decision": "discard",
    }
    assert evidence["mcp_modes"] == json.loads(
        (Path(__file__).parent / "fixtures/m3/mcp-modes.json").read_text()
    )

    run_root = tmp_path / "run"
    evidence_dir = run_root / "evidence"
    assert exit_code == 0
    assert evidence["result"] == "passed"
    assert evidence["workspace"] == "initialized"
    assert [phase["status"] for phase in evidence["phases"]] == ["passed"] * 9
    assert set(evidence["mcp_tools"]) == HARNESS.expected_tools(REHEARSAL_VERSION)
    assert evidence["digests"]["original"] == evidence["digests"]["restored"]
    assert evidence["digests"]["original"] == evidence["digests"]["rollback"]
    raw_doctor_dirs = list(run_root.glob("raw-doctor-*"))
    assert len(raw_doctor_dirs) == 1
    raw_reports = list(raw_doctor_dirs[0].iterdir())
    assert {report.name for report in raw_reports} == {
        "original.json",
        "restored.json",
        "rollback.json",
    }
    assert all(report.is_file() for report in raw_reports)
    assert all(not report.is_relative_to(evidence_dir) for report in raw_reports)
    assert {path.name for path in evidence_dir.iterdir()} == {
        "evidence.json",
        "original-doctor.json",
        "restored-doctor.json",
        "rollback-doctor.json",
    }


@pytest.mark.parametrize("release", ["v1", "v2", "v3"])
def test_harness_rehearses_a_copy_of_a_historical_workspace(
    tmp_path: Path, rehearse: Callable[..., tuple[int, dict[str, Any]]], release: str
) -> None:
    fixtures = HistoricalFixtures(PROJECT_ROOT / "tests/fixtures/historical")
    source = fixtures.materialize(f"{release}-clean", tmp_path / release)
    before = HARNESS.portable_tree_sha256(source)

    exit_code, evidence = rehearse("--workspace", str(source))

    assert exit_code == 0
    assert evidence["workspace"] == "copied"
    assert [phase["status"] for phase in evidence["phases"]] == ["passed"] * 9
    assert set(evidence["digests"].values()) == {before}
    assert evidence["final_invariants"]["source_workspace_unchanged"] is True
    assert HARNESS.portable_tree_sha256(source) == before
    assert not (source / ".bundlewalker").exists()
    assert str(source) not in json.dumps(evidence)


@pytest.mark.parametrize("problem", ["missing", "symlink", "contains the run root"])
def test_harness_refuses_an_unsuitable_workspace(
    tmp_path: Path, rehearse: Callable[..., tuple[int, dict[str, Any]]], problem: str
) -> None:
    source = tmp_path / "source"
    if problem == "symlink":
        _portable_workspace(source)
        (source / "wiki/outside.md").symlink_to(SCRIPT)
    elif problem == "contains the run root":
        source = tmp_path
        for name in ("bundlewalker.toml", "conventions.md"):
            (source / name).write_text("", encoding="utf-8")
        for name in ("raw", "wiki"):
            (source / name).mkdir()

    exit_code, evidence = rehearse("--workspace", str(source))

    assert exit_code == 1
    assert evidence["result"] == "failed"
    assert not (tmp_path / "run/original").exists()
    assert str(source) not in evidence["message"]


def test_failed_command_is_retained_in_finalized_phase_evidence(
    rehearse: Callable[..., tuple[int, dict[str, Any]]],
) -> None:
    exit_code, evidence = rehearse(cli="ruff")

    assert exit_code == 1
    failed = evidence["phases"][1]
    assert failed["name"] == "initialize"
    assert failed["status"] == "failed"
    assert failed["commands"][0]["exit_code"] != 0
    assert [phase["status"] for phase in evidence["phases"][2:]] == ["skipped"] * 7


def test_existing_lifecycle_target_records_failure_and_skips_all_work(
    tmp_path: Path, rehearse: Callable[..., tuple[int, dict[str, Any]]]
) -> None:
    (tmp_path / "run/original").mkdir(parents=True)

    exit_code, evidence = rehearse()

    assert exit_code == 1
    assert evidence["phases"][0]["status"] == "failed"
    assert [phase["status"] for phase in evidence["phases"][1:]] == ["skipped"] * 8
