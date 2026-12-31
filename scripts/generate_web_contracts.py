# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Write what the frontend knows about the web contracts, from the contracts themselves.

``contracts.ts`` gets a TypeScript type for each of them and, for what the server sends, a check.
``contracts.json`` gets an example of each response for the tests of the frontend.
"""

import json
import re
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter
from pydantic.json_schema import JsonSchemaMode

from bundlewalker.application import (
    AnswerResult,
    ConceptContent,
    ConceptPage,
    ConceptSearchResult,
    ConceptSummaryResult,
    IngestionResult,
    LintResult,
    MutationResult,
    PendingReviewSummary,
    RefreshResult,
    ReviewResult,
    SynthesisResult,
    WorkspaceStatus,
)
from bundlewalker.domain import (
    Citation,
    CitedAnswer,
    FindingOrigin,
    LintFinding,
    ReviewKind,
    ReviewStatus,
    Severity,
)
from bundlewalker.interfaces.web import contracts
from bundlewalker.interfaces.web.contracts import (
    WebErrorDetail,
    WebErrorResponse,
    to_web_answer,
    to_web_concept,
    to_web_concept_page,
    to_web_ingestion,
    to_web_lint,
    to_web_mutation,
    to_web_refresh,
    to_web_review,
    to_web_search,
    to_web_synthesis,
    to_web_workspace,
)

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
TYPES = FRONTEND / "src" / "api" / "contracts.ts"
EXAMPLES = FRONTEND / "src" / "test" / "fixtures" / "contracts.json"
PRETTIER = FRONTEND / "node_modules" / ".bin" / "prettier"
REVIEW_ID = "a" * 32

# What contracts.ts may need from check.ts.
_HELPERS = (
    "anyOf",
    "arrayOf",
    "isBoolean",
    "isNull",
    "isNumber",
    "isString",
    "objectOf",
    "oneOf",
    "recordOf",
)

type Schema = dict[str, Any]


def main() -> None:
    """Write both files, with the same bytes for the same contracts."""
    if not PRETTIER.is_file():
        raise SystemExit("frontend dependencies are unavailable; run npm ci in frontend first")
    EXAMPLES.parent.mkdir(parents=True, exist_ok=True)
    EXAMPLES.write_text(
        json.dumps(_examples(), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    TYPES.write_text(_typescript(), encoding="utf-8")
    subprocess.run(
        (str(PRETTIER), "--write", str(EXAMPLES), str(TYPES)),
        check=True,
    )


def _typescript() -> str:
    declarations: list[str] = []
    for name, schema in _in_order(_definitions("Request", "validation")):
        declarations.append(_declaration(name, _translate(schema)[0]))
    for name, schema in _in_order(_definitions("Response", "serialization")):
        type_, check = _translate(schema)
        declarations.append(_declaration(name, type_))
        declarations.append(f"export const is{name}: Check<{name}> = {check};")
    body = "\n\n".join(declarations)
    helpers = [helper for helper in _HELPERS if re.search(rf"\b{helper}\b", body)]
    return f"""\
// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

// Written by scripts/generate_web_contracts.py from
// src/bundlewalker/interfaces/web/contracts.py. Do not edit it here.

import {{ {", ".join(helpers)}, type Check }} from "./check";

