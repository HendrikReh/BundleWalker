# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, NoReturn

import typer
from typer.core import TyperGroup

from bundlewalker import __version__
from bundlewalker.application import (
    AnswerResult,
    ApplicationDependencies,
    ApplicationError,
    ApplicationErrorCode,
    DiagnosticsApplication,
    EvidenceResult,
    LifecycleApplication,
    ReviewResult,
    WorkspaceApplication,
    audit,
    capture_usage,
)
from bundlewalker.application.administration import (
    Workspace,
    discover_workspace,
    initialize_workspace,
)
from bundlewalker.application.bookmarks import WorkspaceManager
from bundlewalker.conventions import ConventionsStyle
from bundlewalker.coordination import blocking_work_on_this_thread
from bundlewalker.errors import BundleWalkerError, UsageError
from bundlewalker.interfaces.doctor import (
    SupportReportTargetError,
    SupportReportWriteError,
    render_diagnostic_lines,
    write_support_report,
)
from bundlewalker.logs import DEBUG_VARIABLE, debug_requested, enable_debug_log

_LOGGER = logging.getLogger(__name__)


class _Commands(TyperGroup):
    """The commands, with an error message where the file system refuses something.

    A missing permission, a full disk or a drive that was pulled out is nothing that a
    traceback explains. ``--debug`` shows it all the same.
    """

    def invoke(self, ctx: Any) -> Any:
        try:
            return super().invoke(ctx)
        except (ConnectionError, TimeoutError):
            raise
        except OSError as exc:
            _LOGGER.debug("%s: %s", type(exc).__name__, exc, exc_info=exc)
            typer.echo("Error: a file or folder could not be read or written", err=True)
            typer.echo(f"Detail: {exc}", err=True)
            raise typer.Exit(code=1) from exc


