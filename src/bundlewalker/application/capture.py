# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Preview text without registering a source or contacting a model."""

import subprocess
import sys
from base64 import b64decode
from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal

from bundlewalker.application.explorer import invalid

_slots = BoundedSemaphore(2)


def preview(kind: Literal["html", "pdf", "url"], data: str) -> str:
    if not _slots.acquire(blocking=False):
        raise invalid("Two previews are running. Try again shortly.")
    try:
        try:
            content = data.encode("ascii") if kind == "url" else b64decode(data, validate=True)
            result = subprocess.run(
                [sys.executable, "-I", str(Path(__file__).with_name("capture_worker.py")), kind],
                input=content,
                env={},
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=True,
            )
            return result.stdout.decode("utf-8")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            message = {
                "url": "Use a direct public HTTPS link to UTF-8 HTML or text. No redirects.",
                "pdf": "Choose an unlocked PDF with selectable text and up to 200 pages.",
                "html": "Choose a UTF-8 HTML file with readable text.",
            }
            raise invalid(
                message[kind] + " Limit input to 3 MB and output to 1,000,000 characters."
            ) from error
    finally:
        _slots.release()
