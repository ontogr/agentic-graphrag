"""Give every integration test case its own isolated store state.

Neo4j Community serves one database per process, so a graph-backed case starts
a throwaway Community container that no other case uses. FalkorDB cases use a
graph name unique to the case, and external vector adapters register their
collection names so teardown can delete them. Every endpoint is set through the
test's environment before a store or a server subprocess initializes, so a
subprocess sees the same store as the test that started it. The container name
carries the run token, which lets CI remove only the containers its job owns.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import time
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from uuid import uuid4

import pytest
from opentelemetry.trace import Tracer

from agrag.common.data_models.vector_record import VectorKind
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


class IsolationSetupError(RuntimeError):
    """An isolated store could not be started or cleaned up for a test case."""


def _container_name_prefix() -> str:
    """Return the Docker name prefix for containers owned by this run."""
    token = os.environ.get("AGRAG_TEST_ISOLATION_RUN", "")
    safe = "".join(char if char.isalnum() or char in "-_" else "-" for char in token)
    return f"{_CONTAINER_PREFIX}{safe}-" if safe else _CONTAINER_PREFIX


def _build_vector_store(name: str, prefix: str) -> VectorStore:
    """Build an unregistered client used only to delete a test's collections."""
    if name == "qdrant":
        return QdrantVectorStore(settings=QdrantSettings(collection_prefix=prefix))
    if name == "milvus":
        return MilvusVectorStore(settings=MilvusSettings(collection_prefix=prefix))
    return WeaviateVectorStore(settings=WeaviateSettings(collection_prefix=prefix))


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
        name = f"{_container_name_prefix()}{uuid4().hex[:12]}"
        started = subprocess.run(
            [
                "docker",
                "run",
                "-d",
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
            logs = _neo4j_logs(name)
            _remove_neo4j(name)
            raise IsolationSetupError(
                f"could not start {name}: {error}\n{logs}"
            ) from error
        return container

    @property
    def settings(self) -> Neo4jSettings:
        """Return connection settings that route a client to this container."""
        return Neo4jSettings(
            uri=self.uri,
            username=self.username,
            password=self.password,
            database=self.database,
        )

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
        return Neo4jGraphStore(settings=self.settings, tracer=tracer)

    def logs(self) -> str:
        """Return the most recent logs while this container still exists."""
        return _neo4j_logs(self.name)

    def stop(self) -> None:
        """Remove this container and its anonymous volumes."""
        _remove_neo4j(self.name)


def _neo4j_logs(name: str) -> str:
    """Capture startup logs before removing the container."""
    try:
        result = subprocess.run(
            ["docker", "logs", "--tail", "30", name],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "Docker logs timed out."
    return (result.stdout + result.stderr).strip()


def _remove_neo4j(name: str) -> None:
    """Remove a test container and report a failed cleanup."""
    result = subprocess.run(
        ["docker", "rm", "-fv", name],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if result.returncode and "No such container" not in result.stderr:
        raise IsolationSetupError(f"could not remove {name}: {result.stderr.strip()}")


@dataclass
class TestIsolation:
    """Endpoints and namespaces reserved for one collected test case.

    Attributes:
        run_id: Token unique to this case, used in graph and collection names.
        backend: The graph backend selected for the run.
        patch: Restores the environment after the case.
        container: This case's Neo4j container, once it needs a graph store.
        falkor_used: Whether this case opened a FalkorDB graph.
        vector_names: External vector adapters and prefixes this case opened.
    """

    run_id: str
    backend: str
    patch: pytest.MonkeyPatch = field(default_factory=pytest.MonkeyPatch)
    container: Neo4jContainer | None = None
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
        """Start this case's container on first use and point the env at it.

        Returns:
            A container that no other case uses.

        Raises:
            IsolationSetupError: Startup failed for this case's container.
        """
        if self.container is None:
            self.container = Neo4jContainer.start()
        self.patch.setenv("NEO4J_URI", self.container.uri)
        self.patch.setenv("NEO4J_USERNAME", self.container.username)
        self.patch.setenv("NEO4J_PASSWORD", self.container.password)
        self.patch.setenv("NEO4J_DATABASE", self.container.database)
        return self.container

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
        container = None
        if self.backend != "falkordb":
            container = self.neo4j_container()
            environment.update(
                {
                    "MCP_GRAPH_STORE": "neo4j",
                    "NEO4J_URI": container.uri,
                    "NEO4J_USERNAME": container.username,
                    "NEO4J_PASSWORD": container.password,
                    "NEO4J_DATABASE": container.database,
                }
            )
        else:
            settings = FalkorDBSettings()
            environment.update(
                {
                    "MCP_GRAPH_STORE": "falkordb",
                    "FALKORDB_URL": settings.url,
                    "FALKORDB_GRAPH": self.falkor_graph,
                }
            )
            if settings.password is not None:
                environment["FALKORDB_PASSWORD"] = settings.password.get_secret_value()
        for name in _VECTOR_STORE_NAMES:
            environment[f"{name.upper()}_COLLECTION_PREFIX"] = self.vector_prefix
        return environment

    async def teardown(self) -> None:
        """Release this case's vector data, graph and environment.

        Environment restoration and graph removal run even when a vector
        collection cannot be deleted. Cleanup errors are reported together
        after every resource has been released.

        Raises:
            IsolationSetupError: One or more cleanup operations failed.
        """
        errors: list[str] = []
        for name, prefix in self.vector_names:
            try:
                store = _build_vector_store(name, prefix)
                await store.initialize()
                try:
                    for kind in VectorKind:
                        await store.delete_collection(kind)
                finally:
                    await store.close()
            except Exception as error:
                errors.append(f"vector store {name} prefix {prefix}: {error}")
        if self.backend == "falkordb" and self.falkor_used:
            try:
                await _drop_falkor_graph(self.falkor_graph)
            except Exception as error:
                errors.append(f"FalkorDB graph {self.falkor_graph}: {error}")
        if self.container is not None:
            try:
                self.container.stop()
            except Exception as error:
                errors.append(f"Neo4j container {self.container.name}: {error}")
        self.patch.undo()
        if errors:
            raise IsolationSetupError(
                f"cleanup for case {self.run_id} failed: " + "; ".join(errors)
            )


def require_neo4j_settings() -> Neo4jSettings:
    """Return the Neo4j settings of the running case for a direct client.

    Returns:
        Settings that route a raw driver to this case's container.

    Raises:
        IsolationSetupError: No case is active, so the configured default
            database would be shared with other cases.
    """
    isolation = current_isolation()
    if isolation is None:
        raise IsolationSetupError(
            "no active test isolation context; refusing to use the default "
            "Neo4j database"
        )
    return isolation.neo4j_container().settings


async def _drop_falkor_graph(graph: str) -> None:
    """Delete one graph from the shared FalkorDB service."""
    from redis.asyncio import Redis  # noqa: PLC0415

    settings = FalkorDBSettings()
    password = settings.password
    async with Redis.from_url(
        settings.url,
        password=password.get_secret_value() if password else None,
        socket_connect_timeout=5,
        socket_timeout=5,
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
