# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import version as distribution_version
from pathlib import Path, PurePosixPath
from typing import Any, cast

RELEASE_VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(rc[1-9][0-9]*)?")
SHA256_LINE = re.compile(r"^SHA-256: ([0-9a-f]{64})$", re.MULTILINE)
MAX_CAPTURE_CHARACTERS = 20_000
MAX_DOCTOR_REPORT_BYTES = 1024 * 1024
TRUNCATION_MARKER = "\n...[truncated by lifecycle rehearsal]"
PORTABLE_ENTRIES = ("bundlewalker.toml", "conventions.md", "raw", "wiki")
PORTABLE_FILE_ENTRIES = ("bundlewalker.toml", "conventions.md")
PORTABLE_DIRECTORY_ENTRIES = ("raw", "wiki")
TOOLS_OF_0_4_0 = frozenset(
    {
        "workspace_status",
        "search_concepts",
        "ask",
        "lint",
        "get_pending_review",
        "prepare_ingestion",
        "prepare_synthesis",
        "prepare_refresh",
        "apply_review",
        "discard_review",
    }
)
# The MCP tools of each release that changed them, oldest first. A release without a row of its
# own has the tools of the row before it. The first row is the oldest release that can be
# rehearsed.
TOOLS_SINCE = (
    ((0, 4, 0), TOOLS_OF_0_4_0),
    ((0, 6, 0), TOOLS_OF_0_4_0 | {"concept_evidence"}),
)
PHASE_NAMES = (
    "installed_identity",
    "initialize",
    "inspect_original",
    "backup",
    "restore",
    "upgrade_noop",
    "rollback",
    "mcp",
    "final_invariants",
)
STATUS_REQUIREMENTS = (
    "Workspace format: 1",
    "Compatibility: current",
    "Readable: yes",
    "Writable: yes",
    "Upgrade available: no",
)
LIFECYCLE_TARGET_NAMES = (
    "original",
    "restored",
    "rollback",
    "archives",
    "upgrade-backups",
)
MCP_PROBE = r"""
import asyncio
import json
import os
import sys

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def probe() -> None:
    parameters = StdioServerParameters(
        command=sys.argv[1],
        args=["--workspace", sys.argv[2]],
        env=os.environ.copy(),
        cwd=sys.argv[2],
    )
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.list_tools()
    print(json.dumps(sorted(tool.name for tool in result.tools)))


asyncio.run(probe())
"""

