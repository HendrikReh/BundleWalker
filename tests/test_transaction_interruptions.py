# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: GPL-3.0-or-later

"""Interruption at every filesystem step must leave a workspace that still works.

The tests stop a transaction operation before each step that changes the directory structure
and then run ordinary recovery, the way the next BundleWalker process would. Whatever the
stopping point, the live wiki must hold exactly the reviewed base or the reviewed new tree and
the workspace must accept the next review.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from bundlewalker.changes import ChangeValidationContext
from bundlewalker.domain import (
    ChangeOperation,
    ChangeSet,
    Citation,
    ConceptType,
    DraftConcept,
    ReviewKind,
    ReviewStatus,
)
from bundlewalker.errors import TransactionError
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import (
    PreparedTransaction,
    apply_pending_review,
    discard_pending_review,
    get_pending_review,
    prepare_transaction,
    recover_transactions,
    repair_transactions,
)
from bundlewalker.workspace import (
    RawSource,
    Workspace,
    discover_workspace,
    initialize_workspace,
    load_raw_source,
)

NOW = datetime(2026, 7, 18, 12, 0, tzinfo=UTC)
CRASH_EXIT = 86
_WORKER_VARIABLE = "BUNDLEWALKER_INTERRUPTION_WORKER"

# Every change to the directory structure goes through one of these calls. ``fsync`` is left
# out on purpose: it changes nothing a simulated interruption can observe, so the state
# before an fsync is the state before the next call listed here.
_PRIMITIVES = ("link", "mkdir", "rename", "replace", "rmdir", "unlink")
# Interrupting recovery itself multiplies the work, so only this many evenly spaced steps of
# each recovery are tried.
_RECOVERY_STEPS_PER_INTERRUPTION = 6


class _SimulatedCrash(BaseException):
    """Stands in for a process death; deliberately not an Exception."""


class _CrashInjector:
    """Stop an operation before its Nth structural step, then keep the process 'dead'."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.trace: list[str] = []
        self._crash_at: int | None = None
        self._armed = False
        self._dead = False
        for name in _PRIMITIVES:
            monkeypatch.setattr(os, name, self._wrap(name, getattr(os, name)))

    def _wrap(self, name: str, original: Callable[..., Any]) -> Callable[..., Any]:
        def primitive(*args: Any, **kwargs: Any) -> Any:
            if self._dead:
                # A killed process runs no cleanup handler, so handlers must not get to
                # change the filesystem after the simulated death either.
                raise _SimulatedCrash
            if self._armed:
                self.trace.append(name)
                if len(self.trace) == self._crash_at:
                    self._dead = True
                    raise _SimulatedCrash
            return original(*args, **kwargs)

        return primitive

    def run(self, operation: Callable[[], object], *, crash_at: int | None) -> bool:
        """Run one operation and report whether the simulated crash interrupted it."""
        self.trace = []
        self._crash_at = crash_at
        self._armed = True
        try:
            operation()
        except _SimulatedCrash:
            return True
        finally:
            self._armed = False
            self._dead = False
        return False


@dataclass(frozen=True, slots=True)
class _Scenario:
    workspace: Workspace
    source: RawSource
    change_set: ChangeSet
    context: ChangeValidationContext
    base_tree: dict[str, bytes]


def _tree_bytes(root: Path) -> dict[str, bytes]:
    if not root.is_dir():
        return {}
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def _source_change(
    workspace: Workspace,
    source_path: Path,
    title: str,
) -> tuple[RawSource, ChangeSet, ChangeValidationContext]:
    source = load_raw_source(source_path, workspace)
    draft = DraftConcept(
        operation=ChangeOperation.CREATE,
        path=source.concept_id,
        type=ConceptType.SOURCE,
        title=title,
        description=f"Knowledge about {title}.",
        tags=["test"],
        body=f"# {title}\n\nA grounded claim [1].\n",
        citations=[Citation(number=1, concept_id=source.concept_id, start_line=1, end_line=1)],
    )
    change_set = ChangeSet(
        summary=f"Integrated {title}.",
        source_sha256=source.sha256,
        drafts=[draft],
    )
    context = ChangeValidationContext(
        mode="ingest",
        repository=OkfRepository(workspace.wiki_dir),
        readable_concepts=frozenset(),
        source=source,
    )
    return source, change_set, context


