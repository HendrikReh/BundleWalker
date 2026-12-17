# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Native folder selection for the local workspace manager."""

import asyncio
import os
import shutil
import sys
from contextlib import suppress
from pathlib import Path

from bundlewalker.application import ApplicationError, ApplicationErrorCode

_MAC_PICKER = """try
    return POSIX path of (choose folder with prompt "Choose a BundleWalker workspace folder")
on error number -128
    return ""
end try"""


def _unavailable() -> ApplicationError:
    return ApplicationError(
        ApplicationErrorCode.CONFIGURATION_ERROR,
        "Cannot open the folder picker. Enter the full workspace path instead.",
    )


def _dialog_command() -> tuple[str, ...]:
    if sys.platform == "darwin":
        return ("/usr/bin/osascript", "-e", _MAC_PICKER)
    if sys.platform == "linux" and (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        title = "Choose a BundleWalker workspace folder"
        if zenity := shutil.which("zenity", path=os.defpath):
            return (zenity, "--file-selection", "--directory", "--title", title)
        if kdialog := shutil.which("kdialog", path=os.defpath):
            return (kdialog, "--title", title, "--getexistingdirectory")
    raise _unavailable()


async def choose_workspace_directory() -> str | None:
    """Return one selected path or None on cancel. Never accept browser-supplied arguments."""
    command = _dialog_command()
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(120):
                output, _ = await process.communicate()
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        selection = output.decode("utf-8").removesuffix("\n")
    except (OSError, UnicodeError):
        raise _unavailable() from None

    # AppleScript handles its cancellation explicitly. Both Linux dialogs exit with 1.
    if process.returncode == 1 and sys.platform == "linux" and not selection:
        return None
    if process.returncode != 0:
        raise _unavailable()
    if not selection and sys.platform == "darwin":
        return None
    if not selection.startswith("/") or not selection.isprintable() or len(selection) > 4096:
        raise _unavailable()
    return str(Path(selection))
