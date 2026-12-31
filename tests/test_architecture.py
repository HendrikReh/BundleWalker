# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Which part of the package may import which.

The parts form layers. A module imports from its own part and from the layers below it, never
from a layer above or beside it, not even for a type. The table in ``CONTRIBUTING.md``
describes the same order.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

PACKAGE = "bundlewalker"
SOURCE = Path(__file__).parents[1] / "src" / PACKAGE

# From the outside in. A part may import the parts in the lines below its own.
LAYERS: tuple[frozenset[str], ...] = (
    frozenset({"__main__"}),
    frozenset({"cli"}),
    frozenset({"interfaces"}),
    frozenset({"application"}),
    frozenset({"workflows"}),
    frozenset({"upgrades"}),
    frozenset({"backups"}),
    frozenset({"compatibility"}),
    frozenset({"agents", "transactions"}),
    frozenset({"changes", "retrieval"}),
    frozenset({"evidence"}),
    frozenset({"originals"}),
    frozenset({"coordination"}),
    frozenset({"workspace"}),
    frozenset({"okf"}),
    frozenset({"conventions"}),
    frozenset({"domain"}),
    frozenset({"build", "cancellation", "convention_presets", "errors", "files", "logs", "paths"}),
    frozenset({""}),
)
# An interface turns requests into calls of the application and its results into output. It
# reaches the layers between the application and these parts through the application only.
OPEN_TO_INTERFACES = frozenset(
    {"application", "conventions", "coordination", "domain", "errors", "logs", "paths"}
)
MODEL_LIBRARY = "pydantic_ai"
# The modules that import the model library where they start: see bundlewalker.agents.runtime.
USES_THE_MODEL_LIBRARY = frozenset({f"{PACKAGE}.agents.runtime", f"{PACKAGE}.agents.tools"})


class When(Enum):
    """When an import statement takes effect."""

    START = auto()
    """When its module is imported."""
    CALL = auto()
    """When the function that it stands in is called."""
    TYPES = auto()
    """Never, but for a type checker."""


@dataclass(frozen=True, slots=True)
class Import:
    module: str
    target: str
    line: int
    when: When

    def __str__(self) -> str:
        return f"{self.module}:{self.line} imports {self.target}"


def _modules() -> dict[str, Path]:
    modules: dict[str, Path] = {}
    for path in sorted(SOURCE.rglob("*.py")):
        parts = (PACKAGE, *path.relative_to(SOURCE).with_suffix("").parts)
        modules[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return modules


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _imported_names(node: ast.AST, when: When = When.START) -> Iterator[tuple[str, int, When]]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.If) and _is_type_checking(child.test):
            yield from _imported_names(ast.Module(child.body, []), When.TYPES)
            yield from _imported_names(ast.Module(child.orelse, []), when)
        elif isinstance(child, ast.Import):
            for alias in child.names:
                yield alias.name, child.lineno, when
        elif isinstance(child, ast.ImportFrom):
            assert child.level == 0, "the package uses absolute imports"
            assert child.module is not None
            for alias in child.names:
                yield f"{child.module}.{alias.name}", child.lineno, when
        elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            yield from _imported_names(child, When.CALL)
        else:
            yield from _imported_names(child, when)


def _imports() -> list[Import]:
    modules = _modules()
    found: list[Import] = []
    for module, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for name, line, when in _imported_names(tree):
            target = name
            if target.partition(".")[0] == PACKAGE:
                # ``from package.module import name`` names a module or something inside one.
                while target not in modules:
                    target = target.rpartition(".")[0]
            found.append(Import(module, target, line, when))
    return found


def _part(module: str) -> str:
    """Return the part of the package that a module belongs to; the package itself is ``""``."""
    return module.partition(".")[2].partition(".")[0]


def _layer(part: str) -> int:
    for index, layer in enumerate(LAYERS):
        if part in layer:
            return index
    raise AssertionError(f"{PACKAGE}.{part} belongs to no layer: add it to LAYERS")


