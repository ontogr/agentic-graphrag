"""Give every collected integration test case its own store state.

Neo4j Community serves one database per process, so each xdist worker owns a
throwaway Community container whose data is cleared before a case starts. A
case that changes server-wide settings gets a container of its own that is
removed when the case ends. FalkorDB cases use a graph name that no other case
uses, and external vector adapters register their collection names so teardown
can delete them. All endpoints are set through the test's environment before a
store or a server subprocess initializes, so a subprocess sees the same store
as the test that started it.
"""

from __future__ import annotations

import secrets
import subprocess
import time
from collections.abc import Iterator
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from uuid import uuid4

import pytest
from opentelemetry.trace import Tracer

from agrag.common.data_models.vector_record import VectorKind
from agrag.cypher.entities import is_safe_identifier
from agrag.graphdb.base import GraphStore
from agrag.graphdb.falkordb import FalkorDBGraphStore
from agrag.graphdb.neo4j import Neo4jGraphStore
from agrag.graphdb.settings import FalkorDBSettings, Neo4jSettings
from agrag.vectordb.base import VectorStore
from agrag.vectordb.milvus import MilvusSettings, MilvusVectorStore
from agrag.vectordb.qdrant import QdrantSettings, QdrantVectorStore
from agrag.vectordb.weaviate import WeaviateSettings, WeaviateVectorStore


_NEO4J_IMAGE = "neo4j:5.26.0-community"
_CONTAINER_PREFIX = "agrag-it-neo4j-"
_READY_TIMEOUT = 120.0
_VECTOR_STORE_NAMES = ("qdrant", "milvus", "weaviate")


def _build_vector_store(name: str, prefix: str) -> VectorStore:
    """Build an unregistered client used only to delete a test's collections."""
    if name == "qdrant":
        return QdrantVectorStore(settings=QdrantSettings(collection_prefix=prefix))
    if name == "milvus":
        return MilvusVectorStore(settings=MilvusSettings(collection_prefix=prefix))
    return WeaviateVectorStore(settings=WeaviateSettings(collection_prefix=prefix))


class IsolationSetupError(RuntimeError):
    """An isolated store could not be started for a test case."""


@dataclass
class Neo4jContainer:
    """A throwaway Neo4j Community container and its connection settings.

    Attributes:
        name: Docker container name, unique across concurrent workers.
        uri: Bolt URI published on a free host port.
        username: The single user the container creates.
        password: A random password generated for this container.
        database: The only database a Community server provides.
    """

    name: str
    uri: str
    username: str
    password: str
    database: str

    @classmethod
    def start(cls) -> Neo4jContainer:
        """Start a container and wait until Bolt answers authentication.

        Returns:
            A container ready to accept a driver connection.

        Raises:
            IsolationSetupError: Docker could not start the container, or the
                server did not become ready within the startup timeout.
        """
        password = secrets.token_urlsafe(18)
        name = f"{_CONTAINER_PREFIX}{uuid4().hex[:12]}"
        started = subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--rm",
                "--name",
                name,
                "-e",
                f"NEO4J_AUTH=neo4j/{password}",
                "-p",
                "127.0.0.1::7687",
                _NEO4J_IMAGE,
            ],
            capture_output=True,
            text=True,
            timeout=_READY_TIMEOUT,
            check=False,
        )
        if started.returncode:
            raise IsolationSetupError(
                f"could not start {name}: {started.stderr.strip()}"
            )
        try:
            published = subprocess.run(
                ["docker", "port", name, "7687/tcp"],
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            ).stdout.strip()
            port = int(published.splitlines()[0].rsplit(":", 1)[1])
            container = cls(
                name=name,
                uri=f"bolt://127.0.0.1:{port}",
                username="neo4j",
                password=password,
                database="neo4j",
            )
            container._wait_ready()
        except Exception as error:
            subprocess.run(
                ["docker", "rm", "-f", name],
                capture_output=True,
                timeout=30,
                check=False,
            )
            raise IsolationSetupError(f"could not start {name}: {error}") from error
        return container

    def _wait_ready(self) -> None:
        """Wait until a Bolt handshake with the generated password succeeds."""
        from neo4j import GraphDatabase  # noqa: PLC0415

        deadline = time.monotonic() + _READY_TIMEOUT
        driver = GraphDatabase.driver(self.uri, auth=(self.username, self.password))
        try:
            while True:
                try:
                    driver.verify_connectivity()
                    return
                except Exception:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.5)
        finally:
            driver.close()

    def build_store(self, tracer: Tracer | None = None) -> GraphStore:
        """Build a graph store bound to this container."""
        settings = Neo4jSettings(
            uri=self.uri,
            username=self.username,
            password=self.password,
            database=self.database,
        )
        return Neo4jGraphStore(settings=settings, tracer=tracer)

    def clear(self) -> None:
        """Delete all data, constraints and indexes before the next case."""
        from neo4j import GraphDatabase  # noqa: PLC0415

        driver = GraphDatabase.driver(self.uri, auth=(self.username, self.password))
        try:
            with driver.session(database=self.database) as session:
                session.run("MATCH (n) DETACH DELETE n").consume()
                constraint_names = session.run(
                    "SHOW CONSTRAINTS YIELD name RETURN name"
                ).values("name")
                for name in constraint_names:
                    if is_safe_identifier(name):
                        session.run(f"DROP CONSTRAINT {name} IF EXISTS").consume()
                index_rows = session.run(
                    "SHOW INDEXES YIELD name, type, owningConstraint "
                    "RETURN name, type, owningConstraint"
                )
                for row in index_rows:
                    name = row["name"]
                    if row["type"] == "LOOKUP" or row["owningConstraint"] is not None:
                        continue
                    if is_safe_identifier(name):
                        session.run(f"DROP INDEX {name} IF EXISTS").consume()
        finally:
            driver.close()

    def stop(self) -> None:
        """Remove the container and its data."""
        subprocess.run(
            ["docker", "rm", "-f", self.name],
            capture_output=True,
            timeout=60,
            check=False,
        )