# Self-contained because the release workflow copies only this harness.
MCP_TRANSITION_PROBE = r"""
import asyncio
import json
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from bundlewalker.domain import Citation, CitedAnswer, OkfMetadata
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.transactions import get_pending_review
from bundlewalker.workflows.ask import AnsweredQuestion, prepare_synthesis
from bundlewalker.workspace import initialize_workspace


def stage(ws):
    now = datetime.now(UTC)
    (ws.wiki_dir / "topics" / "agents.md").write_text(
        render_document(
            OkfMetadata(type="Topic", title="Agents", description="Tool use.", timestamp=now),
            "# Agents\n\nAgents can use tools.\n",
        ),
        encoding="utf-8",
    )
    regenerate_indexes(ws.wiki_dir)
    prepare_synthesis(
        ws,
        AnsweredQuestion(
            answer=CitedAnswer(
                title="Agent tools",
                body="# Answer\n\nAgents can use tools [1].\n",
                citations=[Citation(number=1, concept_id="topics/agents")],
            ),
            read_ids=frozenset({"topics/agents"}),
        ),
        occurred_at=now,
    )
    pending = get_pending_review(ws)
    if pending is None:
        raise ValueError("missing synthetic review")
    return pending


async def check_handoff(ws, params, pending):
    # Start a new stdio process before the independent owner decision.
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        result = await session.call_tool("get_pending_review", {})
        review = result.structuredContent["review"]
        if review["review_id"] != pending.review_id or review["diff"] != pending.diff:
            raise ValueError("handoff lost or changed across restart")

    def owner(*args):
        return subprocess.run(
            [sys.argv[2], "review", *args], cwd=ws.root, check=True,
            capture_output=True, text=True, timeout=30,
        ).stdout

    shown = owner("show")
    if pending.review_id not in shown or pending.diff not in shown:
        raise ValueError("owner did not see the complete review")
    owner("discard", pending.review_id)
    if get_pending_review(ws) is not None:
        raise ValueError("owner decision did not resolve review")
    return {"request": "apply", "survived_restart": True, "owner_decision": "discard"}


async def probe(root):
    ws = initialize_workspace(root / "roles")
    pending = stage(ws)
    modes = {}
    reader = {"search_concepts", "read_concept", "concept_evidence"}
    prepare = {
        "search_concepts", "concept_evidence", "lint", "ask",
        "prepare_synthesis", "prepare_refresh",
    }
    full = prepare | {"workspace_status", "get_pending_review", "request_review_decision"}
    for mode, expected in [
        ("read-only", reader), ("trusted", reader), ("prepare", prepare),
        ("full-access", full), ("restricted", reader),
    ]:
        role = mode
        if mode == "restricted":
            ws = initialize_workspace(root / "restricted")
            with (ws.root / "bundlewalker.toml").open("a") as out:
                out.write("\n[agent_policy]\n")
            pending = stage(ws)
            role = "full-access"
        args = ["--workspace", str(ws.root), "--" + role]
        if role in {"prepare", "full-access"}:
            args.extend(["--allow-model", "test:offline"])
        params = StdioServerParameters(command=sys.argv[1], args=args, env={}, cwd=ws.root)
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            names = sorted(t.name for t in tools)
            if names != sorted(expected) or any(t.annotations.destructiveHint for t in tools):
                raise ValueError("unexpected transition surface")
            identity = {"review_id": pending.review_id}
            for name in ("apply_review", "discard_review"):
                if not (await session.call_tool(name, identity)).isError:
                    raise ValueError("unexpected decision permission")
            if not (await session.call_tool("ask", {"question": "Offline probe"})).isError:
                raise ValueError("unexpected configured model permission")
            request = {**identity, "action": "apply"}
            result = await session.call_tool("request_review_decision", request)
            if mode == "full-access":
                expected_result = {**request, "status": "pending", "owner_required": True}
                if result.isError or result.structuredContent != expected_result:
                    raise ValueError("owner handoff failed")
            elif not result.isError:
                raise ValueError("unexpected handoff permission")
            modes[mode] = names
        current = get_pending_review(ws)
        if current is None or current.review_id != pending.review_id:
            raise ValueError("agent changed pending state")
        if mode == "full-access":
            handoff = await check_handoff(ws, params, pending)
    return {"modes": modes, "handoff": handoff}


with tempfile.TemporaryDirectory() as folder:
    print(json.dumps(asyncio.run(probe(Path(folder)))))
"""


@dataclass(frozen=True)
class RehearsalConfig:
    version: str
    run_root: Path
    evidence_dir: Path
    bundlewalker: Path
    bundlewalker_mcp: Path
    workspace: Path | None = None
    check_mcp_transition: bool = False


class RehearsalFailure(RuntimeError):
    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.message = message


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def portable_tree_sha256(workspace: Path) -> str:
    digest = hashlib.sha256()

    def update_field(value: bytes) -> None:
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)

    for name in PORTABLE_ENTRIES:
        path = workspace / name
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            raise RehearsalFailure(
                "workspace_identity", "portable workspace surface is incomplete"
            ) from None
        if stat.S_ISLNK(mode):
            raise RehearsalFailure(
                "workspace_identity", f"portable surface contains symlink: {name}"
            )
        if name in PORTABLE_FILE_ENTRIES and not stat.S_ISREG(mode):
            raise RehearsalFailure(
                "workspace_identity", f"portable root must be a regular file: {name}"
            )
        if name in PORTABLE_DIRECTORY_ENTRIES and not stat.S_ISDIR(mode):
            raise RehearsalFailure(
                "workspace_identity", f"portable root must be a directory: {name}"
            )
    paths = [workspace / name for name in PORTABLE_ENTRIES]
    paths.extend(
        child for name in PORTABLE_DIRECTORY_ENTRIES for child in (workspace / name).rglob("*")
    )
    for path in sorted(paths, key=lambda item: item.relative_to(workspace).as_posix()):
        relative = PurePosixPath(path.relative_to(workspace).as_posix()).as_posix()
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            raise RehearsalFailure(
                "workspace_identity", f"portable surface contains symlink: {relative}"
            )
        if stat.S_ISDIR(mode):
            kind = b"directory"
            content = b""
        elif stat.S_ISREG(mode):
            kind = b"file"
            content = path.read_bytes()
        else:
            raise RehearsalFailure("workspace_identity", f"unsupported portable entry: {relative}")
        update_field(kind)
        update_field(relative.encode("utf-8"))
        update_field(content)
    return digest.hexdigest()


