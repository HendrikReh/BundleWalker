# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""How every agent runner reports a model that cannot be set up or a run that fails."""

from __future__ import annotations

import importlib.util
import traceback
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic_ai.exceptions import (
    ContentFilterError,
    ModelAPIError,
    ModelConnectionError,
    ModelEmptyResponseError,
    ModelHTTPError,
    ModelInvalidResponseError,
    ModelRateLimitError,
    ModelRequestRejectedError,
    ModelRequestTimeout,
    ModelTimeoutError,
    UnexpectedModelBehavior,
    UserError,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from bundlewalker.agents.common import AgentDependencies
from bundlewalker.agents.ingest import run_ingestion_agent
from bundlewalker.agents.query import (
    create_query_agent,
    run_query_agent,
    run_refresh_query_agent,
)
from bundlewalker.agents.runtime import build_agent
from bundlewalker.agents.semantic_lint import run_semantic_lint_agent
from bundlewalker.domain import OkfMetadata
from bundlewalker.errors import (
    AgentConfigurationError,
    AgentFailure,
    AgentRunError,
    ModelSetupProblem,
)
from bundlewalker.okf.derived import regenerate_indexes
from bundlewalker.okf.documents import render_document
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.retrieval import LexicalRetriever
from bundlewalker.workspace import discover_workspace, initialize_workspace, load_raw_source

NOW = datetime(2026, 7, 15, 12, tzinfo=UTC)
SECRET = "source-secret-that-must-not-survive"

type Run = Callable[[Model | str, AgentDependencies, Path], Awaitable[object]]


def _dependencies(tmp_path: Path) -> AgentDependencies:
    workspace = initialize_workspace(tmp_path / "knowledge", occurred_at=NOW)
    for concept_id, metadata, body in (
        (
            "topics/agents",
            OkfMetadata(type="Topic", title="Agents", description="About agents.", timestamp=NOW),
            "# Agents\n\nAgents can use tools.\n",
        ),
        (
            "syntheses/old-answer",
            OkfMetadata(
                type="Synthesis",
                title="Old answer",
                description="Prior synthesis.",
                timestamp=NOW,
            ),
            "# Old answer\n\nEarlier conclusion.\n",
        ),
    ):
        path = workspace.wiki_dir / f"{concept_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_document(metadata, body), encoding="utf-8")
    regenerate_indexes(workspace.wiki_dir)
    repository = OkfRepository(workspace.wiki_dir)
    return AgentDependencies(
        repository=repository,
        retriever=LexicalRetriever(repository),
        conventions="Keep claims concise.",
        root_index=(workspace.wiki_dir / "index.md").read_text(encoding="utf-8"),
    )


async def _ingest(model: Model | str, dependencies: AgentDependencies, tmp_path: Path) -> object:
    input_path = tmp_path / "notes.txt"
    input_path.write_text(f"Evidence: {SECRET}.\n", encoding="utf-8")
    source = load_raw_source(input_path, discover_workspace(dependencies.repository.root))
    return await run_ingestion_agent(model, dependencies, source)


async def _ask(model: Model | str, dependencies: AgentDependencies, _tmp_path: Path) -> object:
    return await run_query_agent(model, dependencies, f"What about {SECRET}?")


async def _refresh(model: Model | str, dependencies: AgentDependencies, _tmp_path: Path) -> object:
    target = dependencies.repository.get("syntheses/old-answer")
    return await run_refresh_query_agent(model, dependencies, f"Revise for {SECRET}.", target)


async def _semantic_lint(
    model: Model | str,
    dependencies: AgentDependencies,
    _tmp_path: Path,
) -> object:
    return await run_semantic_lint_agent(model, dependencies, ())


RUNNERS = [
    pytest.param(_ingest, id="ingest"),
    pytest.param(_ask, id="ask"),
    pytest.param(_refresh, id="refresh"),
    pytest.param(_semantic_lint, id="semantic-lint"),
]


@pytest.fixture(autouse=True)
def no_provider_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("run", RUNNERS)
@pytest.mark.parametrize(
    ("model", "problem", "variable"),
    [
        pytest.param(
            "openai:gpt-4o",
            ModelSetupProblem.MISSING_VARIABLE,
            "OPENAI_API_KEY",
            id="missing-openai-key",
        ),
        pytest.param(
            "anthropic:example-model",
            ModelSetupProblem.MISSING_VARIABLE,
            "ANTHROPIC_API_KEY",
            id="missing-anthropic-key",
        ),
        pytest.param("gpt-4o", ModelSetupProblem.UNKNOWN_MODEL, None, id="no-provider"),
        pytest.param(
            "nonsense:model", ModelSetupProblem.UNKNOWN_MODEL, None, id="unknown-provider"
        ),
    ],
)
async def test_a_model_that_cannot_be_set_up_is_a_configuration_error(
    run: Run,
    model: str,
    problem: ModelSetupProblem,
    variable: str | None,
    tmp_path: Path,
) -> None:
    dependencies = _dependencies(tmp_path)

    with pytest.raises(AgentConfigurationError) as caught:
        await run(model, dependencies, tmp_path)

    error = caught.value
    assert error.problem is problem
    assert error.variable == variable
    assert str(error).startswith(f"agent model {model!r} cannot be used: ")
    assert error.exit_code == 2
    assert error.__cause__ is None
    assert error.__context__ is None
    assert dependencies.read_ids == set()


def test_a_missing_variable_is_named_without_the_library_wording() -> None:
    def factory() -> object:
        raise UserError(
            "Set the `EXAMPLE_API_KEY` environment variable or pass it via "
            "`ExampleProvider(api_key=...)` to use the Example provider."
        )

    with pytest.raises(AgentConfigurationError) as caught:
        build_agent("example:model", factory)

    assert caught.value.problem is ModelSetupProblem.MISSING_VARIABLE
    assert caught.value.variable == "EXAMPLE_API_KEY"
    assert str(caught.value) == (
        "agent model 'example:model' cannot be used: "
        "the EXAMPLE_API_KEY environment variable is not set"
    )


@pytest.mark.parametrize(
    ("model", "variable"),
    [
        ("openai:example-model", "OPENAI_API_KEY"),
        ("anthropic:example-model", "ANTHROPIC_API_KEY"),
        ("google:example-model", "GOOGLE_API_KEY"),
        ("openrouter:example/model", "OPENROUTER_API_KEY"),
    ],
)
def test_the_providers_of_a_plain_installation_can_be_set_up(
    monkeypatch: pytest.MonkeyPatch,
    model: str,
    variable: str,
) -> None:
    """Setting a model up sends nothing, so a made-up key and model name are enough."""
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    monkeypatch.setenv(variable, "a-key-that-is-never-sent")

    agent = create_query_agent(model)

    assert agent.deps_type is AgentDependencies


def test_a_provider_outside_a_plain_installation_names_the_package_to_add(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if importlib.util.find_spec("groq") is not None:
        pytest.skip("the groq package is installed in this environment")
    monkeypatch.setenv("GROQ_API_KEY", "a-key-that-is-never-sent")

    with pytest.raises(AgentConfigurationError) as caught:
        create_query_agent("groq:example-model")

    assert caught.value.problem is ModelSetupProblem.MISSING_PACKAGE
    assert 'pip install "pydantic-ai-slim[groq]"' in str(caught.value)


def test_a_missing_provider_package_keeps_the_install_hint() -> None:
    hint = 'Please install the `groq` package, for example `pip install "pydantic-ai-slim[groq]"`'

    def factory() -> object:
        raise ImportError(hint)

    with pytest.raises(AgentConfigurationError) as caught:
        build_agent("groq:llama", factory)

    assert caught.value.problem is ModelSetupProblem.MISSING_PACKAGE
    assert caught.value.variable is None
    assert str(caught.value) == f"agent model 'groq:llama' cannot be used: {hint}"


@pytest.mark.parametrize(
    "message",
    [
        pytest.param("Set the `lower_case` environment variable.", id="lower-case"),
        pytest.param("Set the `KEY; echo` environment variable.", id="punctuation"),
        pytest.param(f"Set the `{'K' * 65}` environment variable.", id="too-long"),
        pytest.param("The model needs another setting.", id="other"),
    ],
)
def test_a_setup_message_without_a_plain_variable_name_is_kept_as_other(message: str) -> None:
    def factory() -> object:
        raise UserError(message)

    with pytest.raises(AgentConfigurationError) as caught:
        build_agent("example:model", factory)

    assert caught.value.problem is ModelSetupProblem.OTHER
    assert caught.value.variable is None
    assert str(caught.value) == f"agent model 'example:model' cannot be used: {message}"


def test_a_long_setup_message_is_bounded_to_one_line() -> None:
    def factory() -> object:
        raise UserError("first line\n\tsecond   line " + "x" * 5_000)

    with pytest.raises(AgentConfigurationError) as caught:
        build_agent("example:model", factory)

    message = str(caught.value)
    assert "\n" not in message and "\t" not in message
    assert "first line second line" in message
    assert len(message) < 400


def test_an_unexpected_setup_failure_is_reported_by_type_only() -> None:
    def factory() -> object:
        raise RuntimeError(f"client rejected {SECRET}")

    with pytest.raises(AgentConfigurationError) as caught:
        build_agent(TestModel(), factory)

    error = caught.value
    assert error.problem is ModelSetupProblem.OTHER
    assert str(error) == "agent model TestModel cannot be used: set-up failed with RuntimeError"
    assert SECRET not in "".join(traceback.format_exception(error))
    assert error.__cause__ is None
    assert error.__context__ is None


def _http(status_code: int) -> Callable[[], Exception]:
    return lambda: ModelHTTPError(status_code, "provider-model", body={"echo": SECRET})


def _label(failure: Exception) -> str:
    name = type(failure).__name__
    if isinstance(failure, ModelHTTPError):
        return f"{name}, status {failure.status_code}"
    return name


@pytest.mark.parametrize("run", RUNNERS)
@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        pytest.param(_http(401), AgentFailure.CREDENTIALS_REJECTED, id="401"),
        pytest.param(_http(403), AgentFailure.CREDENTIALS_REJECTED, id="403"),
        pytest.param(_http(404), AgentFailure.MODEL_NOT_FOUND, id="404"),
        pytest.param(_http(429), AgentFailure.RATE_LIMITED, id="429"),
        pytest.param(_http(400), AgentFailure.REQUEST_REJECTED, id="400"),
        pytest.param(_http(413), AgentFailure.REQUEST_REJECTED, id="413"),
        pytest.param(_http(500), AgentFailure.PROVIDER_FAILED, id="500"),
        pytest.param(_http(529), AgentFailure.PROVIDER_FAILED, id="529"),
        pytest.param(
            lambda: ModelHTTPError.for_category(
                ModelRateLimitError,
                status_code=429,
                model_name="provider-model",
                body={"echo": SECRET},
            ),
            AgentFailure.RATE_LIMITED,
            id="429-with-its-category",
        ),
        pytest.param(
            lambda: ModelRequestRejectedError("provider-model", f"never sent: {SECRET}"),
            AgentFailure.REQUEST_REJECTED,
            id="refused-before-it-is-sent",
        ),
        pytest.param(
            lambda: ModelConnectionError("provider-model", f"Connection error for {SECRET}"),
            AgentFailure.PROVIDER_UNREACHABLE,
            id="connection",
        ),
        pytest.param(
            lambda: ModelTimeoutError("provider-model", f"Timed out with {SECRET}"),
            AgentFailure.PROVIDER_UNREACHABLE,
            id="one-attempt-timed-out",
        ),
        pytest.param(
            lambda: ModelRequestTimeout("provider-model", 30.0),
            AgentFailure.PROVIDER_UNREACHABLE,
            id="all-attempts-timed-out",
        ),
        pytest.param(
            lambda: TimeoutError(SECRET),
            AgentFailure.PROVIDER_UNREACHABLE,
            id="timeout",
        ),
        pytest.param(
            lambda: ConnectionResetError(SECRET),
            AgentFailure.PROVIDER_UNREACHABLE,
            id="reset",
        ),
        pytest.param(
            lambda: UnexpectedModelBehavior(f"bad output {SECRET}", body=SECRET),
            AgentFailure.OUTPUT_REJECTED,
            id="unexpected-behavior",
        ),
        pytest.param(
            lambda: ContentFilterError(f"filtered {SECRET}"),
            AgentFailure.OUTPUT_REJECTED,
            id="content-filter",
        ),
        pytest.param(
            lambda: ModelEmptyResponseError("provider-model", f"no choices {SECRET}", body=SECRET),
            AgentFailure.OUTPUT_REJECTED,
            id="empty-response",
        ),
        pytest.param(
            lambda: ModelInvalidResponseError("provider-model", f"no id {SECRET}", body=SECRET),
            AgentFailure.OUTPUT_REJECTED,
            id="invalid-response",
        ),
        pytest.param(
            lambda: ModelAPIError("provider-model", f"not JSON: {SECRET}"),
            AgentFailure.PROVIDER_FAILED,
            id="undecodable-response",
        ),
        pytest.param(lambda: RuntimeError(SECRET), AgentFailure.UNKNOWN, id="unknown"),
    ],
)
async def test_a_failed_run_keeps_its_kind_and_nothing_else(
    run: Run,
    failure: Callable[[], Exception],
    reason: AgentFailure,
    tmp_path: Path,
) -> None:
    dependencies = _dependencies(tmp_path)

    def fail(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        raise failure()

    with pytest.raises(AgentRunError) as caught:
        await run(FunctionModel(fail), dependencies, tmp_path)

    error = caught.value
    assert error.reason is reason
    assert str(error).endswith(f"({_label(failure())})")
    assert error.__cause__ is None
    assert error.__context__ is None
    formatted = "".join(traceback.format_exception(error))
    assert SECRET not in formatted
    assert "provider-model" not in formatted


@pytest.mark.parametrize("run", RUNNERS)
async def test_a_run_the_agent_library_refuses_is_a_configuration_error(
    run: Run,
    tmp_path: Path,
) -> None:
    dependencies = _dependencies(tmp_path)

    def fail(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        raise UserError(f"Tool output is not supported by this model: {SECRET}")

    with pytest.raises(AgentConfigurationError) as caught:
        await run(FunctionModel(fail), dependencies, tmp_path)

    error = caught.value
    assert error.problem is ModelSetupProblem.OTHER
    assert str(error) == (
        "agent model FunctionModel cannot be used: the agent library refused the run"
    )
    assert SECRET not in "".join(traceback.format_exception(error))
    assert error.__cause__ is None
    assert error.__context__ is None


@pytest.mark.parametrize("run", RUNNERS)
async def test_made_up_output_from_the_offline_test_model_is_rejected_output(
    run: Run,
    tmp_path: Path,
) -> None:
    dependencies = _dependencies(tmp_path)

    with pytest.raises(AgentRunError) as caught:
        await run(TestModel(), dependencies, tmp_path)

    assert caught.value.reason is AgentFailure.OUTPUT_REJECTED
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None


def test_a_run_error_without_a_stated_reason_is_of_unknown_kind() -> None:
    assert AgentRunError("could not produce an answer").reason is AgentFailure.UNKNOWN


async def test_a_status_code_that_is_not_a_number_is_not_trusted(tmp_path: Path) -> None:
    dependencies = _dependencies(tmp_path)

    def fail(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        failure = ModelHTTPError(500, "provider-model")
        failure.status_code = SECRET  # type: ignore[assignment]
        raise failure

    with pytest.raises(AgentRunError) as caught:
        await _ask(FunctionModel(fail), dependencies, tmp_path)

    assert caught.value.reason is AgentFailure.REQUEST_REJECTED
    assert str(caught.value) == (
        "query agent could not produce an answer (ModelHTTPError, status 0)"
    )
