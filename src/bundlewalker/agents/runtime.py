# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Building an agent and running it.

This module and ``bundlewalker.agents.tools`` are the only ones that import the model library.
Importing it takes most of a second, far longer than everything else that a command imports.
So nothing imports either of them where a program starts: the functions that build or run an
agent import them when they are called, and a command that runs no model never pays for it.
``tests/test_startup.py`` holds that line.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import cast

from pydantic_ai import Agent, ModelRetry, RunContext, ToolOutput
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelConnectionError,
    ModelHTTPError,
    ModelRequestRejectedError,
    ModelRequestTimeout,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
    UserError,
)
from pydantic_ai.messages import ModelMessagesTypeAdapter, ModelResponse, ToolCallPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.usage import RunUsage, UsageLimits

from bundlewalker.agents.budget import exhausted, report_usage
from bundlewalker.agents.common import AgentDependencies, AgentModel
from bundlewalker.agents.tools import read_tools
from bundlewalker.errors import (
    AgentConfigurationError,
    AgentFailure,
    AgentRunError,
    BundleWalkerError,
    ModelSetupProblem,
)

_MISSING_VARIABLE = re.compile(r"Set the `([A-Z][A-Z0-9_]{0,63})` environment variable")
_MAX_SETUP_HINT_CHARACTERS = 240
_MAX_MODEL_LABEL_CHARACTERS = 80


def create_agent[OutputT](
    model: AgentModel,
    output_type: type[OutputT],
    instructions: str,
) -> Agent[AgentDependencies, OutputT]:
    """Create an agent that reads the wiki through the read-only tools and returns one output.

    Every model hands in the output by calling a tool. The model library would ask some models
    for JSON text instead, and a text that comes together with the call of a reading tool does
    not end a run: the model would be asked again and again, up to the library's limit.
    """
    return build_agent(
        model,
        lambda: Agent[AgentDependencies, OutputT](
            model,
            deps_type=AgentDependencies,
            output_type=ToolOutput(output_type),
            tools=read_tools,
            retries=2,
            instructions=instructions,
        ),
    )


def retry_with(message: str) -> ModelRetry:
    """Return what a validator raises to hand the model its mistake and one more attempt."""
    return ModelRetry(message)


def build_agent[AgentT](model: object, factory: Callable[[], AgentT]) -> AgentT:
    """Build an agent and report a model that cannot be set up as a configuration problem.

    Setting a model up reads local configuration and sends nothing, so the agent library's
    own hint is kept for local display: it names the missing variable or package. A failure
    the library does not explain is reported by its type alone.
    """
    try:
        return factory()
    except UserError as exc:
        error = _setup_error(model, exc.message)
    except ImportError as exc:
        error = AgentConfigurationError(
            _cannot_use(model, _one_line(exc.msg or "") or "a provider package is missing"),
            problem=ModelSetupProblem.MISSING_PACKAGE,
        )
    except Exception as exc:  # noqa: BLE001 - a provider package may raise anything
        if isinstance(exc, ValueError) and str(exc).startswith("Unknown provider"):
            error = AgentConfigurationError(
                _cannot_use(model, "the provider is not known"),
                problem=ModelSetupProblem.UNKNOWN_MODEL,
            )
        else:
            error = AgentConfigurationError(
                _cannot_use(model, f"set-up failed with {type(exc).__name__}")
            )
    raise error