def parse_reported_sha256(output: str) -> str:
    matches = SHA256_LINE.findall(output)
    if len(matches) != 1:
        raise RehearsalFailure("archive_identity", "command must report exactly one SHA-256")
    return matches[0]


def require_success(result: Mapping[str, object], *, category: str) -> None:
    if result["exit_code"] != 0:
        raise RehearsalFailure(category, f"command failed with exit {result['exit_code']}")


def require_environment_entrypoint(path: Path, environment_root: Path) -> Path:
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(environment_root.resolve(strict=True)):
        raise RehearsalFailure("installed_identity", "entrypoint is outside isolated environment")
    return resolved


def require_exact_tools(actual: Sequence[str], expected: frozenset[str]) -> list[str]:
    normalized = sorted(actual)
    if normalized != sorted(expected):
        raise RehearsalFailure(
            "mcp", "installed MCP tool inventory does not match the contract of this version"
        )
    return normalized


def _release_of(version: str) -> tuple[int, int, int]:
    """Return the release that a version is, or is a candidate for."""
    match = RELEASE_VERSION.fullmatch(version)
    if match is None:
        raise ValueError("version must be an exact release or release candidate")
    return int(match[1]), int(match[2]), int(match[3])


def validate_release_version(value: str) -> str:
    first = TOOLS_SINCE[0][0]
    if _release_of(value) < first:
        raise ValueError(
            "version must be a release or release candidate from "
            f"{'.'.join(str(part) for part in first)} on"
        )
    return value


def expected_tools(version: str) -> frozenset[str]:
    release = _release_of(version)
    return next(tools for since, tools in reversed(TOOLS_SINCE) if since <= release)


def sanitize_value(value: object, run_root: Path) -> object:
    root = os.fspath(run_root.resolve())
    if isinstance(value, str):
        return value.replace(root, "$RUN_ROOT")
    if isinstance(value, Mapping):
        mapping = cast(Mapping[object, object], value)
        return {str(key): sanitize_value(item, run_root) for key, item in mapping.items()}
    if isinstance(value, (list, tuple)):
        items = cast(list[object] | tuple[object, ...], value)
        return [sanitize_value(item, run_root) for item in items]
    return value


def bounded_text(value: str, run_root: Path) -> str:
    safe = str(sanitize_value(value, run_root))
    if len(safe) <= MAX_CAPTURE_CHARACTERS:
        return safe
    return safe[:MAX_CAPTURE_CHARACTERS] + TRUNCATION_MARKER


def _timeout_text(value: object) -> str:
    return value if type(value) is str else ""