{body}
"""


def _definitions(suffix: str, mode: JsonSchemaMode) -> dict[str, Schema]:
    """Return the JSON Schema of all contracts of one kind, and of all that they refer to."""
    adapters: list[tuple[str, JsonSchemaMode, TypeAdapter[Any]]] = [
        (name, mode, TypeAdapter[Any](contract))
        for name, contract in vars(contracts).items()
        if name.startswith("Web") and name.endswith(suffix)
    ]
    _, schema = TypeAdapter.json_schemas(adapters, ref_template="{model}")
    return schema["$defs"]


def _in_order(definitions: dict[str, Schema]) -> Iterator[tuple[str, Schema]]:
    """Give every definition after those that it refers to."""
    given: set[str] = set()

    def visit(name: str) -> Iterator[tuple[str, Schema]]:
        if name in given:
            return
        given.add(name)
        for reference in re.findall(r'"\$ref": "(\w+)"', json.dumps(definitions[name])):
            yield from visit(reference)
        yield name, definitions[name]

    for name in definitions:
        yield from visit(name)


def _declaration(name: str, type_: str) -> str:
    if type_.startswith("{"):
        return f"export interface {name} {type_}"
    return f"export type {name} = {type_};"


def _translate(schema: Schema) -> tuple[str, str]:
    """Return the TypeScript type that a schema describes, and the check for that type.

    What the contracts say about lengths, ranges and patterns is left to the server.
    """
    match schema:
        case {"$ref": str(name)}:
            return name, f"is{name}"
        case {"const": _}:
            text = json.dumps(schema["const"])
            return text, f"oneOf({text})"
        case {"enum": _}:
            texts = [json.dumps(value) for value in schema["enum"]]
            return " | ".join(texts), f"oneOf({', '.join(texts)})"
        case {"anyOf": _}:
            options = [_translate(option) for option in schema["anyOf"]]
            return (
                " | ".join(type_ for type_, _ in options),
                f"anyOf({', '.join(check for _, check in options)})",
            )
        case {"type": "array"}:
            type_, check = _translate(schema["items"])
            return f"readonly ({type_})[]", f"arrayOf({check})"
        case {"type": "object", "properties": _}:
            fields = {name: _translate(field) for name, field in schema["properties"].items()}
            if not fields:
                return "Readonly<Record<string, never>>", "objectOf({})"
            required = schema.get("required", [])
            types = (
                f"  readonly {name}{'' if name in required else '?'}: {type_};\n"
                for name, (type_, _) in fields.items()
            )
            checks = (f"{name}: {check}" for name, (_, check) in fields.items())
            return f"{{\n{''.join(types)}}}", f"objectOf({{ {', '.join(checks)} }})"
        case {"type": "object"}:
            type_, check = _translate(schema["additionalProperties"])
            return f"Readonly<Record<string, {type_}>>", f"recordOf({check})"
        case {"type": "integer"}:
            return "number", "isNumber"
        case {"type": "string" | "boolean" | "null" as name}:
            return name, f"is{name.capitalize()}"
        case _:
            raise TypeError(f"no TypeScript is known for {schema}")


def _examples() -> dict[str, object]:
    review = _review()
    answer = _answer()
    summary = _summary()
    finding = LintFinding(
        origin=FindingOrigin.DETERMINISTIC,
        severity=Severity.WARNING,
        code="missing-description",
        message="Description is missing.",
        path="topics/agents.md",
        evidence_paths=["topics/agents.md"],
        remediation="Add a description.",
    )
    responses = {
        "about": contracts.WebAboutResponse(
            version="1.2.3",
            commit="c" * 40,
            modified=False,
            python_version="3.13.0",
            platform="Linux (x86_64)",
            okf_version="0.3",
            workspace_format=1,
        ),
        "pick_directory": contracts.WebPickDirectoryResponse(path="/workspaces/Field notes"),
        "pick_directory_cancel": contracts.WebPickDirectoryResponse(path=None),
        "create_workspace": contracts.WebCreateWorkspaceResponse(id="3" * 32),
        "open_bookmark": contracts.WebOpenBookmarkResponse(key="2" * 32),
        "bookmarks": contracts.WebBookmarksResponse(
            csrf_token="fixture-manager-csrf",
            items=(
                contracts.WebBookmark(
                    id="1" * 32,
                    name="Field notes",
                    path="/example/research",
                    saved=True,
                    favorite=True,
                    available=True,
                    last_opened=None,
                ),
            ),
        ),
        "workspace_start": contracts.WebWorkspaceStartResponse(
            display_name="knowledge",
            config_version=3,
            pending_review=None,
            csrf_token="fixture-csrf-token",
        ),
        "workspace": to_web_workspace(
            WorkspaceStatus(
                display_name="knowledge",
                config_version=3,
                concept_counts={"Topic": 1},
                pending_review=None,
            ),
            csrf_token="fixture-csrf-token",
        ),
        "workspace_pending": to_web_workspace(
            WorkspaceStatus(
                display_name="knowledge",
                config_version=3,
                concept_counts={"Topic": 1},
                pending_review=PendingReviewSummary(
                    review_id=REVIEW_ID,
                    kind=ReviewKind.INGESTION,
                    status=ReviewStatus.PENDING,
                    summary="Add agent notes",
                ),
            ),
            csrf_token="fixture-csrf-token",
        ),
        "neighborhood": contracts.WebNeighborhoodResponse(pages=(), issues=(), truncated=False),
        "health": contracts.WebHealthResponse(
            total=1,
            checked=0,
            counts={"unchecked": 1},
            severities={},
            titles={},
            findings=(),
            deterministic_has_errors=False,
            next_cursor=None,
        ),
        "concept_page": to_web_concept_page(ConceptPage(items=(summary,), next_cursor="page-2")),
        "concept": to_web_concept(
            ConceptContent(
                **summary.model_dump(exclude={"resource_uri"}),
                resource_uri=summary.resource_uri,
                markdown="# Agents\n\nAgents can use tools.\n",
                digest="b" * 64,
            )
        ),
        "search": to_web_search(ConceptSearchResult(items=(summary,))),
        "answer": to_web_answer(answer),
        "lint": to_web_lint(LintResult(findings=(finding,), deterministic_has_errors=False)),
        "review": to_web_review(review),
        "ingestion_duplicate": to_web_ingestion(IngestionResult(status="duplicate", review=None)),
        "ingestion_pending": to_web_ingestion(IngestionResult(status="pending", review=review)),
        "synthesis": to_web_synthesis(SynthesisResult(answer=answer, review=review)),
        "refresh_current": to_web_refresh(
            RefreshResult(
                status="current",
                concept_id="syntheses/agents",
                answer=answer,
                review=None,
            )
        ),
        "refresh_pending": to_web_refresh(
            RefreshResult(
                status="pending",
                concept_id="syntheses/agents",
                answer=answer,
                review=review,
            )
        ),
        "mutation": to_web_mutation(MutationResult(review_id=REVIEW_ID, status="applied")),
        "error": WebErrorResponse(
            error=WebErrorDetail(
                code="review_stale",
                message="review is stale",
                retryable=False,
            )
        ),
    }
    return {name: response.model_dump(mode="json") for name, response in responses.items()}


def _review() -> ReviewResult:
    return ReviewResult(
        review_id=REVIEW_ID,
        kind=ReviewKind.INGESTION,
        status=ReviewStatus.PENDING,
        summary="Add agent notes",
        diff="diff --git a/topics/agents.md b/topics/agents.md\n",
        changed_paths=("topics/agents.md",),
        created_at=datetime(2026, 7, 25, 12, 0, tzinfo=UTC),
        resource_uri="bundlewalker://review/pending",
    )


def _answer() -> AnswerResult:
    return AnswerResult(
        answer=CitedAnswer(
            title="Agent tools",
            body="Agents can use tools.",
            citations=[Citation(number=1, concept_id="topics/agents")],
        ),
        markdown="# Agent tools\n\nAgents can use tools. [1]\n",
    )


def _summary() -> ConceptSummaryResult:
    return ConceptSummaryResult(
        concept_id="topics/agents",
        type="Topic",
        title="Agents",
        description="How agents work.",
        tags=("agents",),
        resource_uri="bundlewalker://concept/topics/agents",
    )


if __name__ == "__main__":
    main()
