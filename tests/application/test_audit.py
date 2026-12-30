# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bundlewalker.application import WorkspaceApplication, audit
from bundlewalker.interfaces.cli import app
from bundlewalker.workspace import initialize_workspace


@pytest.fixture
def local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.delenv("BUNDLEWALKER_AUDIT", raising=False)
    return state


async def test_off_by_default_then_owner_can_inspect_and_delete(
    local: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = WorkspaceApplication(initialize_workspace(tmp_path / "knowledge"))
    await service.lint(semantic=False, explicit_model=None)
    assert not local.exists()
    monkeypatch.setenv("BUNDLEWALKER_AUDIT", "1")
    await service.lint(semantic=False, explicit_model=None)
    runner = CliRunner()
    shown = runner.invoke(app, ["audit", "show"])
    assert shown.exit_code == 0 and '"operation":"lint"' in shown.output
    assert "knowledge" not in shown.output and str(tmp_path) not in shown.output
    assert not list(service.workspace.root.rglob("*audit*"))
    log = next(local.rglob("*.jsonl"))
    assert log.stat().st_mode & 0o777 == 0o600
    assert log.parent.stat().st_mode & 0o777 == 0o700
    assert runner.invoke(app, ["audit", "clear"]).exit_code == 0
    assert not log.exists()
    assert audit.history() == []


def test_concurrent_writers_expiry_and_byte_rotation(
    local: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def write(i: int) -> None:
        audit.append(
            audit.Event(at=100 + i, operation="ask", interface="cli", outcome="ok"), now=200
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(write, range(40)))
    assert {e.at for e in audit.history(now=200)} == set(range(100, 140))
    assert len(audit.history(now=100 + 30 * 86400)) == 39
    monkeypatch.setattr(audit, "MAX_BYTES", 550)
    write(90)
    recent = audit.history(now=200)
    assert len(recent) < 39 and recent[-1].at == 190
    assert next(local.rglob("*.jsonl")).stat().st_size <= 550
    assert audit.history(now=200 + 30 * 86400) == []


async def test_unsafe_destination_warns_but_owner_action_completes(
    local: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = initialize_workspace(tmp_path / "knowledge")
    monkeypatch.setenv("BUNDLEWALKER_AUDIT", "1")
    monkeypatch.setenv("XDG_STATE_HOME", str(ws.root / "private"))
    service = WorkspaceApplication(ws)
    await service.lint(semantic=False, explicit_model=None)
    assert not (ws.root / "private").exists()
    warning = capsys.readouterr().err
    assert "audit" in warning and str(tmp_path) not in warning


def test_private_storage_rejects_replaced_log(local: Path, tmp_path: Path) -> None:
    event = audit.Event(at=100, operation="ask", interface="cli", outcome="ok")
    audit.append(event, now=100)
    log = next(local.rglob("*.jsonl"))
    original = tmp_path / "other"
    log.rename(original)
    log.symlink_to(original)
    with pytest.raises((ValueError, OSError)):
        audit.append(event, now=100)
    assert len(original.read_text().splitlines()) == 1


def test_private_events_stay_out_of_portable_artifacts_and_support(
    tmp_path: Path, local: Path
) -> None:
    from base64 import b64decode
    from io import BytesIO
    from zipfile import ZipFile

    from bundlewalker.application import DiagnosticsApplication, LifecycleApplication, exchange

    ws = initialize_workspace(tmp_path / "knowledge")
    marker = "9c" * 32
    audit.append(
        audit.Event(at=100, operation="ask", interface="mcp", outcome="ok", model_id=marker),
        now=100,
    )
    assert marker in next(local.rglob("*.jsonl")).read_text()
    backup = tmp_path / "archive.zip"
    LifecycleApplication().backup(backup, ws.root)
    for source in (backup, BytesIO(b64decode(exchange.export(ws.wiki_dir)))):
        with ZipFile(source) as archive:
            for name in archive.namelist():
                assert "operations.jsonl" not in name
                assert marker.encode() not in archive.read(name)
    diagnostics = DiagnosticsApplication()
    report = diagnostics.support_report(diagnostics.run(ws.root)).model_dump_json()
    assert marker not in report and "operations.jsonl" not in report