def run_command(
    argv: Sequence[str],
    *,
    cwd: Path,
    run_root: Path,
    timeout: float = 60.0,
) -> dict[str, object]:
    started = time.monotonic()
    try:
        completed = subprocess.run(
            list(argv),
            cwd=cwd,
            env=os.environ.copy(),
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        exit_code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
    except subprocess.TimeoutExpired as exc:
        exit_code = -1
        stdout = _timeout_text(cast(object, exc.stdout))
        stderr = _timeout_text(cast(object, exc.stderr))
        stderr += f"\ncommand exceeded {timeout:g} seconds"
    return {
        "argv": sanitize_value(list(argv), run_root),
        "cwd": sanitize_value(os.fspath(cwd.resolve()), run_root),
        "exit_code": exit_code,
        "stdout": bounded_text(stdout, run_root),
        "stderr": bounded_text(stderr, run_root),
        "elapsed_seconds": round(time.monotonic() - started, 6),
    }


def write_evidence(path: Path, evidence: Mapping[str, object], run_root: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    payload: Any = sanitize_value(dict(evidence), run_root)
    temporary.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def new_evidence(version: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "result": "running",
        "failure_category": None,
        "requested_version": version,
        "started_at": datetime.now(UTC).isoformat(),
        "phases": [],
    }


def _safe_label(value: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9_.-]", "?", value)[:100]
    return normalized or "unknown"


def _describe_failure(phase: str, exc: Exception) -> tuple[str, str]:
    if isinstance(exc, RehearsalFailure):
        return exc.category, exc.message
    return "harness_internal", (
        "unexpected internal failure in phase "
        f"{_safe_label(phase)} ({_safe_label(type(exc).__name__)})"
    )


def execute_phases(
    evidence: dict[str, object],
    phases: Sequence[tuple[str, Callable[[], dict[str, object]]]],
) -> None:
    recorded = cast(list[dict[str, object]], evidence["phases"])
    for index, (name, phase) in enumerate(phases):
        record: dict[str, object] = {"name": name, "status": "running"}
        recorded.append(record)
        try:
            details = phase()
        except Exception as exc:
            category, message = _describe_failure(name, exc)
            commands = record.get("commands")
            record.clear()
            record.update(
                {
                    "name": name,
                    "status": "failed",
                    "failure_category": category,
                    "message": message,
                }
            )
            if commands is not None:
                record["commands"] = commands
            recorded.extend(
                {
                    "name": later_name,
                    "status": "skipped",
                    "reason": f"blocked by failed phase {name}",
                }
                for later_name, _ in phases[index + 1 :]
            )
            raise
        record.update({"status": "passed", **details})


def _normalized_config(config: RehearsalConfig) -> RehearsalConfig:
    try:
        version = validate_release_version(config.version)
    except ValueError as exc:
        raise RehearsalFailure("configuration", str(exc)) from None
    run_root = config.run_root.resolve()
    evidence_dir = config.evidence_dir.resolve()
    if evidence_dir == run_root or not evidence_dir.is_relative_to(run_root):
        raise RehearsalFailure("configuration", "evidence directory must be inside the run root")
    return RehearsalConfig(
        version=version,
        run_root=run_root,
        evidence_dir=evidence_dir,
        bundlewalker=config.bundlewalker,
        bundlewalker_mcp=config.bundlewalker_mcp,
        workspace=config.workspace.resolve() if config.workspace is not None else None,
        check_mcp_transition=config.check_mcp_transition,
    )


def _copy_workspace(source: Path, target: Path, *, run_root: Path) -> str:
    """Copy a workspace to rehearse with, and return the portable identity of both."""
    if run_root.is_relative_to(source):
        raise RehearsalFailure("initialize", "run root must not be inside the workspace")
    identity = portable_tree_sha256(source)
    shutil.copytree(source, target, symlinks=True)
    if portable_tree_sha256(target) != identity:
        raise RehearsalFailure("workspace_identity", "copied workspace does not match its source")
    return identity


def _prepare_run_root(config: RehearsalConfig) -> None:
    try:
        config.run_root.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise RehearsalFailure("configuration", "run root could not be created") from None


def _require_new_lifecycle_targets(config: RehearsalConfig) -> None:
    collisions = [
        name
        for name in LIFECYCLE_TARGET_NAMES
        if (config.run_root / name).exists() or (config.run_root / name).is_symlink()
    ]
    if collisions:
        raise RehearsalFailure(
            "configuration", "run root contains a harness-owned lifecycle target"
        )


def _record_command(
    evidence: dict[str, object],
    argv: Sequence[str],
    *,
    cwd: Path,
    run_root: Path,
    timeout: float = 60.0,
) -> dict[str, object]:
    result = run_command(
        argv,
        cwd=cwd,
        run_root=run_root,
        timeout=timeout,
    )
    phases = cast(list[dict[str, object]], evidence["phases"])
    current = phases[-1]
    commands = cast(list[dict[str, object]], current.setdefault("commands", []))
    commands.append(result)
    return result


def _stdout(result: Mapping[str, object], *, category: str) -> str:
    stdout = result["stdout"]
    if not isinstance(stdout, str):
        raise RehearsalFailure(category, "command stdout was not text")
    return stdout


def _require_status(result: Mapping[str, object], *, category: str) -> None:
    require_success(result, category=category)
    output = _stdout(result, category=category)
    if any(requirement not in output for requirement in STATUS_REQUIREMENTS):
        raise RehearsalFailure(
            category, "workspace status does not satisfy current-format contract"
        )


def _has_files(directory: Path) -> bool:
    return any(path.is_file() for path in directory.rglob("*"))


def _load_raw_doctor_report(
    raw_report: Path,
    *,
    run_root: Path,
    category: str,
) -> object:
    directory_descriptor: int | None = None
    try:
        root = run_root.resolve(strict=True)
        parent = raw_report.parent.resolve(strict=True)
        if not parent.is_relative_to(root):
            raise RehearsalFailure(
                category, "doctor report must be a regular file inside the run root"
            )
        directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        directory_flags |= getattr(os, "O_NOFOLLOW", 0)
        directory_descriptor = os.open(parent, directory_flags)
        report_name = raw_report.name
        report_stat = os.stat(
            report_name,
            dir_fd=directory_descriptor,
            follow_symlinks=False,
        )
        if not stat.S_ISREG(report_stat.st_mode):
            raise RehearsalFailure(
                category, "doctor report must be a regular file inside the run root"
            )
        no_follow = getattr(os, "O_NOFOLLOW", 0)
        if no_follow == 0:
            raise RehearsalFailure(category, "doctor report no-follow reads are unavailable")
        report_descriptor = os.open(
            report_name,
            os.O_RDONLY | no_follow,
            dir_fd=directory_descriptor,
        )
        with os.fdopen(report_descriptor, "rb") as stream:
            opened_stat = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(opened_stat.st_mode)
                or opened_stat.st_dev != report_stat.st_dev
                or opened_stat.st_ino != report_stat.st_ino
            ):
                raise RehearsalFailure(category, "doctor report changed before it could be read")
            if opened_stat.st_size > MAX_DOCTOR_REPORT_BYTES:
                raise RehearsalFailure(category, "raw doctor report exceeds the one-megabyte limit")
            raw_bytes = stream.read(MAX_DOCTOR_REPORT_BYTES + 1)
            if len(raw_bytes) > MAX_DOCTOR_REPORT_BYTES:
                raise RehearsalFailure(category, "raw doctor report exceeds the one-megabyte limit")
            payload: object = json.loads(raw_bytes.decode("utf-8"))
            try:
                current_stat = os.stat(
                    report_name,
                    dir_fd=directory_descriptor,
                    follow_symlinks=False,
                )
            except OSError:
                raise RehearsalFailure(
                    category, "doctor report changed after it was read"
                ) from None
            if (
                not stat.S_ISREG(current_stat.st_mode)
                or current_stat.st_dev != opened_stat.st_dev
                or current_stat.st_ino != opened_stat.st_ino
            ):
                raise RehearsalFailure(category, "doctor report changed after it was read")
            return payload
    except RehearsalFailure:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise RehearsalFailure(category, "doctor report could not be preserved") from None
    finally:
        if directory_descriptor is not None:
            os.close(directory_descriptor)


def _preserve_doctor_report(
    raw_report: Path,
    evidence_report: Path,
    *,
    run_root: Path,
    category: str,
) -> None:
    payload = _load_raw_doctor_report(
        raw_report,
        run_root=run_root,
        category=category,
    )
    if not isinstance(payload, Mapping):
        raise RehearsalFailure(category, "doctor report must contain a JSON object")
    sanitized = sanitize_value(cast(Mapping[object, object], payload), run_root)
    serialized = json.dumps(sanitized, indent=2, sort_keys=True) + "\n"
    if len(serialized.encode("utf-8")) > MAX_DOCTOR_REPORT_BYTES:
        raise RehearsalFailure(category, "sanitized doctor report exceeds the one-megabyte limit")
    write_evidence(
        evidence_report,
        cast(Mapping[str, object], sanitized),
        run_root,
    )


def _execute_rehearsal(  # noqa: C901 - a nested function for each phase, one after the other
    config: RehearsalConfig,
    evidence: dict[str, object],
) -> None:
    _prepare_run_root(config)
    original = config.run_root / "original"
    restored = config.run_root / "restored"
    rollback = config.run_root / "rollback"
    archives = config.run_root / "archives"
    archive = archives / "original.zip"
    upgrade_backups = config.run_root / "upgrade-backups"
    doctor_reports = {
        "original": config.evidence_dir / "original-doctor.json",
        "restored": config.evidence_dir / "restored-doctor.json",
        "rollback": config.evidence_dir / "rollback-doctor.json",
    }
    digests: dict[str, str] = {}
    archive_identity: dict[str, object] = {}
    entrypoints: dict[str, Path] = {}
    source_identity: dict[str, str] = {}

    with tempfile.TemporaryDirectory(
        prefix="raw-doctor-",
        dir=config.run_root,
        delete=False,
    ) as temporary:
        raw_doctor = Path(temporary)

        def installed_identity() -> dict[str, object]:
            _require_new_lifecycle_targets(config)
            installed_version = distribution_version("bundlewalker")
            if installed_version != config.version:
                raise RehearsalFailure(
                    "installed_identity",
                    "installed distribution version does not match requested version",
                )
            environment_root = Path(sys.prefix)
            bundlewalker = require_environment_entrypoint(config.bundlewalker, environment_root)
            bundlewalker_mcp = require_environment_entrypoint(
                config.bundlewalker_mcp, environment_root
            )
            entrypoints["bundlewalker"] = bundlewalker
            entrypoints["bundlewalker_mcp"] = bundlewalker_mcp
            metadata: dict[str, object] = {
                "python_version": platform.python_version(),
                "operating_system": platform.system(),
                "architecture": platform.machine(),
                "python_executable": sys.executable,
                "environment_root": os.fspath(environment_root.resolve()),
                "bundlewalker": os.fspath(bundlewalker),
                "bundlewalker_mcp": os.fspath(bundlewalker_mcp),
            }
            evidence["installed_version"] = installed_version
            evidence["environment"] = metadata
            return {
                "requested_version": config.version,
                "installed_version": installed_version,
                "environment": metadata,
            }

        def initialize() -> dict[str, object]:
            if config.workspace is not None:
                evidence["workspace"] = "copied"
                source_identity["sha256"] = _copy_workspace(
                    config.workspace, original, run_root=config.run_root
                )
                return {"portable_sha256": source_identity["sha256"]}
            evidence["workspace"] = "initialized"
            command = _record_command(
                evidence,
                [os.fspath(entrypoints["bundlewalker"]), "init", os.fspath(original)],
                cwd=config.run_root,
                run_root=config.run_root,
            )
            require_success(command, category="initialize")
            return {"commands": [command]}

        def inspect_original() -> dict[str, object]:
            status_command = _record_command(
                evidence,
                [
                    os.fspath(entrypoints["bundlewalker"]),
                    "workspace",
                    "status",
                    os.fspath(original),
                ],
                cwd=config.run_root,
                run_root=config.run_root,
            )
            _require_status(status_command, category="inspect_original")
            raw_report = raw_doctor / "original.json"
            doctor_command = _record_command(
                evidence,
                [
                    os.fspath(entrypoints["bundlewalker"]),
                    "doctor",
                    os.fspath(original),
                    "--report",
                    os.fspath(raw_report),
                ],
                cwd=config.run_root,
                run_root=config.run_root,
            )
            require_success(doctor_command, category="inspect_original")
            _preserve_doctor_report(
                raw_report,
                doctor_reports["original"],
                run_root=config.run_root,
                category="inspect_original",
            )
            digests["original"] = portable_tree_sha256(original)
            evidence["digests"] = digests
            return {
                "commands": [status_command, doctor_command],
                "portable_sha256": digests["original"],
                "doctor_report": os.fspath(doctor_reports["original"]),
            }

        def backup() -> dict[str, object]:
            archives.mkdir()
            command = _record_command(
                evidence,
                [
                    os.fspath(entrypoints["bundlewalker"]),
                    "workspace",
                    "backup",
                    os.fspath(archive),
                    "--workspace",
                    os.fspath(original),
                ],
                cwd=config.run_root,
                run_root=config.run_root,
            )
            require_success(command, category="backup")
            reported_digest = parse_reported_sha256(_stdout(command, category="backup"))
            actual_digest = file_sha256(archive)
            if reported_digest != actual_digest:
                raise RehearsalFailure(
                    "archive_identity", "backup archive digest does not match command output"
                )
            archive_identity["sha256"] = actual_digest
            archive_identity["bytes"] = archive.stat().st_size
            evidence["archive_sha256"] = actual_digest
            evidence["archive_bytes"] = archive_identity["bytes"]
            return {
                "commands": [command],
                "archive_sha256": actual_digest,
                "archive_bytes": archive_identity["bytes"],
            }

        def restore_and_check(target: Path, *, name: str, category: str) -> dict[str, object]:
            """Restore the archive to a new place and compare it with the original."""
            restore_command = _record_command(
                evidence,
                [
                    os.fspath(entrypoints["bundlewalker"]),
                    "workspace",
                    "restore",
                    os.fspath(archive),
                    os.fspath(target),
                ],
                cwd=config.run_root,
                run_root=config.run_root,
            )
            require_success(restore_command, category=category)
            if (
                parse_reported_sha256(_stdout(restore_command, category=category))
                != archive_identity["sha256"]
            ):
                raise RehearsalFailure(
                    "archive_identity", f"{category} archive digest does not match backup"
                )
            digests[name] = portable_tree_sha256(target)
            if digests[name] != digests["original"]:
                raise RehearsalFailure(
                    "workspace_identity", f"{name} portable identity does not match original"
                )
            status_command = _record_command(
                evidence,
                [
                    os.fspath(entrypoints["bundlewalker"]),
                    "workspace",
                    "status",
                    os.fspath(target),
                ],
                cwd=config.run_root,
                run_root=config.run_root,
            )
            _require_status(status_command, category=category)
            lint_command = _record_command(
                evidence,
                [os.fspath(entrypoints["bundlewalker"]), "lint"],
                cwd=target,
                run_root=config.run_root,
            )
            require_success(lint_command, category=category)
            raw_report = raw_doctor / f"{name}.json"
            doctor_command = _record_command(
                evidence,
                [
                    os.fspath(entrypoints["bundlewalker"]),
                    "doctor",
                    os.fspath(target),
                    "--report",
                    os.fspath(raw_report),
                ],
                cwd=config.run_root,
                run_root=config.run_root,
            )
            require_success(doctor_command, category=category)
            _preserve_doctor_report(
                raw_report,
                doctor_reports[name],
                run_root=config.run_root,
                category=category,
            )
            return {
                "commands": [
                    restore_command,
                    status_command,
                    lint_command,
                    doctor_command,
                ],
                "portable_sha256": digests[name],
                "doctor_report": os.fspath(doctor_reports[name]),
            }

        def restore() -> dict[str, object]:
            return restore_and_check(restored, name="restored", category="restore")

        def upgrade_noop() -> dict[str, object]:
            upgrade_backups.mkdir()
            before = portable_tree_sha256(original)
            command = _record_command(
                evidence,
                [
                    os.fspath(entrypoints["bundlewalker"]),
                    "workspace",
                    "upgrade",
                    os.fspath(original),
                    "--backup-dir",
                    os.fspath(upgrade_backups),
                ],
                cwd=config.run_root,
                run_root=config.run_root,
            )
            require_success(command, category="upgrade_noop")
            if _stdout(command, category="upgrade_noop") != (
                "Workspace format 1 is already current.\n"
            ):
                raise RehearsalFailure(
                    "upgrade_noop", "current-format upgrade output did not match contract"
                )
            if _has_files(upgrade_backups):
                raise RehearsalFailure(
                    "upgrade_noop", "current-format upgrade created a backup file"
                )
            after = portable_tree_sha256(original)
            if after != before:
                raise RehearsalFailure(
                    "workspace_identity", "current-format upgrade changed portable identity"
                )
            return {
                "commands": [command],
                "portable_identity_unchanged": True,
                "upgrade_backup_files_absent": True,
            }

        def rollback_phase() -> dict[str, object]:
            return restore_and_check(rollback, name="rollback", category="rollback")

        def mcp() -> dict[str, object]:
            command = _record_command(
                evidence,
                [
                    sys.executable,
                    "-c",
                    MCP_PROBE,
                    os.fspath(entrypoints["bundlewalker_mcp"]),
                    os.fspath(rollback),
                ],
                cwd=rollback,
                run_root=config.run_root,
                timeout=30.0,
            )
            require_success(command, category="mcp")
            try:
                tools: object = json.loads(_stdout(command, category="mcp"))
            except json.JSONDecodeError:
                raise RehearsalFailure("mcp", "MCP probe did not return valid JSON") from None
            if not isinstance(tools, list):
                raise RehearsalFailure("mcp", "MCP probe did not return a list of tool names")
            tool_values = cast(list[object], tools)
            if not all(type(tool) is str for tool in tool_values):
                raise RehearsalFailure("mcp", "MCP probe did not return a list of tool names")
            exact_tools = require_exact_tools(
                cast(list[str], tool_values), expected_tools(config.version)
            )
            evidence["mcp_tools"] = exact_tools
            commands = [command]
            if config.check_mcp_transition:
                matrix = _record_command(
                    evidence,
                    [
                        sys.executable,
                        "-c",
                        MCP_TRANSITION_PROBE,
                        os.fspath(entrypoints["bundlewalker_mcp"]),
                        os.fspath(entrypoints["bundlewalker"]),
                    ],
                    cwd=rollback,
                    run_root=config.run_root,
                    timeout=180.0,
                )
                require_success(matrix, category="mcp")
                report = json.loads(_stdout(matrix, category="mcp"))
                evidence["mcp_modes"] = report["modes"]
                evidence["mcp_handoff"] = report["handoff"]
                commands.append(matrix)
            return {"commands": commands, "tools": exact_tools}

        def final_invariants() -> dict[str, object]:
            final_digests = {
                "original": portable_tree_sha256(original),
                "restored": portable_tree_sha256(restored),
                "rollback": portable_tree_sha256(rollback),
            }
            invariants = {
                "portable_identities_equal": len(set(final_digests.values())) == 1,
                "archive_digest_unchanged": file_sha256(archive) == archive_identity["sha256"],
                "archive_bytes_unchanged": archive.stat().st_size == archive_identity["bytes"],
                "upgrade_backup_files_absent": not _has_files(upgrade_backups),
                "doctor_reports_present": all(
                    report.is_file() for report in doctor_reports.values()
                ),
                "mcp_tools_exact": evidence.get("mcp_tools")
                == sorted(expected_tools(config.version)),
                "lifecycle_targets_within_run_root": all(
                    target.resolve().is_relative_to(config.run_root)
                    for target in (
                        original,
                        restored,
                        rollback,
                        archives,
                        upgrade_backups,
                        *doctor_reports.values(),
                    )
                ),
            }
            if config.workspace is not None:
                invariants["source_workspace_unchanged"] = (
                    portable_tree_sha256(config.workspace) == source_identity["sha256"]
                )
            if not all(invariants.values()):
                raise RehearsalFailure(
                    "final_invariants", "one or more final lifecycle invariants failed"
                )
            digests.update(final_digests)
            evidence["digests"] = digests
            evidence["final_invariants"] = invariants
            return {"invariants": invariants}

        phases = [
            ("installed_identity", installed_identity),
            ("initialize", initialize),
            ("inspect_original", inspect_original),
            ("backup", backup),
            ("restore", restore),
            ("upgrade_noop", upgrade_noop),
            ("rollback", rollback_phase),
            ("mcp", mcp),
            ("final_invariants", final_invariants),
        ]
        if tuple(name for name, _ in phases) != PHASE_NAMES:
            raise RehearsalFailure(
                "harness_internal", "lifecycle phase order does not match schema"
            )
        execute_phases(evidence, phases)


def run_rehearsal(config: RehearsalConfig) -> dict[str, object]:
    normalized = _normalized_config(config)
    evidence = new_evidence(normalized.version)
    _execute_rehearsal(normalized, evidence)
    evidence["result"] = "passed"
    evidence["completed_at"] = datetime.now(UTC).isoformat()
    return evidence


def _parse_config(argv: Sequence[str] | None) -> RehearsalConfig:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True, type=validate_release_version)
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--evidence-dir", required=True, type=Path)
    parser.add_argument("--bundlewalker", required=True, type=Path)
    parser.add_argument("--bundlewalker-mcp", required=True, type=Path)
    parser.add_argument(
        "--workspace",
        type=Path,
        help="rehearse with a copy of this workspace instead of a newly initialized one",
    )
    parser.add_argument(
        "--check-mcp-transition",
        action="store_true",
        help="Exercise Release A roles against an installed package in a synthetic workspace.",
    )
    arguments = parser.parse_args(argv)
    return RehearsalConfig(
        version=cast(str, arguments.version),
        run_root=cast(Path, arguments.run_root),
        evidence_dir=cast(Path, arguments.evidence_dir),
        bundlewalker=cast(Path, arguments.bundlewalker),
        bundlewalker_mcp=cast(Path, arguments.bundlewalker_mcp),
        workspace=cast(Path | None, arguments.workspace),
        check_mcp_transition=arguments.check_mcp_transition,
    )


