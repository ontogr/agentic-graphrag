"""Fixtures for isolated integration tests."""

import json
import os
import tempfile
from collections.abc import AsyncGenerator, Generator
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio

from tests.integration._backend import selected_backend
from tests.integration._isolation import (  # noqa: F401
    TestIsolation,
    WorkerNeo4j,
    current_isolation,
    reset_isolation,
    set_isolation,
)


# An empty value makes the settings readers treat the variable as unset. It
# also stops load_dotenv (override=False) from refilling it from .env.
_PROVIDER_ENV_NAMES = (
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL_NAME",
    "AGENT_LLM_BASE_URL",
    "AGENT_LLM_API_KEY",
    "AGENT_LLM_MODEL_NAME",
    "EVAL_JUDGE_BASE_URL",
    "EVAL_JUDGE_API_KEY",
    "EVAL_JUDGE_MODEL_NAME",
)


@pytest.fixture(scope="session")
def worker_neo4j() -> Generator[WorkerNeo4j | None, None, None]:
    """Own a Neo4j container per worker when reuse is enabled."""
    worker = WorkerNeo4j() if os.environ.get("AGRAG_TEST_REUSE_NEO4J") == "1" else None
    try:
        yield worker
    finally:
        if worker is not None:
            worker.close()


@pytest_asyncio.fixture(autouse=True)
async def isolated_backends(
    request: pytest.FixtureRequest, worker_neo4j: WorkerNeo4j | None
) -> AsyncGenerator[TestIsolation, None]:
    """Reserve fresh store endpoints and namespaces for one test case.

    The environment is patched before the case builds a store or starts a
    server subprocess, and restored after teardown. A graph service starts only
    when the case asks for one, and reruns get a new context with a new store.
    """
    if request.node.get_closest_marker("fresh_server"):
        worker_neo4j = None
    run_id = f"it_{uuid4().hex[:12]}"
    isolation = TestIsolation(
        run_id=run_id, backend=selected_backend(), worker_neo4j=worker_neo4j
    )
    if isolation.backend == "relate":
        isolation.relate_directory()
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


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(
    item: pytest.Item, nextitem: pytest.Item | None
) -> Generator[None, object, object]:
    """Blank the provider env around each test protocol.

    The wrapper runs before any fixture of the item is built, so module-scoped
    fixtures such as ``noop_graph`` see the blank env too. The env is restored
    after teardown, so the next item starts from the shell values again.
    """
    with tempfile.TemporaryDirectory(prefix="agrag-integration-") as directory:
        patch = pytest.MonkeyPatch()
        patch.chdir(directory)
        for name in _PROVIDER_ENV_NAMES:
            patch.setenv(name, "")
        try:
            return (yield)
        finally:
            patch.undo()
