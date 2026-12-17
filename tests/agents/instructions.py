# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Read the instructions of an agent the way its model receives them."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

from bundlewalker.agents.common import AgentDependencies


class _InstructionsReceived(Exception):
    """Ends the run: the model has seen what the test asks for."""


async def received_instructions(
    agent: Agent[AgentDependencies, Any],
    dependencies: AgentDependencies,
) -> str:
    """Start a run, return the instructions of its first request and go no further."""
    received: list[str] = []

    def receive(_messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert info.instructions is not None
        received.append(info.instructions)
        raise _InstructionsReceived

    with pytest.raises(_InstructionsReceived):
        await agent.run("Read nothing.", deps=dependencies, model=FunctionModel(receive))
    return received[0]
