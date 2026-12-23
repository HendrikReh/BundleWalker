# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Write the commit that a package is built from into the package.

A wheel that is built from a source distribution finds the file in there and needs no Git.
"""

import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CommitHook(BuildHookInterface):
    _directory: TemporaryDirectory[str] | None = None

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            return
        package = Path("src", "bundlewalker")
        build = runpy.run_path(str(Path(self.root, package, "build.py")))
        commit = build["describe_checkout"](Path(self.root))
        if commit is None:
            return
        name = build["COMMIT_FILE"]
        self._directory = TemporaryDirectory(prefix="bundlewalker-build-")
        record = Path(self._directory.name, name)
        record.write_text(f"{commit}\n", encoding="ascii")
        target = package if self.target_name == "sdist" else Path("bundlewalker")
        build_data["force_include"][str(record)] = (target / name).as_posix()

    def finalize(self, version: str, build_data: dict[str, Any], artifact_path: str) -> None:
        if self._directory is not None:
            self._directory.cleanup()