def _within_the_package(imports: list[Import]) -> list[Import]:
    return [found for found in imports if found.target.partition(".")[0] == PACKAGE]


def test_every_part_of_the_package_belongs_to_a_layer() -> None:
    parts = {_part(module) for module in _modules()}

    assert parts == frozenset().union(*LAYERS)


def test_a_module_imports_only_from_its_own_part_and_from_the_layers_below() -> None:
    upward = [
        str(found)
        for found in _within_the_package(_imports())
        if _part(found.module) != _part(found.target)
        and _layer(_part(found.target)) <= _layer(_part(found.module))
    ]

    assert upward == []


def test_an_interface_reaches_the_workspace_through_the_application() -> None:
    around = [
        str(found)
        for found in _within_the_package(_imports())
        if _part(found.module) == "interfaces"
        and found.when is not When.TYPES
        and _part(found.target) not in OPEN_TO_INTERFACES | {"interfaces", ""}
    ]

    assert around == []


def test_only_the_runtime_of_the_agents_imports_the_model_library() -> None:
    imports = [found for found in _imports() if found.when is not When.TYPES]
    elsewhere = [
        str(found)
        for found in imports
        if found.target.partition(".")[0] == MODEL_LIBRARY
        and found.module not in USES_THE_MODEL_LIBRARY
    ]
    at_the_start = [
        str(found)
        for found in imports
        if found.target in USES_THE_MODEL_LIBRARY
        and found.module not in USES_THE_MODEL_LIBRARY
        and found.when is When.START
    ]

    assert elsewhere == []
    # A module that imported one of them where it starts would bring the library into every
    # command, the ones that run no model too.
    assert at_the_start == []


def test_only_the_review_service_decides_pending_reviews() -> None:
    decisions = {"apply_pending_review", "discard_pending_review"}
    for module, path in _modules().items():
        if (
            _part(module) not in {"application", "interfaces"}
            or module == "bundlewalker.application.reviews"
        ):
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "bundlewalker.transactions":
                assert not decisions.intersection(alias.name for alias in node.names), module
            if isinstance(node, ast.Attribute):
                assert node.attr not in decisions, module


def test_adapters_cannot_submit_workspace_callbacks() -> None:
    from bundlewalker.application import WorkspaceApplication

    assert not hasattr(WorkspaceApplication, "inspect_bundle")
    for module, path in _modules().items():
        if _part(module) == "interfaces":
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute):
                    assert node.attr not in {"inspect_bundle", "source_versions"}, module


def test_model_workflows_are_behind_application_operations() -> None:
    users = {
        found.module
        for found in _imports()
        if _part(found.module) == "application"
        and found.target
        in {
            "bundlewalker.workflows.ask",
            "bundlewalker.workflows.ingest",
            "bundlewalker.workflows.lint",
        }
    }
    assert users == {
        "bundlewalker.application.execution",
        "bundlewalker.application.model_operations",
    }


def test_facade_only_composes_application_services() -> None:
    forbidden = [
        str(found)
        for found in _within_the_package(_imports())
        if found.module == "bundlewalker.application.facade"
        and _part(found.target) != "application"
    ]
    assert forbidden == []


def test_owner_administration_is_not_exposed_to_servers() -> None:
    owner_only = {"LifecycleApplication", "DiagnosticsApplication"}
    for module, path in _modules().items():
        if _part(module) != "interfaces" or module == "bundlewalker.interfaces.cli":
            continue
        tree = ast.parse(path.read_text())
        for name, _line, _when in _imported_names(tree):
            assert name.rsplit(".", 1)[-1] not in owner_only, module
            assert not name.startswith(
                ("bundlewalker.application.lifecycle", "bundlewalker.application.diagnostics")
            ), module
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                assert node.attr not in owner_only, module


def test_public_facade_and_dependencies_remain_importable() -> None:
    from bundlewalker import application
    from bundlewalker.application import facade

    assert application.WorkspaceApplication is facade.WorkspaceApplication
    assert application.ApplicationDependencies is facade.ApplicationDependencies
