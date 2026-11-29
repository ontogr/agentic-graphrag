"""Fixtures for live LLM integration tests, and the offline default for the rest.

A test that requests a live fixture keeps its endpoint settings. Every other
integration test has the endpoint settings blanked: LLM_BASE_URL, LLM_API_KEY
and LLM_MODEL_ID, and their AGENT_LLM_* and EVAL_JUDGE_* counterparts, are set
to empty strings, so the settings readers see them as unset. EXTRACTION_LLM_CLIENTS
is not blanked.
"""

import json
from collections.abc import AsyncGenerator, Generator
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio

from tests.integration._backend import selected_backend
from tests.integration._isolation import (  # noqa: F401
    TestIsolation,
    current_isolation,
    reset_isolation,
    set_isolation,
)
from tests.integration._live_llm import probe_live_llm


# An empty value makes the settings readers treat the variable as unset. It
# also stops load_dotenv (override=False) from refilling it from .env.
_PROVIDER_ENV_NAMES = (
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL_ID",
    "AGENT_LLM_BASE_URL",
    "AGENT_LLM_API_KEY",
    "AGENT_LLM_MODEL_ID",
    "EVAL_JUDGE_BASE_URL",
    "EVAL_JUDGE_API_KEY",
    "EVAL_JUDGE_MODEL_ID",
)
_LIVE_FIXTURES = frozenset(
    {
        "live_extraction_llm",
        "live_agent_llm",
        "live_eval_judge_llm",
        "llm_env",
        "agent_llm_env",
    }
)
# Eval tests request live fixtures with getfixturevalue, so pytest does not
# list them in fixturenames. The eval workflows also set their own env.
_EVAL_TREE = "/tests/integration/eval/"


@pytest_asyncio.fixture(autouse=True)
async def isolated_backends() -> AsyncGenerator[TestIsolation, None]:
    """Reserve fresh store endpoints and namespaces for one test case.

    The environment is patched before the case builds a store or starts a
    server subprocess, and restored after teardown. A graph service starts only
    when the case asks for one, and reruns get a new context with a new store.
    """
    run_id = f"it_{uuid4().hex[:12]}"
    isolation = TestIsolation(run_id=run_id, backend=selected_backend())
    isolation.patch.setenv("AGRAG_TEST_RUN_ID", run_id)
    isolation.patch.setenv("FALKORDB_GRAPH", isolation.falkor_graph)
    for name in ("qdrant", "milvus", "weaviate"):
        isolation.patch.setenv(
            f"{name.upper()}_COLLECTION_PREFIX", isolation.vector_prefix
        )
    token = set_isolation(isolation)
    try:
        yield isolation
    finally:
        try:
            await isolation.teardown()
        finally:
            reset_isolation(token)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport() -> Generator[
    None, pytest.TestReport, pytest.TestReport
]:
    """Attach failed case diagnostics before per-case cleanup removes its store."""
    report = yield
    isolation = current_isolation()
    if report.failed and isolation is not None:
        for container in isolation.containers:
            report.sections.append((f"{container.name} logs", container.logs()))
    return report


@pytest.fixture
def community_llm_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Provide dummy report settings when the report call itself is patched."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv(
        "EXTRACTION_LLM_CLIENTS",
        json.dumps(
            [
                {
                    "name": "dummy",
                    "provider": "openai-generic",
                    "model": "dummy-model",
                    "base_url": "http://127.0.0.1:9/v1",
                    "api_key": "dummy",
                }
            ]
        ),
    )


@pytest.fixture
def live_extraction_llm() -> None:
    """Check the shared extraction endpoint before a provider-backed test."""
    from agrag.ingestion.extract import ExtractionLLMSettings  # noqa: PLC0415

    try:
        settings = ExtractionLLMSettings.from_openai_compatible_env()
    except RuntimeError:
        return

    client = settings.clients[0]
    if not client.base_url:
        return
    api_key = client.api_key.get_secret_value() if client.api_key else None
    probe_live_llm(client.base_url, api_key, client.model)


@pytest.fixture
def live_agent_llm() -> None:
    """Check the configured agent endpoint before a provider-backed test."""
    from agrag.agents.settings import AgentLLMSettings  # noqa: PLC0415

    client = AgentLLMSettings.from_openai_compatible_env().clients[0]
    if not client.base_url:
        return
    api_key = client.api_key.get_secret_value() if client.api_key else None
    probe_live_llm(client.base_url, api_key, client.model)


@pytest.fixture
def live_eval_judge_llm() -> None:
    """Check the configured evaluation judge endpoint before a live test."""
    from agrag.eval.settings import EvalJudgeSettings  # noqa: PLC0415

    try:
        client = EvalJudgeSettings.from_openai_compatible_env().client
    except ValueError:
        return
    if not client.base_url:
        return
    api_key = client.api_key.get_secret_value() if client.api_key else None
    probe_live_llm(client.base_url, api_key, client.model)


def _keeps_provider_env(item: pytest.Item) -> bool:
    """Return True when the item must see the provider env as configured."""
    if _EVAL_TREE in item.path.as_posix():
        return True
    return bool(_LIVE_FIXTURES.intersection(item.fixturenames))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(
    item: pytest.Item, nextitem: pytest.Item | None
) -> Generator[None, object, object]:
    """Blank the provider env for a non-live item, around its whole protocol.

    The wrapper runs before any fixture of the item is built, so module-scoped
    fixtures such as ``noop_graph`` see the blank env too. The env is restored
    after teardown, so the next item starts from the shell values again.
    """
    if _keeps_provider_env(item):
        return (yield)
    patch = pytest.MonkeyPatch()
    for name in _PROVIDER_ENV_NAMES:
        patch.setenv(name, "")
    try:
        return (yield)
    finally:
        patch.undo()
