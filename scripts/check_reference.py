# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Generate and check the unreleased interface reference against offline, installed commands."""

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import BaseModel
from starlette.responses import Response
from typer.main import get_command

from bundlewalker.application import WorkspaceApplication, about
from bundlewalker.application.access import ProviderGrants
from bundlewalker.application.bookmarks import WorkspaceManager
from bundlewalker.evidence import EvidenceView
from bundlewalker.interfaces.cli import app
from bundlewalker.interfaces.mcp import create_mcp_server
from bundlewalker.interfaces.web import api, contracts
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.okf.revision import Revision, revise
from bundlewalker.workspace import AgentPolicy, Workspace, initialize_workspace

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs/user-guide.md"
REFERENCE = ROOT / "docs/interface-reference.md"
NOW = datetime(2026, 1, 1, tzinfo=UTC)
FENCE = chr(96) * 3
EXAMPLE = (
    "bundlewalker init example",
    "cd example",
    "bundlewalker lint",
    "bundlewalker workspace status",
    "bundlewalker workspace backup ../example.zip",
    "bundlewalker workspace restore ../example.zip ../restored",
    "bundlewalker workspace status ../restored",
)
MD = MarkdownIt("commonmark").enable("table")


def _run(args: Sequence[str], cwd: Path) -> str:
    executable = Path(sys.executable).parent / args[0]
    result = subprocess.run(
        [str(executable), *args[1:]],
        cwd=cwd,
        timeout=60,
        capture_output=True,
        text=True,
        env={
            "PATH": os.defpath,
            "HOME": str(cwd),
            "NO_COLOR": "1",
            "COLUMNS": "110",
            "PYTHONUTF8": "1",
            "TERM": "dumb",
        },
    )
    if result.returncode:
        raise ValueError(f"installed command failed: {args[0]}")
    return result.stdout


def example(text: str) -> None:
    marker = "<!-- qualification-example -->\n" + FENCE + "bash\n"
    _, found, rest = text.partition(marker)
    block, closed, _ = rest.partition("\n" + FENCE)
    if not found or not closed or text.count(marker) != 1 or tuple(block.splitlines()) != EXAMPLE:
        raise ValueError("unexpected guide example")
    # Execute only a fixed argument list, never a shell or executable Markdown.
    with TemporaryDirectory() as temp:
        cwd = Path(temp).resolve()
        for line in EXAMPLE:
            if line == "cd example":
                cwd /= "example"
                continue
            result = _run(line.split(), cwd)
            if "workspace status" in line and "Workspace format: 1" not in result:
                raise ValueError("unexpected workspace format")
        for name in ("wiki/index.md", "wiki/log.md", "bundlewalker.toml"):
            if (cwd / name).read_bytes() != (cwd.parent / "restored" / name).read_bytes():
                raise ValueError("restore changed example workspace")


def _commands(command: Any, path: str) -> Iterable[tuple[str, list[str]]]:
    options: list[str] = []
    for p in command.params:
        if getattr(p, "hidden", False):
            continue
        options.extend(
            [*p.opts, *p.secondary_opts] if p.opts[0].startswith("-") else [p.name.upper()]
        )
    yield path, options
    for name, child in sorted(getattr(command, "commands", {}).items()):
        if not child.hidden:
            yield from _commands(child, path + " " + name)


def _codes(items: Iterable[str]) -> str:
    return ", ".join(chr(96) + item + chr(96) for item in items) or "—"


def cli() -> list[str]:
    rows = [
        "## Installed commands",
        "",
        "Every command also accepts `--help`.",
        "",
        "| Command | Arguments and options |",
        "| --- | --- |",
    ]
    with TemporaryDirectory() as temp:
        for path, options in _commands(get_command(app), "bundlewalker"):
            help_text = _run([*path.split(), "--help"], Path(temp))
            if any(name not in help_text for name in options if name.startswith("-")):
                raise ValueError("Typer and installed help differ for " + path)
            rows.append(f"| `{path}` | {_codes(options)} |")
        for server in ("bundlewalker-mcp", "bundlewalker-web"):
            help_text = _run([server, "--help"], Path(temp))
            flags = sorted(set(re.findall(r"--[a-z][a-z-]+", help_text)) - {"--help"})
            rows.append(f"| `{server}` | {_codes(flags)} |")
    return rows