def _source_path(workspace: Workspace) -> Path:
    return workspace.root.parent / f"{workspace.root.name}-source.txt"


def _open_scenario(workspace: Workspace) -> _Scenario:
    source, change_set, context = _source_change(
        workspace,
        _source_path(workspace),
        "Source notes",
    )
    return _Scenario(
        workspace=workspace,
        source=source,
        change_set=change_set,
        context=context,
        base_tree=_tree_bytes(workspace.wiki_dir),
    )


def _scenario(root: Path) -> _Scenario:
    workspace = initialize_workspace(root, occurred_at=NOW)
    _source_path(workspace).write_bytes(b"first line\nsecond line\n")
    return _open_scenario(workspace)


def _scenario_with_other_programs(root: Path) -> _Scenario:
    """A workspace whose wiki also holds what a file manager and editors keep in it."""
    # Not imported at the top: this file also runs as a script, where "tests" is no package.
    from tests.other_programs import add_files_of_other_programs

    workspace = initialize_workspace(root, occurred_at=NOW)
    _source_path(workspace).write_bytes(b"first line\nsecond line\n")
    add_files_of_other_programs(workspace.wiki_dir)
    return _open_scenario(workspace)


def _prepare(scenario: _Scenario) -> PreparedTransaction:
    return prepare_transaction(
        scenario.workspace,
        scenario.change_set,
        scenario.context,
        scenario.source,
        NOW,
        kind=ReviewKind.INGESTION,
    )


def _private_entries(workspace: Workspace, name: str) -> list[str]:
    directory = workspace.root / ".bundlewalker" / name
    return sorted(path.name for path in directory.iterdir()) if directory.is_dir() else []


def _assert_recovers_to_a_usable_workspace(
    scenario: _Scenario,
    new_tree: dict[str, bytes] | None,
    *,
    accepted: bool = False,
) -> str:
    """Run restart recovery and check every invariant; return ``base`` or ``new``.

    ``accepted`` says that the interrupted operation was an apply. Recovery rolls an accepted
    change back when it was interrupted between the two renames of the wiki swap; the raw
    source it had already persisted then stays behind, byte-identical to the reviewed source.
    """
    workspace = scenario.workspace
    recover_transactions(workspace)
    pending = get_pending_review(workspace)
    live_tree = _tree_bytes(workspace.wiki_dir)
    raw_destination = workspace.root / scenario.source.stored_relative_path

    assert not has_errors(lint_bundle(workspace.wiki_dir, workspace))
    assert _private_entries(workspace, "scratch") == []
    if pending is None:
        assert _private_entries(workspace, "transactions") == []
        if live_tree == scenario.base_tree:
            outcome = "base"
            if accepted and raw_destination.exists():
                assert raw_destination.read_bytes() == scenario.source.content
            else:
                assert not raw_destination.exists()
        else:
            outcome = "new"
            assert new_tree is not None
            assert live_tree == new_tree
            assert raw_destination.read_bytes() == scenario.source.content
    else:
        outcome = "base"
        assert pending.status is ReviewStatus.PENDING
        assert live_tree == scenario.base_tree
        assert _private_entries(workspace, "transactions") == [pending.review_id]
        assert not raw_destination.exists()
        discard_pending_review(workspace, pending.review_id)
        assert get_pending_review(workspace) is None

    # The workspace must accept and complete another review after any interruption.
    follow_up_path = workspace.root.parent / f"{workspace.root.name}-follow-up.txt"
    follow_up_path.write_bytes(b"follow-up line\n")
    follow_up_source, follow_up_change, follow_up_context = _source_change(
        workspace,
        follow_up_path,
        "Follow-up notes",
    )
    follow_up = prepare_transaction(
        workspace,
        follow_up_change,
        follow_up_context,
        follow_up_source,
        NOW,
        kind=ReviewKind.INGESTION,
    )
    apply_pending_review(workspace, follow_up.transaction_id)
    assert get_pending_review(workspace) is None
    assert (workspace.wiki_dir / f"{follow_up_source.concept_id}.md").is_file()
    assert not has_errors(lint_bundle(workspace.wiki_dir, workspace))
    return outcome