class _ContainerPool:
    """Own the containers a single pytest worker process uses."""

    def __init__(self) -> None:
        """Create an empty pool."""
        self.shared: Neo4jContainer | None = None
        self.dedicated: list[Neo4jContainer] = []

    def acquire(self, *, dedicated: bool = False) -> Neo4jContainer:
        """Return a container, starting one if the worker has none yet."""
        if not dedicated and self.shared is not None:
            return self.shared
        container = Neo4jContainer.start()
        if dedicated:
            self.dedicated.append(container)
        else:
            self.shared = container
        return container

    def close(self) -> None:
        """Remove every container this worker started."""
        for container in (self.shared, *self.dedicated):
            if container is not None:
                container.stop()


_pool: list[_ContainerPool] = []


@pytest.fixture(scope="session", autouse=True)
def isolated_store_pool() -> Iterator[None]:
    """Own the Neo4j containers of one worker and remove them at session end."""
    pool = _ContainerPool()
    _pool.append(pool)
    try:
        yield
    finally:
        pool.close()
        _pool.remove(pool)


@dataclass
class TestIsolation:
    """Endpoints and namespaces reserved for one collected test case.

    Attributes:
        run_id: Token unique to this case, used in graph and collection names.
        backend: The graph backend selected for the run.
        server_wide: Whether the case needs its own server instance.
        patch: Restores the environment after the case.
        container: The worker's shared container, once a case has used it.
        dedicated: A single-use container for a server-wide case.
        cleared: Whether the shared container was cleared for this case.
        falkor_used: Whether this case opened a FalkorDB graph.
        vector_names: External vector adapters and prefixes this case opened.
    """

    run_id: str
    backend: str
    server_wide: bool = False
    patch: pytest.MonkeyPatch = field(default_factory=pytest.MonkeyPatch)
    container: Neo4jContainer | None = None
    dedicated: Neo4jContainer | None = None
    cleared: bool = False
    falkor_used: bool = False
    vector_names: list[tuple[str, str]] = field(default_factory=list)

    @property
    def falkor_graph(self) -> str:
        """Return the FalkorDB graph name reserved for this case."""
        return f"agrag_it_{self.run_id}"

    @property
    def vector_prefix(self) -> str:
        """Return the external vector collection prefix reserved for this case."""
        return f"iso_{self.run_id}"

    def neo4j_container(self) -> Neo4jContainer:
        """Return a cleared Neo4j container for this case.

        Raises:
            IsolationSetupError: No container pool is active or startup failed.
        """
        if not _pool:
            raise IsolationSetupError("the store pool is not active")
        if self.dedicated is None and self.server_wide:
            self.dedicated = _pool[0].acquire(dedicated=True)
        if self.dedicated is not None:
            container = self.dedicated
        else:
            if self.container is None:
                self.container = _pool[0].acquire()
            if not self.cleared:
                self.container.clear()
                self.cleared = True
            container = self.container
        self.patch.setenv("NEO4J_URI", container.uri)
        self.patch.setenv("NEO4J_USERNAME", container.username)
        self.patch.setenv("NEO4J_PASSWORD", container.password)
        self.patch.setenv("NEO4J_DATABASE", container.database)
        return container

    def ensure_provisioned(self) -> None:
        """Start and clear the graph service this case will use."""
        if self.backend == "neo4j":
            self.neo4j_container()

    def build_neo4j_store(self, tracer: Tracer | None = None) -> GraphStore:
        """Build a graph store bound to this case's Neo4j container."""
        return self.neo4j_container().build_store(tracer=tracer)

    def build_falkor_store(self, tracer: Tracer | None = None) -> GraphStore:
        """Build a graph store bound to this case's FalkorDB graph."""
        settings = FalkorDBSettings()
        self.falkor_used = True
        return FalkorDBGraphStore(
            settings=settings.model_copy(update={"graph": self.falkor_graph}),
            tracer=tracer,
        )

    def register_vector_store(self, name: str, prefix: str) -> None:
        """Record an external vector namespace for teardown."""
        if name in _VECTOR_STORE_NAMES:
            self.vector_names.append((name, prefix))

    def subprocess_environment(self) -> dict[str, str]:
        """Return the variables that point a subprocess at this case's stores."""
        environment = {"AGRAG_TEST_RUN_ID": self.run_id}
        container = self.dedicated or self.container
        if self.backend == "falkordb":
            environment.update(
                {
                    "MCP_GRAPH_STORE": "falkordb",
                    "FALKORDB_GRAPH": self.falkor_graph,
                }
            )
        if self.backend != "falkordb" and container is not None:
            environment.update(
                {
                    "NEO4J_URI": container.uri,
                    "NEO4J_USERNAME": container.username,
                    "NEO4J_DATABASE": container.database,
                }
            )
        for name in _VECTOR_STORE_NAMES:
            environment[f"{name.upper()}_COLLECTION_PREFIX"] = self.vector_prefix
        return environment

    async def teardown(self) -> None:
        """Delete external collections, drop the Falkor graph, restore env."""
        for name, prefix in self.vector_names:
            store = _build_vector_store(name, prefix)
            await store.initialize()
            try:
                for kind in VectorKind:
                    await store.delete_collection(kind)
            finally:
                await store.close()
        if self.backend == "falkordb" and self.falkor_used:
            await _drop_falkor_graph(self.falkor_graph)
        if self.dedicated is not None and _pool:
            self.dedicated.stop()
            _pool[0].dedicated.remove(self.dedicated)
        self.patch.undo()


async def _drop_falkor_graph(graph: str) -> None:
    """Delete one graph from the shared FalkorDB service."""
    from redis.asyncio import Redis  # noqa: PLC0415

    settings = FalkorDBSettings()
    password = settings.password
    async with Redis.from_url(
        settings.url, password=password.get_secret_value() if password else None
    ) as redis:
        names = await redis.execute_command("GRAPH.LIST")
        known = {name.decode() if isinstance(name, bytes) else name for name in names}
        if graph in known:
            await redis.execute_command("GRAPH.DELETE", graph)


_current: ContextVar[TestIsolation | None] = ContextVar(
    "agrag_test_isolation", default=None
)


def current_isolation() -> TestIsolation | None:
    """Return the isolation context of the running test case, if any."""
    return _current.get()


def set_isolation(
    isolation: TestIsolation,
) -> Token[TestIsolation | None]:
    """Install a case's context and return the token that restores the prior one."""
    return _current.set(isolation)


def reset_isolation(token: Token[TestIsolation | None]) -> None:
    """Restore the context that was active before a case started."""
    _current.reset(token)