def _digest(obj: object) -> str:
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _fields(schema: dict[str, Any]) -> str:
    required = schema.get("required", [])
    return _codes(k if k in required else k + "?" for k in schema.get("properties", {}))


async def mcp(ws: Workspace) -> list[str]:
    rows = [
        "## MCP discovery",
        "",
        "These rows use the live tool schemas. A question mark marks an optional field.",
        "The granted examples allow one named test model, source transmission and semantic lint.",
        "No example calls a model. A workspace policy can further restrict discovery.",
        "",
        "Release A retains legacy discovery for an unconfigured workspace. Release B is pending.",
        "Its intended default is exercised here through the explicit offline reader.",
        "",
        "| Launch | Tool | Inputs | Read only | Destructive | Idempotent | Open world |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    grants = ProviderGrants(models=frozenset({"test:offline"}), source=True, semantic=True)
    schemas: list[object] = []
    for role, approved in (
        ("legacy", False),
        ("read-only", False),
        ("trusted", False),
        ("prepare", False),
        ("prepare", True),
        ("full-access", False),
        ("full-access", True),
    ):
        server = create_mcp_server(
            WorkspaceApplication(ws),
            read_only=role == "read-only",
            trusted=role == "trusted",
            prepare=role == "prepare",
            full_access=role == "full-access",
            grants=grants if approved else None,
        )
        async with create_connected_server_and_client_session(server) as session:
            tools = (await session.list_tools()).tools
        label = ("Default" if role == "legacy" else f"`--{role}`") + (
            " + grants" if approved else ""
        )
        for tool in sorted(tools, key=lambda t: t.name):
            schemas.append((label, tool.model_dump(mode="json", exclude_none=True)))
            a = tool.annotations
            if a is None:
                raise ValueError("missing tool annotations")
            hints = " | ".join(
                "Yes" if b else "No"
                for b in (a.readOnlyHint, a.destructiveHint, a.idempotentHint, a.openWorldHint)
            )
            rows.append(f"| {label} | `{tool.name}` | {_fields(tool.inputSchema)} | {hints} |")
    return [*rows, "", f"Discovery schema SHA-256 `{_digest(schemas)}`"]


def web(ws: Workspace) -> list[str]:
    manager = WorkspaceManager()
    routes = (
        *api.create_api_routes(WorkspaceApplication(ws), manager),
        *api.create_manager_routes(manager, lambda _: Response()),
        api.create_about_route(about.current()),
    )
    rows = [
        "## Local web API",
        "",
        "Use the authenticated loopback cockpit. POST requires a session CSRF token.",
        "The managed ZIP endpoint returns binary content.",
        "",
        "| Method | Route |",
        "| --- | --- |",
    ]
    for route in sorted(routes, key=lambda r: (r.path, sorted(r.methods or []))):
        rows.extend(
            f"| {method} | `{route.path}` |"
            for method in sorted((route.methods or set()) - {"HEAD"})
        )
    rows.extend(
        [
            "",
            "### JSON fields",
            "",
            "A question mark marks an optional field.",
            "",
            "| Contract | Fields |",
            "| --- | --- |",
        ]
    )
    schemas: dict[str, object] = {}
    for name, model in sorted(vars(contracts).items()):
        if name.startswith("Web") and isinstance(model, type) and issubclass(model, BaseModel):
            schema = model.model_json_schema(
                mode="validation" if name.endswith("Request") else "serialization"
            )
            rows.append(f"| `{name}` | {_fields(schema)} |")
            schemas[name] = schema
    return [*rows, "", f"Web schema SHA-256 `{_digest(schemas)}`"]


def policy(root: Path) -> list[str]:
    ws = initialize_workspace(root / "policy", occurred_at=NOW)
    rows = [
        "## Evidence decisions",
        "",
        "Each row describes a direct read on 1 January 2026 UTC.",
        "Browse means an owner opening a readable page. "
        "Current and Trusted use the evidence evaluator.",
        "The notes have no citations. The Source has a human check and a future deadline.",
        "",
        "| Page | Browse | Current | Trusted |",
        "| --- | --- | --- | --- |",
    ]

    def record(label: str, key: str) -> None:
        docs = OkfRepository(ws.wiki_dir).scan()
        view = EvidenceView(ws.wiki_dir, docs, NOW, ws)
        flags = [
            key in docs,
            view.check(key).reason is None,
            view.check(key, AgentPolicy()).reason is None,
        ]
        rows.append(f"| {label} | " + " | ".join("Yes" if f else "No" for f in flags) + " |")

    for label, field in (
        ("Stable note", ""),
        ("Draft", "status: draft"),
        ("Retired", "status: deprecated"),
        ("Overdue", "stale_after: 2025-12-01"),
        ("Invalid deadline", "stale_after: invalid"),
    ):
        (ws.wiki_dir / "topics/note.md").write_text(
            f"---\ntype: Topic\n{field}\n---\nSynthetic note\n"
        )
        record(label, "topics/note")
    data = b"Evidence\n"
    digest = sha256(data).hexdigest()
    raw = ws.raw_dir / f"{digest[:12]}-record.txt"
    raw.write_bytes(data)
    key = "sources/record"
    source = ws.wiki_dir / (key + ".md")
    source.write_text(
        "---\ntype: Source\nstale_after: 2099-01-01\n"
        f"resource: urn:bundlewalker:source:sha256:{digest}\n"
        f"raw_path: raw/{raw.name}\nsource_sha256: {digest}\n---\nSynthetic record\n"
    )
    doc = OkfRepository(ws.wiki_dir).get(key)
    source.write_text(revise(doc, Revision(key, "verify", actor="owner"), "", "", NOW))
    record("Verified original", key)
    raw.write_bytes(b"Changed\n")
    record("Changed original", key)
    return rows


@lru_cache
def _anchors(path: Path) -> set[str]:
    data = path.read_text()
    anchors = set(re.findall(r'<(?:a|span) (?:name|id)="([^"]+)"', data))
    tokens = MD.parse(data)
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            name = "".join(
                c.content for c in tokens[i + 1].children or [] if c.type in ("text", "code_inline")
            )
            anchors.add(re.sub(r"[^\w -]", "", name.lower()).replace(" ", "-"))
    return anchors


def links(files: Iterable[Path]) -> None:
    _anchors.cache_clear()
    for path in files:
        for token in MD.parse(path.read_text()):
            for child in token.children or []:
                link = child.attrGet("href") or child.attrGet("src")
                if not link:
                    continue
                url = urlsplit(str(link))
                if url.scheme or url.netloc:
                    continue
                target = (path.parent / unquote(url.path)).resolve() if url.path else path
                if not target.exists() or (
                    url.fragment and unquote(url.fragment) not in _anchors(target)
                ):
                    raise ValueError(f"{path.name}: broken link {link}")


def compare(path: Path, expected: str) -> None:
    if not path.is_file() or path.read_bytes() != expected.encode():
        raise ValueError(f"stale {path.name}. Run python -m scripts.check_reference --write")


def render() -> str:
    rows = [
        "# Interface reference",
        "",
        "Generated from this checkout by `python -m scripts.check_reference --write`.",
        "For released behavior consult the matching tag and [user guide](user-guide.md).",
        "",
        *cli(),
    ]
    with TemporaryDirectory() as temp:
        ws = initialize_workspace(Path(temp) / "examples", occurred_at=NOW)
        rows.extend(["", *asyncio.run(mcp(ws)), "", *web(ws), "", *policy(Path(temp))])
    return "\n".join(rows) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    expected = render()
    if args.write:
        REFERENCE.write_text(expected)
    compare(REFERENCE, expected)
    example(GUIDE.read_text())
    links(
        [
            ROOT / name
            for name in (
                "README.md",
                "CONTRIBUTING.md",
                "CHANGELOG.md",
                "SECURITY.md",
                ".agents/skills/bundlewalker/SKILL.md",
                "docs/maintainers/releases.md",
                "docs/maintainers/qualification.md",
            )
        ]
        + list((ROOT / "docs").glob("*.md"))
        + list((ROOT / "docs/maintainers/evidence").glob("2026-12-30-*.md"))
        + list((ROOT / "docs/superpowers").glob("*/2026-12-30-modernization*.md"))
    )
    print("Installed commands, discovery, schemas, eligibility, guide rehearsal and links passed.")


if __name__ == "__main__":
    main()