def _interrupt_everywhere(
    tmp_path: Path,
    injector: _CrashInjector,
    *,
    setup: Callable[[_Scenario], dict[str, bytes] | None],
    operation: Callable[[_Scenario], object],
    accepted: bool = False,
    new_scenario: Callable[[Path], _Scenario] = _scenario,
    also: Callable[[_Scenario], None] | None = None,
) -> tuple[int, set[str], list[str]]:
    """Interrupt ``operation`` before each step; return step count, outcomes and failures.

    ``also`` is one more check of the recovered workspace, on top of the common ones.
    """
    rehearsal = new_scenario(tmp_path / "rehearsal")
    setup(rehearsal)
    assert injector.run(lambda: operation(rehearsal), crash_at=None) is False
    steps = list(injector.trace)

    outcomes: set[str] = set()
    failures: list[str] = []
    for crash_at, step in enumerate(steps, start=1):
        scenario = new_scenario(tmp_path / f"crash-{crash_at:04d}")
        new_tree = setup(scenario)
        interrupted = injector.run(lambda bound=scenario: operation(bound), crash_at=crash_at)
        assert interrupted, f"step {crash_at} was never reached"
        try:
            outcomes.add(
                _assert_recovers_to_a_usable_workspace(scenario, new_tree, accepted=accepted)
            )
            if also is not None:
                also(scenario)
        except Exception as error:
            failures.append(
                f"interrupted before step {crash_at}/{len(steps)} ({step}): "
                f"{type(error).__name__}: {error}"
            )
    return len(steps), outcomes, failures


def _report(failures: list[str]) -> str:
    shown = "\n".join(failures[:5])
    return f"{len(failures)} interruption point(s) left an unusable workspace:\n{shown}"


def test_interrupting_preparation_at_any_step_keeps_the_workspace_usable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    injector = _CrashInjector(monkeypatch)

    def no_setup(_scenario: _Scenario) -> dict[str, bytes] | None:
        return None

    steps, outcomes, failures = _interrupt_everywhere(
        tmp_path,
        injector,
        setup=no_setup,
        operation=_prepare,
    )

    assert steps >= 10
    assert not failures, _report(failures)
    assert outcomes == {"base"}


def test_interrupting_discard_at_any_step_keeps_the_workspace_usable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    injector = _CrashInjector(monkeypatch)
    review_ids: dict[Path, str] = {}

    def prepare_review(scenario: _Scenario) -> dict[str, bytes] | None:
        review_ids[scenario.workspace.root] = _prepare(scenario).transaction_id
        return None

    def discard(scenario: _Scenario) -> None:
        discard_pending_review(scenario.workspace, review_ids[scenario.workspace.root])

    steps, outcomes, failures = _interrupt_everywhere(
        tmp_path,
        injector,
        setup=prepare_review,
        operation=discard,
    )

    assert steps >= 3
    assert not failures, _report(failures)
    assert outcomes == {"base"}


def test_interrupting_apply_at_any_step_keeps_the_workspace_usable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    injector = _CrashInjector(monkeypatch)
    review_ids: dict[Path, str] = {}

    def prepare_review(scenario: _Scenario) -> dict[str, bytes] | None:
        prepared = _prepare(scenario)
        review_ids[scenario.workspace.root] = prepared.transaction_id
        return _tree_bytes(prepared.prospective_wiki)

    def apply(scenario: _Scenario) -> None:
        apply_pending_review(scenario.workspace, review_ids[scenario.workspace.root])

    steps, outcomes, failures = _interrupt_everywhere(
        tmp_path,
        injector,
        setup=prepare_review,
        operation=apply,
        accepted=True,
    )

    assert steps >= 8
    assert not failures, _report(failures)
    # Early interruptions keep the reviewed base; later ones complete the accepted commit.
    assert outcomes == {"base", "new"}