def _internal_failure_message(exc: Exception) -> str:
    return f"unexpected harness failure ({_safe_label(type(exc).__name__)})"


def main(argv: Sequence[str] | None = None) -> int:
    config = _parse_config(argv)
    evidence = new_evidence(config.version)
    exit_code = 1
    run_root = config.run_root
    evidence_path = run_root / "evidence" / "evidence.json"
    try:
        normalized = _normalized_config(config)
        run_root = normalized.run_root
        evidence_path = normalized.evidence_dir / "evidence.json"
        _execute_rehearsal(normalized, evidence)
        evidence["result"] = "passed"
        exit_code = 0
    except RehearsalFailure as exc:
        evidence["result"] = "failed"
        evidence["failure_category"] = exc.category
        evidence["message"] = exc.message
        print(exc.message, file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - any failure belongs in the evidence
        message = _internal_failure_message(exc)
        evidence["result"] = "failed"
        evidence["failure_category"] = "harness_internal"
        evidence["message"] = message
        print(message, file=sys.stderr)
    finally:
        evidence["completed_at"] = datetime.now(UTC).isoformat()
        try:
            write_evidence(evidence_path, evidence, run_root)
        except Exception as exc:  # noqa: BLE001 - reported like any other failure
            print(_internal_failure_message(exc), file=sys.stderr)
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
