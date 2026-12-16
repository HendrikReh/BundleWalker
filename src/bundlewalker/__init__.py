# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("bundlewalker")
except (PackageNotFoundError, OSError):
    __version__ = ""