app = typer.Typer(
    cls=_Commands,
    add_completion=False,
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
review_app = typer.Typer(no_args_is_help=True)
workspace_app = typer.Typer(no_args_is_help=True)
audit_app = typer.Typer(no_args_is_help=True)
app.add_typer(audit_app, name="audit")
app.add_typer(review_app, name="review")
app.add_typer(workspace_app, name="workspace")


def _print_version(requested: bool) -> None:
    if requested:
        typer.echo(f"bundlewalker {__version__}")
        raise typer.Exit


@app.callback()
def main(
    context: typer.Context,
    _version: bool = typer.Option(
        False,
        "--version",
        callback=_print_version,
        is_eager=True,
        help="Print the version and exit.",
    ),
    debug: bool = typer.Option(
        False,
        "--debug",
        help=(
            "Print diagnostic details and tracebacks to standard error. "
            f"Setting {DEBUG_VARIABLE}=1 does the same."
        ),
    ),
) -> None:
    """Build and maintain a local, review-first OKF knowledge workspace."""
    if debug or debug_requested(os.environ):
        enable_debug_log()
    if context.invoked_subcommand in {None, "doctor", "init", "workspace", "audit"}:
        return
    try:
        context.obj = discover_workspace()
    except BundleWalkerError as exc:
        context.obj = exc


@audit_app.command("show")
def audit_show() -> None:
    """Show retained local events. Set BUNDLEWALKER_AUDIT=1 to enable future recording."""
    try:
        for event in audit.history():
            typer.echo(event.model_dump_json())
    except (OSError, ValueError, RuntimeError) as error:
        raise typer.BadParameter("Cannot read private audit history.") from error


@audit_app.command("clear")
def audit_clear() -> None:
    """Delete local operational history for this owner across workspaces."""
    try:
        audit.clear()
    except (OSError, ValueError, RuntimeError) as error:
        raise typer.BadParameter("Cannot clear private audit history.") from error
    typer.echo("Local audit history cleared.")


@app.command("init")
def init_command(
    path: Path,
    conventions_style: ConventionsStyle = typer.Option(  # noqa: B008
        ConventionsStyle.DEFAULT,
        "--conventions-style",
        help=(
            "Initial conventions template. Styles: default, personal-workbook, "
            "agent-context, software-agent, research-agent."
        ),
    ),
) -> None:
    """Create a BundleWalker workspace at PATH."""
    try:
        workspace = initialize_workspace(path, conventions_style=conventions_style)
    except BundleWalkerError as exc:
        _exit_for_error(exc)
    typer.echo(f"Initialized BundleWalker workspace at {workspace.root}")


@app.command("doctor")
def doctor_command(
    path: Path | None = typer.Argument(None),  # noqa: B008
    report: Path | None = typer.Option(  # noqa: B008
        None,
        "--report",
        metavar="REPORT.json",
    ),
) -> None:
    """Diagnose local BundleWalker health without repairing workspace state."""
    application = DiagnosticsApplication()
    try:
        result = application.run(path)
    except ApplicationError as exc:
        _exit_for_application_error(exc)
    for line in render_diagnostic_lines(result):
        typer.echo(line)
    if report is not None:
        try:
            support_report = application.support_report(result)
        except ApplicationError as exc:
            _exit_for_application_error(exc)
        try:
            write_support_report(support_report, report)
        except SupportReportTargetError:
            typer.echo(
                "Error: support report target must be a new file",
                err=True,
            )
            raise typer.Exit(code=2) from None
        except SupportReportWriteError:
            typer.echo("Error: support report could not be written", err=True)
            raise typer.Exit(code=1) from None
        typer.echo("Support report written.")
    if result.counts.failures > 0:
        raise typer.Exit(code=1)


@workspace_app.command("add")
def workspace_add(
    path: Path,
    name: str | None = typer.Option(
        None, "--name", help="Display name, defaulting to the folder name."
    ),
    favorite: bool = typer.Option(False, "--favorite", help="Pin this workspace in Favorites."),
) -> None:
    """Bookmark an existing workspace directory."""
    try:
        item = WorkspaceManager().add(path, name, favorite)
    except ApplicationError as error:
        _exit_for_application_error(error)
    typer.echo(f"Saved {item.name} at {item.path}")


@workspace_app.command("list")
def workspace_list() -> None:
    """List local workspace bookmarks and their availability."""
    try:
        entries = WorkspaceManager().entries()
    except ApplicationError as error:
        _exit_for_application_error(error)
    if not entries:
        typer.echo("No workspaces yet. Use bundlewalker workspace add PATH.")
    for item in entries:
        favorite = " [favorite]" if item.favorite else ""
        missing = "" if item.available else " [unavailable]"
        recent = "" if item.saved else " [recent]"
        typer.echo(f"{item.name}{favorite}{recent}{missing}\t{item.path}")


@workspace_app.command("remove")
def workspace_remove(name: str) -> None:
    """Forget a workspace without deleting files."""
    manager = WorkspaceManager()
    try:
        entry = manager.named(name)
        manager.remove(entry.id)
    except ApplicationError as error:
        _exit_for_application_error(error)
    typer.echo(f"Removed {entry.name} from the workspace list.")


@workspace_app.command("open")
def workspace_open(
    name: str,
    no_browser: bool = typer.Option(
        False, "--no-browser", help="Print the private launch URL without opening a browser."
    ),
) -> None:
    """Launch a bookmarked workspace in the local web cockpit."""
    from bundlewalker.interfaces.web.server import run_web

    try:
        workspace = WorkspaceManager().named(name).workspace()
    except ApplicationError as error:
        _exit_for_application_error(error)
    run_web(workspace, no_browser=no_browser)


@workspace_app.command("status")
def workspace_status(path: Path | None = typer.Argument(None)) -> None:  # noqa: B008
    try:
        result = LifecycleApplication().status(path)
    except ApplicationError as exc:
        _exit_for_application_error(exc)
    typer.echo(f"BundleWalker version: {result.installed_version}")
    typer.echo(f"Workspace: {result.workspace_path}")
    typer.echo(f"Workspace format: {result.workspace_format}")
    typer.echo(f"Compatibility: {result.compatibility}")
    typer.echo(f"Readable: {'yes' if result.readable else 'no'}")
    typer.echo(f"Writable: {'yes' if result.writable else 'no'}")
    typer.echo(f"Upgrade available: {'yes' if result.upgrade_available else 'no'}")


@workspace_app.command("backup")
def workspace_backup(
    output: Path,
    workspace_path: Path | None = typer.Option(None, "--workspace"),  # noqa: B008
) -> None:
    try:
        result = LifecycleApplication().backup(output, workspace_path)
    except ApplicationError as exc:
        _exit_for_application_error(exc)
    typer.echo(f"Backup: {result.archive_path}")
    typer.echo(f"SHA-256: {result.archive_sha256}")
    typer.echo(f"Workspace format: {result.workspace_format}")
    typer.echo(f"Files: {result.file_count}")
    typer.echo(f"Bytes: {result.byte_count}")


@workspace_app.command("restore")
def workspace_restore(archive: Path, target: Path) -> None:
    try:
        result = LifecycleApplication().restore(archive, target)
    except ApplicationError as exc:
        _exit_for_application_error(exc)
    typer.echo(f"Restored workspace: {result.target_path}")
    typer.echo(f"SHA-256: {result.archive_sha256}")
    typer.echo(f"Workspace format: {result.workspace_format}")
    typer.echo(f"Files: {result.file_count}")
    typer.echo(f"Bytes: {result.byte_count}")


@workspace_app.command("repair")
def workspace_repair(path: Path | None = typer.Argument(None)) -> None:  # noqa: B008
    """Set aside transaction state that recovery cannot handle; deletes nothing."""
    try:
        result = LifecycleApplication().repair(path)
    except ApplicationError as exc:
        _exit_for_application_error(exc, suggest_repair=False)
    if result.status == "clean":
        typer.echo("Transaction storage needs no repair.")
        return
    if result.restored_wiki:
        typer.echo("Put back the wiki directory that an interrupted commit had moved aside.")
    for entry in result.quarantined:
        typer.echo(f"Set aside: {entry.name}")
        typer.echo(f"  Reason: {entry.reason}")
        typer.echo(f"  Kept at: {entry.quarantine_path}")
    typer.echo("Nothing was deleted. Run `bundlewalker lint` to check the workspace.")


@workspace_app.command("upgrade")
def workspace_upgrade(
    path: Path | None = typer.Argument(None),  # noqa: B008
    backup_dir: Path | None = typer.Option(None, "--backup-dir"),  # noqa: B008
) -> None:
    try:
        result = LifecycleApplication().upgrade(path, backup_dir=backup_dir)
    except ApplicationError as exc:
        _exit_for_application_error(exc)
    if result.status == "current":
        typer.echo(f"Workspace format {result.target_version} is already current.")
        return
    typer.echo(f"Upgraded workspace: {result.workspace_path}")
    if result.backup is not None:
        typer.echo(f"Pre-upgrade backup: {result.backup.archive_path}")
        typer.echo(f"SHA-256: {result.backup.archive_sha256}")


@app.command("ingest")
def ingest_command(
    context: typer.Context,
    file: Path,
    model: str | None = typer.Option(None, "--model"),
) -> None:
    """Propose and review knowledge changes from one Markdown or text source."""
    application = WorkspaceApplication(current_workspace(context))
    try:
        outcome = _run(
            application.prepare_file_ingestion(
                file,
                explicit_model=model,
            )
        )
    except ApplicationError as exc:
        _exit_for_application_error(exc)

    if outcome.status == "duplicate":
        typer.echo("Source already ingested; no changes applied.")
        return
    if outcome.review is None:
        raise RuntimeError("pending ingestion returned without a review")
    _review_changes(application, outcome.review)


@app.command("ask")
def ask_command(
    context: typer.Context,
    question: str,
    model: str | None = typer.Option(None, "--model"),
    save: bool = typer.Option(False, "--save"),
    current_only: bool = typer.Option(
        False,
        "--current-only",
        help="Use stable concepts with current evidence and follow replacements in search.",
    ),
    show_evidence: bool = typer.Option(
        False, "--show-evidence", help="Show verification and freshness for cited concepts."
    ),
    refresh: str | None = typer.Option(None, "--refresh", metavar="SYNTHESIS_ID"),
) -> None:
    """Answer a cited question, save it, or review an in-place Synthesis refresh."""
    if save and refresh is not None:
        _exit_for_error(UsageError("--save and --refresh are mutually exclusive"))

    snapshots: list[EvidenceResult] = []
    application = WorkspaceApplication(
        current_workspace(context),
        ApplicationDependencies(answer_evidence=snapshots.append if show_evidence else None),
    )

    def display(result: AnswerResult) -> None:
        typer.echo(result.markdown)
        if show_evidence and result.answer.citations:
            citations = result.answer.citations
            (evidence,) = snapshots
            by_id = {item.concept_id: item for item in evidence.items}
            typer.echo("\n## Evidence")
            for c in citations:
                item = by_id[c.concept_id]
                typer.echo(
                    f"[{c.number}] {item.trust}, {item.status}, "
                    f"{item.freshness}, {item.computation}, support {item.support}, "
                    f"current {item.current_reason or 'yes'}, "
                    f"trusted {item.trusted_reason or 'yes'}"
                    + (" via " + " -> ".join(item.failure_path) if item.failure_path else "")
                    + (" (" + ", ".join(item.warnings) + ")" if item.warnings else "")
                    + f", revision {item.digest}, checked at {item.as_of}"
                )

    try:
        if refresh is not None:
            outcome = _run(
                application.prepare_refresh(
                    question,
                    refresh,
                    current_only=current_only,
                    explicit_model=model,
                )
            )
            display(outcome.answer)
            if outcome.status == "current":
                typer.echo("Synthesis is already current; no changes applied.")
                return
            if outcome.review is None:
                raise RuntimeError("pending refresh returned without a review")
            review = outcome.review
        elif save:
            outcome = _run(
                application.prepare_synthesis(
                    question,
                    current_only=current_only,
                    explicit_model=model,
                )
            )
            display(outcome.answer)
            review = outcome.review
        else:
            answer = _run(
                application.ask(question, current_only=current_only, explicit_model=model)
            )
            display(answer)
            return
    except ApplicationError as exc:
        _exit_for_application_error(exc)

    _review_changes(application, review)


@app.command("lint")
def lint_command(
    context: typer.Context,
    semantic: bool = typer.Option(False, "--semantic"),
    okf: bool = typer.Option(
        False, "--okf", help="Check OKF conformance without workspace authoring rules."
    ),
    model: str | None = typer.Option(None, "--model"),
) -> None:
    """Check deterministic wiki health and optionally add semantic advisories."""
    application = WorkspaceApplication(current_workspace(context))
    try:
        if okf and semantic:
            raise typer.BadParameter("--okf and --semantic are mutually exclusive")
        if okf:
            result = _run(application.lint(semantic=False, explicit_model=model, profile="okf"))
        else:
            result = _run(application.lint(semantic=semantic, explicit_model=model))
    except ApplicationError as exc:
        _exit_for_application_error(exc)

    if not result.findings:
        typer.echo("No lint findings.")
    for finding in result.findings:
        location = f" {finding.path}:" if finding.path is not None else ":"
        typer.echo(
            f"{finding.severity.value.upper()} {finding.code} "
            f"[{finding.origin.value}]{location} {finding.message}"
        )
    if result.deterministic_has_errors:
        raise typer.Exit(code=1)


@review_app.command("show")
def review_show(context: typer.Context) -> None:
    application = WorkspaceApplication(current_workspace(context))
    try:
        review = _run(application.get_pending_review())
    except ApplicationError as exc:
        _exit_for_application_error(exc)
    if review is None:
        typer.echo("No pending review.")
        return
    _render_review(review)


@review_app.command("apply")
def review_apply(context: typer.Context, review_id: str) -> None:
    application = WorkspaceApplication(current_workspace(context))
    try:
        _run(application.apply_review(review_id))
    except ApplicationError as exc:
        _exit_for_application_error(exc)
    typer.echo("Changes applied.")


@review_app.command("discard")
def review_discard(context: typer.Context, review_id: str) -> None:
    application = WorkspaceApplication(current_workspace(context))
    try:
        _run(application.discard_review(review_id))
    except ApplicationError as exc:
        _exit_for_application_error(exc)
    typer.echo("No changes applied.")


def _render_review(review: ReviewResult, *, include_id: bool = True) -> None:
    if include_id:
        typer.echo(f"Review ID: {review.review_id}")
    typer.echo(f"Recorded kind: {review.kind}")
    typer.echo(f"Status: {review.status}")
    typer.echo(f"Summary: {review.summary}")
    typer.echo(review.diff, nl=not review.diff.endswith("\n"))


def _review_changes(application: WorkspaceApplication, review: ReviewResult) -> None:
    """Display, confirm, and resolve a persisted review."""
    _render_review(review, include_id=False)
    try:
        try:
            accepted = confirm_changes()
        except typer.Exit:
            _run(application.discard_review(review.review_id))
            raise
        if not accepted:
            _run(application.discard_review(review.review_id))
            typer.echo("No changes applied.")
            return
        _run(application.apply_review(review.review_id))
    except ApplicationError as exc:
        _exit_for_application_error(exc)
    typer.echo("Changes applied.")


def _run[ResultT](use_case: Coroutine[Any, Any, ResultT]) -> ResultT:
    """Run one use case to its end on this thread, so that Ctrl-C reaches its work."""
    with blocking_work_on_this_thread(), capture_usage() as usage:
        try:
            return asyncio.run(use_case)
        finally:
            if usage and os.environ.get("BUNDLEWALKER_USAGE") == "1":
                typer.echo(
                    "Model usage " + ", ".join(f"{k}={v}" for k, v in usage.items()), err=True
                )


def current_workspace(context: typer.Context) -> Workspace:
    """Return the workspace discovered by the application callback."""
    workspace = context.obj
    if isinstance(workspace, BundleWalkerError):
        _exit_for_error(workspace)
    if not isinstance(workspace, Workspace):
        raise RuntimeError("workspace was not discovered")
    return workspace


def confirm_changes(prompt: str = "Apply these changes?") -> bool:
    """Confirm a reviewed proposal, treating interruption as an unchanged outcome."""
    try:
        return typer.confirm(prompt)
    except (KeyboardInterrupt, typer.Abort):
        typer.echo("No changes applied.")
        raise typer.Exit(code=0) from None


def _exit_for_application_error(
    error: ApplicationError,
    *,
    suggest_repair: bool = True,
) -> NoReturn:
    typer.echo(f"Error: {error.safe_message}", err=True)
    if error.detail is not None:
        typer.echo(f"Detail: {error.detail}", err=True)
    if error.code is ApplicationErrorCode.REVIEW_PENDING and error.review_id is not None:
        typer.echo(f"Pending review: {error.review_id}", err=True)
        typer.echo("Resolve it with one of:", err=True)
        typer.echo("  bundlewalker review show", err=True)
        typer.echo(f"  bundlewalker review apply {error.review_id}", err=True)
        typer.echo(f"  bundlewalker review discard {error.review_id}", err=True)
    if suggest_repair and error.code is ApplicationErrorCode.TRANSACTION_FAILED:
        typer.echo("If this keeps happening:", err=True)
        typer.echo("  bundlewalker doctor            reports the transaction state", err=True)
        typer.echo(
            "  bundlewalker workspace repair  sets unrecoverable state aside; deletes nothing",
            err=True,
        )
    if (
        error.code is ApplicationErrorCode.MIGRATION_FAILED
        and error.backup_archive_path is not None
    ):
        typer.echo(f"Verified pre-upgrade backup: {error.backup_archive_path}", err=True)
        if error.backup_archive_sha256 is not None:
            typer.echo(f"SHA-256: {error.backup_archive_sha256}", err=True)
    usage_codes = {
        ApplicationErrorCode.INVALID_INPUT,
        ApplicationErrorCode.CONFIGURATION_ERROR,
        ApplicationErrorCode.WORKSPACE_INCOMPATIBLE,
        ApplicationErrorCode.RESTORE_TARGET_INVALID,
        ApplicationErrorCode.MIGRATION_UNAVAILABLE,
    }
    raise typer.Exit(code=2 if error.code in usage_codes else 1)


def _exit_for_error(error: BundleWalkerError) -> NoReturn:
    _LOGGER.debug("%s: %s", type(error).__name__, error, exc_info=error)
    typer.echo(f"Error: {error}", err=True)
    raise typer.Exit(code=error.exit_code)