class _Budget(AbstractCapability[AgentDependencies]):
    """Charge the full history on every attempt, including tool and retry messages."""

    requests: int = 0
    tools: int = 0
    context_bytes: int = 0

    async def prepare_model_request(
        self, ctx: RunContext[AgentDependencies], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        limits = ctx.deps.limits
        size = len(ModelMessagesTypeAdapter.dump_json(request_context.messages))
        if (
            self.requests >= limits.requests
            or size > limits.request_bytes
            or self.context_bytes + size > limits.context_bytes
        ):
            raise exhausted()
        self.requests += 1
        self.context_bytes += size
        return request_context

    async def after_model_request(
        self,
        ctx: RunContext[AgentDependencies],
        *,
        request_context: ModelRequestContext,
        response: ModelResponse,
    ) -> ModelResponse:
        # Charge the entire batch before executing any parallel calls.
        batch = sum(isinstance(part, ToolCallPart) for part in response.parts)
        if self.tools + batch > ctx.deps.limits.tools:
            raise exhausted()
        self.tools += batch
        return response


async def run_agent[OutputT](
    agent: Agent[AgentDependencies, OutputT],
    prompt: str,
    dependencies: AgentDependencies,
    *,
    model: object,
    failure: str,
) -> OutputT:
    """Run an agent once and return its output.

    A failed run keeps its kind, the name of the exception type and nothing else. A provider
    error can quote the prompt, which holds the user's documents, so neither its text nor its
    traceback may leave this function: the replacement is raised after the handler has ended,
    without cause or context.
    """
    error: BundleWalkerError
    usage = RunUsage()
    budget = _Budget()
    limits = dependencies.limits
    deadline = asyncio.timeout(limits.seconds)
    try:
        async with deadline:
            result = await agent.run(
                prompt,
                deps=dependencies,
                usage=usage,
                capabilities=[budget],
                usage_limits=UsageLimits(
                    request_limit=limits.requests, tool_calls_limit=limits.tools
                ),
            )
    except UsageLimitExceeded:
        error = exhausted()
    except UserError:
        error = AgentConfigurationError(_cannot_use(model, "the agent library refused the run"))
    except Exception as exc:  # noqa: BLE001 - a provider package may raise anything
        if deadline.expired() or (
            isinstance(exc, AgentRunError) and exc.reason == AgentFailure.BUDGET_EXHAUSTED
        ):
            error = exhausted()
        else:
            error = AgentRunError(f"{failure} ({_failure_label(exc)})", reason=_failure_kind(exc))
    else:
        if not deadline.expired():
            return result.output
        error = exhausted()
    finally:
        report_usage(
            requests=budget.requests,
            tools=budget.tools,
            context_bytes=budget.context_bytes,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            unmeasured_requests=usage.unmeasured_requests,
        )
    raise error


def _setup_error(model: object, hint: str) -> AgentConfigurationError:
    variable = _MISSING_VARIABLE.search(hint)
    if variable is not None:
        name = variable.group(1)
        return AgentConfigurationError(
            _cannot_use(model, f"the {name} environment variable is not set"),
            problem=ModelSetupProblem.MISSING_VARIABLE,
            variable=name,
        )
    if hint.startswith("Unknown model"):
        return AgentConfigurationError(
            _cannot_use(model, "the model name is not known"),
            problem=ModelSetupProblem.UNKNOWN_MODEL,
        )
    return AgentConfigurationError(
        _cannot_use(model, _one_line(hint) or "the agent library gave no reason")
    )


def _cannot_use(model: object, problem: str) -> str:
    label = (
        repr(model[:_MAX_MODEL_LABEL_CHARACTERS])
        if isinstance(model, str)
        else type(model).__name__
    )
    return f"agent model {label} cannot be used: {problem}"


def _one_line(text: str) -> str:
    line = " ".join(text.split())
    if len(line) <= _MAX_SETUP_HINT_CHARACTERS:
        return line
    return line[: _MAX_SETUP_HINT_CHARACTERS - 1] + "…"


def _status_code(error: ModelHTTPError) -> int:
    """Return the status code, or 0 if the provider library did not supply a number."""
    status = cast(object, error.status_code)
    return status if isinstance(status, int) else 0


def _failure_label(error: Exception) -> str:
    """Name a failed run by its exception type, and by its status code if it has one."""
    name = type(error).__name__
    if isinstance(error, ModelHTTPError):
        return f"{name}, status {_status_code(error)}"
    return name


def _failure_kind(error: Exception) -> AgentFailure:
    """Classify a failed run by exception type and status code only.

    Every error of a provider is a ``ModelAPIError``, also an answer that came but cannot be
    used and a request that the library knows to be hopeless and never sends. So what is left
    for the general type at the end is an error the library cannot place any better.
    """
    if isinstance(error, AgentRunError) and error.reason == AgentFailure.EVIDENCE_CHANGED:
        return AgentFailure.EVIDENCE_CHANGED
    if isinstance(error, ModelHTTPError):
        status = _status_code(error)
        if status in {401, 403}:
            return AgentFailure.CREDENTIALS_REJECTED
        if status == 404:
            return AgentFailure.MODEL_NOT_FOUND
        if status == 429:
            return AgentFailure.RATE_LIMITED
        if status >= 500:
            return AgentFailure.PROVIDER_FAILED
        return AgentFailure.REQUEST_REJECTED
    if isinstance(error, UnexpectedModelBehavior):
        return AgentFailure.OUTPUT_REJECTED
    if isinstance(error, ModelRequestRejectedError):
        return AgentFailure.REQUEST_REJECTED
    if isinstance(
        error,
        (ModelConnectionError, ModelRequestTimeout, TimeoutError, ConnectionError),
    ):
        return AgentFailure.PROVIDER_UNREACHABLE
    if isinstance(error, ModelAPIError):
        return AgentFailure.PROVIDER_FAILED
    return AgentFailure.UNKNOWN
