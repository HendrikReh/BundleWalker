# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Provider-neutral agent boundaries for BundleWalker.

Importing this package, or one of its agents, does not import the model library: that takes
most of a second. ``bundlewalker.agents.runtime`` and ``bundlewalker.agents.tools`` do, and
they are imported where an agent is built or run.
"""

from bundlewalker.agents.common import AgentDependencies, resolve_model

__all__ = ["AgentDependencies", "resolve_model"]