def test_interrupting_apply_at_any_step_keeps_what_other_programs_keep_in_the_wiki(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Wherever an apply stops, the files of other programs are all there afterwards."""
    injector = _CrashInjector(monkeypatch)
    review_ids: dict[Path, str] = {}
    kept: dict[Path, dict[str, bytes]] = {}

    def theirs(tree: dict[str, bytes]) -> dict[str, bytes]:
        return {
            relative: content
            for relative, content in tree.items()
            if any(part.startswith(".") for part in relative.split("/"))
            or relative.endswith("Thumbs.db")
        }

    def prepare_review(scenario: _Scenario) -> dict[str, bytes] | None:
        prepared = _prepare(scenario)
        review_ids[scenario.workspace.root] = prepared.transaction_id
        kept[scenario.workspace.root] = theirs(scenario.base_tree)
        assert len(kept[scenario.workspace.root]) == 9
        # A review holds nothing of other programs; the applied wiki has all of it.
        new_tree = _tree_bytes(prepared.prospective_wiki)
        assert theirs(new_tree) == {}
        return new_tree | kept[scenario.workspace.root]

    def apply(scenario: _Scenario) -> None:
        apply_pending_review(scenario.workspace, review_ids[scenario.workspace.root])

    def nothing_of_theirs_is_lost(scenario: _Scenario) -> None:
        # By now recovery has run and a second review was applied on top.
        wiki = scenario.workspace.wiki_dir
        assert theirs(_tree_bytes(wiki)) == kept[scenario.workspace.root]
        lock = wiki / "topics" / ".#agents.md"
        assert lock.is_symlink()
        assert os.readlink(lock) == "someone@host.1234:1700000000"

    steps, outcomes, failures = _interrupt_everywhere(
        tmp_path,
        injector,
        setup=prepare_review,
        operation=apply,
        accepted=True,
        new_scenario=_scenario_with_other_programs,
        also=nothing_of_theirs_is_lost,
    )

    # Copying their directories into the new wiki adds steps of its own.
    assert steps >= 16
    assert not failures, _report(failures)
    assert outcomes == {"base", "new"}


def test_interrupting_recovery_itself_keeps_the_workspace_usable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second interruption, during the recovery of the first, must be just as harmless."""
    injector = _CrashInjector(monkeypatch)

    def interrupted_apply(root: Path, crash_at: int | None) -> tuple[_Scenario, dict[str, bytes]]:
        scenario = _scenario(root)
        prepared = _prepare(scenario)
        new_tree = _tree_bytes(prepared.prospective_wiki)
        review_id = prepared.transaction_id
        injector.run(
            lambda: apply_pending_review(scenario.workspace, review_id),
            crash_at=crash_at,
        )
        return scenario, new_tree

    interrupted_apply(tmp_path / "rehearsal", None)
    apply_steps = list(injector.trace)
    # Recovery differs most around the structural moves of the commit: the raw-source link,
    # the two renames of the wiki swap, and the renames that retire the backup and the entry.
    first_points = sorted(
        {
            index + offset
            for index, step in enumerate(apply_steps, start=1)
            if step in {"link", "rename"}
            for offset in (0, 1)
            if index + offset <= len(apply_steps)
        }
    )

    failures: list[str] = []
    checked = 0
    for first in first_points:
        probe, _new_tree = interrupted_apply(tmp_path / f"probe-{first:04d}", first)
        injector.run(lambda bound=probe: recover_transactions(bound.workspace), crash_at=None)
        recovery_steps = len(injector.trace)
        stride = max(1, recovery_steps // _RECOVERY_STEPS_PER_INTERRUPTION)
        for second in range(1, recovery_steps + 1, stride):
            scenario, new_tree = interrupted_apply(
                tmp_path / f"double-{first:04d}-{second:04d}",
                first,
            )
            injector.run(
                lambda bound=scenario: recover_transactions(bound.workspace),
                crash_at=second,
            )
            checked += 1
            try:
                _assert_recovers_to_a_usable_workspace(scenario, new_tree, accepted=True)
            except Exception as error:
                failures.append(
                    f"apply interrupted before step {first}, recovery before step {second}: "
                    f"{type(error).__name__}: {error}"
                )

    assert len(first_points) >= 6
    assert checked >= len(first_points)
    assert not failures, _report(failures)


def test_interrupting_the_rollback_of_a_concurrent_edit_keeps_every_wiki_whole(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An editor saves into the old wiki during the swap, and the process dies after that.

    The apply puts the edited wiki back. Wherever it stops, the live wiki is one of the whole
    trees, and the edit is in it or in what a repair sets aside.
    """
    injector = _CrashInjector(monkeypatch)
    rename = os.rename

    def edit_the_wiki_that_was_moved_out(
        source: Any,
        target: Any,
        *arguments: Any,
        **options: Any,
    ) -> None:
        rename(source, target, *arguments, **options)
        if os.fspath(source) == "wiki" and os.fspath(target) == "backup-wiki":
            descriptor = os.open(
                "backup-wiki/topics/late.md",
                os.O_WRONLY | os.O_CREAT,
                dir_fd=options["dst_dir_fd"],
            )
            os.write(descriptor, b"---\ntype: Topic\ntitle: Late\n---\n\n# Late\n")
            os.close(descriptor)

    monkeypatch.setattr(os, "rename", edit_the_wiki_that_was_moved_out)

    def apply(root: Path, crash_at: int | None) -> tuple[_Scenario, dict[str, bytes]]:
        scenario = _scenario(root)
        prepared = _prepare(scenario)
        new_tree = _tree_bytes(prepared.prospective_wiki)

        def apply_and_ignore_the_refusal() -> None:
            with suppress(TransactionError):
                apply_pending_review(scenario.workspace, prepared.transaction_id)

        injector.run(apply_and_ignore_the_refusal, crash_at=crash_at)
        return scenario, new_tree

    rehearsal, _ = apply(tmp_path / "rehearsal", None)
    steps = list(injector.trace)
    assert "topics/late.md" in _tree_bytes(rehearsal.workspace.wiki_dir)

    edits_kept = 0
    for crash_at in range(1, len(steps) + 1):
        scenario, new_tree = apply(tmp_path / f"crash-{crash_at:04d}", crash_at)
        workspace = scenario.workspace
        edited = any(workspace.root.rglob("late.md"))
        try:
            recover_transactions(workspace)
        except TransactionError:
            repair_transactions(workspace, occurred_at=NOW)

        live_tree = _tree_bytes(workspace.wiki_dir)
        where = f"interrupted before step {crash_at}/{len(steps)} ({steps[crash_at - 1]})"
        own_edit = live_tree.pop("topics/late.md", None)
        assert live_tree in (scenario.base_tree, new_tree), where
        assert get_pending_review(workspace) is None or not edited, where
        if edited:
            edits_kept += 1
            assert own_edit is not None or any(
                (workspace.root / ".bundlewalker" / "quarantine").rglob("late.md")
            ), where
    assert edits_kept >= 4


def _kill_before_step(operation: str, workspace: Workspace, review_id: str, step: int) -> None:
    """Run one operation in a child process that dies, uncleanly, before the given step."""
    environment = os.environ.copy()
    environment[_WORKER_VARIABLE] = "1"
    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            operation,
            str(workspace.root),
            review_id or "-",
            str(step),
        ],
        check=False,
        env=environment,
        timeout=60,
    )
    assert result.returncode == CRASH_EXIT


def _worker(operation: str, root: Path, review_id: str, step: int) -> None:
    calls = 0

    def exit_before(original: Callable[..., Any]) -> Callable[..., Any]:
        def primitive(*args: Any, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            if calls == step:
                os._exit(CRASH_EXIT)
            return original(*args, **kwargs)

        return primitive

    workspace = discover_workspace(root)
    scenario = _open_scenario(workspace) if operation == "prepare" else None
    for name in _PRIMITIVES:
        setattr(os, name, exit_before(getattr(os, name)))
    if scenario is not None:
        _prepare(scenario)
    elif operation == "apply":
        apply_pending_review(workspace, review_id)
    else:
        discard_pending_review(workspace, review_id)
    raise AssertionError(f"{operation} finished before step {step}")


if __name__ == "__main__" and os.environ.get(_WORKER_VARIABLE) == "1":
    _worker(sys.argv[1], Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]))


def _steps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> list[str]:
    """Return the structural steps one operation performs, from an in-process rehearsal."""
    with monkeypatch.context() as scoped:
        injector = _CrashInjector(scoped)
        rehearsal = _scenario(tmp_path / "rehearsal")
        if operation == "prepare":
            injector.run(lambda: _prepare(rehearsal), crash_at=None)
        else:
            review_id = _prepare(rehearsal).transaction_id
            run = apply_pending_review if operation == "apply" else discard_pending_review
            injector.run(lambda: run(rehearsal.workspace, review_id), crash_at=None)
        return list(injector.trace)


def _nth(steps: list[str], name: str, occurrence: int) -> int:
    """Return the one-based position of the Nth step with the given name."""
    positions = [index for index, step in enumerate(steps, start=1) if step == name]
    return positions[occurrence]


def test_killed_process_while_staging_a_review_leaves_no_trace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _steps(tmp_path, monkeypatch, "prepare")
    publish = _nth(steps, "rename", -1)
    scenario = _scenario(tmp_path / "knowledge")

    # Dying before the publishing rename leaves everything staged in scratch storage.
    _kill_before_step("prepare", scenario.workspace, "", publish)

    assert _private_entries(scenario.workspace, "transactions") == []
    assert len(_private_entries(scenario.workspace, "scratch")) == 1
    assert _assert_recovers_to_a_usable_workspace(scenario, None) == "base"


def test_killed_process_between_the_two_wiki_renames_rolls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps = _steps(tmp_path, monkeypatch, "apply")
    scenario = _scenario(tmp_path / "knowledge")
    prepared = _prepare(scenario)
    new_tree = _tree_bytes(prepared.prospective_wiki)

    # The first rename moves the live wiki into the entry; die right after it.
    _kill_before_step(
        "apply",
        scenario.workspace,
        prepared.transaction_id,
        _nth(steps, "rename", 0) + 1,
    )

    assert not scenario.workspace.wiki_dir.exists()
    outcome = _assert_recovers_to_a_usable_workspace(scenario, new_tree, accepted=True)
    assert outcome == "base"


@pytest.mark.parametrize("operation", ["apply", "discard"])
def test_killed_process_while_deleting_a_finished_entry_is_harmless(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    steps = _steps(tmp_path, monkeypatch, operation)
    retire = _nth(steps, "rename", -1)
    assert len(steps) > retire + 1
    scenario = _scenario(tmp_path / "knowledge")
    prepared = _prepare(scenario)
    new_tree = _tree_bytes(prepared.prospective_wiki)

    # Two steps past the rename that retires the entry, its deletion is under way.
    _kill_before_step(operation, scenario.workspace, prepared.transaction_id, retire + 2)

    assert _private_entries(scenario.workspace, "transactions") == []
    assert len(_private_entries(scenario.workspace, "scratch")) == 1
    outcome = _assert_recovers_to_a_usable_workspace(
        scenario,
        new_tree,
        accepted=operation == "apply",
    )
    assert outcome == ("new" if operation == "apply" else "base")
