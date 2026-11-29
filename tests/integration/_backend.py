"""Builds the graph store that integration tests run against.

``AGRAG_TEST_BACKENDS`` names the backend for the whole run: ``neo4j`` (the
default) or ``falkordb``. Tests that depend on Neo4j-only behavior carry the
``neo4j_only`` marker and are skipped on any other backend. Every store is
bound to the endpoints of the running test case.
"""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from opentelemetry.trace import Tracer

from agrag.common.data_models.index_record import INDEX_STATE_ONLINE
from agrag.graphdb.base import GraphStore
from tests.integration._isolation import IsolationSetupError, current_isolation


def selected_backend() -> str:
    """Return the backend name this test run targets."""
    return os.environ.get("AGRAG_TEST_BACKENDS", "neo4j").strip() or "neo4j"


def build_test_store(*, tracer: Tracer | None = None) -> GraphStore:
    """Build a store bound to the endpoints of the running test case.

    A Neo4j store uses a Community container started for this case. A FalkorDB
    store uses a graph name unique to this case and dropped at teardown.

    Args:
        tracer: Opens the spans the store produces.

    Returns:
        A store that is not connected yet.

    Raises:
        IsolationSetupError: No test case is active, so a store would fall back
            to the configured database and share data with another case.
    """
    isolation = current_isolation()
    if isolation is None:
        raise IsolationSetupError("no active test isolation context")
    if selected_backend() == "falkordb":
        return isolation.build_falkor_store(tracer=tracer)
    return isolation.build_neo4j_store(tracer=tracer)


@asynccontextmanager
async def isolated_test_store() -> AsyncIterator[tuple[GraphStore, dict[str, str]]]:
    """Yield an unconnected store whose data no other test shares.

    The store and the variables that point a server subprocess at it come from
    the same isolation context. Teardown of that context removes the graph.

    Yields:
        The store, and the variables that point a server subprocess at the same
        data.
    """
    isolation = current_isolation()
    if isolation is None:
        raise IsolationSetupError("no active test isolation context")
    store = build_test_store()
    environment = isolation.subprocess_environment()
    try:
        yield store, environment
    finally:
        await store.close()


async def await_indexes(store: GraphStore, timeout: float = 60.0) -> None:
    """Wait until every index in the database is online.

    Args:
        store: A connected graph store.
        timeout: Seconds to wait before giving up.

    Raises:
        TimeoutError: An index was still building when the time ran out.
    """
    deadline = asyncio.get_running_loop().time() + timeout
    while any(
        index.state != INDEX_STATE_ONLINE for index in await store.list_indexes()
    ):
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError("indexes did not come online")
        await asyncio.sleep(0.1)
