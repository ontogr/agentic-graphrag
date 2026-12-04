"""Give every integration test case its own isolated store state.

Each graph-backed case gets a Relate directory or its own database container.
External vector adapters register their collection names so teardown can delete them.
Each endpoint is set before a store or server subprocess initializes, so a
subprocess sees the same store as the test that started it. The container name
carries the run token, which lets CI remove only the containers its job owns.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
from opentelemetry.trace import Tracer

from agrag.common.data_models.vector_record import VectorKind
from agrag.graphdb.base import GraphStore
from agrag.graphdb.falkordb import FalkorDBGraphStore
from agrag.graphdb.neo4j import Neo4jGraphStore
from agrag.graphdb.relate import RelateGraphStore
from agrag.graphdb.settings import FalkorDBSettings, Neo4jSettings, RelateSettings
from agrag.vectordb.base import VectorStore
from agrag.vectordb.milvus import MilvusSettings, MilvusVectorStore
from agrag.vectordb.qdrant import QdrantSettings, QdrantVectorStore
from agrag.vectordb.weaviate import WeaviateSettings, WeaviateVectorStore


_NEO4J_IMAGE = "neo4j:5.26.0-community"
_FALKORDB_IMAGE = "falkordb/falkordb:v4.22.2"
_CONTAINER_PREFIX = "agrag-it-"
_READY_TIMEOUT = 120.0
_VECTOR_STORE_NAMES = ("qdrant", "milvus", "weaviate")


class IsolationSetupError(RuntimeError):
    """An isolated store could not be started or cleaned up for a test case."""


def _container_name_prefix() -> str:
    """Return the Docker name prefix for containers owned by this run."""
    token = os.environ.get("AGRAG_TEST_ISOLATION_RUN", "")
    safe = "".join(char if char.isalnum() or char in "-_" else "-" for char in token)
    return f"{_CONTAINER_PREFIX}{safe}-" if safe else _CONTAINER_PREFIX


def _unregistered_vector_store(name: str, prefix: str) -> VectorStore:
    """Build an unregistered client used only to delete a test's collections."""
    if name == "qdrant":
        return QdrantVectorStore(settings=QdrantSettings(collection_prefix=prefix))
    if name == "milvus":
        return MilvusVectorStore(settings=MilvusSettings(collection_prefix=prefix))
    return WeaviateVectorStore(settings=WeaviateSettings(collection_prefix=prefix))


@dataclass
class GraphContainer:
    """A throwaway graph container with a port bound on loopback.

    Attributes:
        name: Docker container name, unique across concurrent workers.
        port: The published host port.
    """

    name: str
    port: int

    def wait_until_ready(self, check: Callable[[], object]) -> None:
        """Retry a backend's connection check until it succeeds or times out."""
        deadline = time.monotonic() + _READY_TIMEOUT
        while True:
            try:
                check()
                return
            except Exception:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.5)

    def logs(self) -> str:
        """Return the most recent logs while this container still exists."""
        return _container_logs(self.name)

    def stop(self) -> None:
        """Remove this container and its anonymous volumes."""
        _remove_container(self.name)


@contextmanager
def _provision_container(
    backend: str, image: str, port: int, environment: dict[str, str]
) -> Generator[GraphContainer]:
    """Start a graph container and capture its logs if setup fails."""
    name = f"{_container_name_prefix()}{backend}-{uuid4().hex[:12]}"
    command = ["docker", "run", "-d", "--name", name]
    for key, value in environment.items():
        command.extend(("-e", f"{key}={value}"))
    command.extend(("-p", f"127.0.0.1::{port}", image))
    try:
        started = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=_READY_TIMEOUT,
            check=False,
        )
        if started.returncode:
            raise IsolationSetupError(started.stderr.strip())
        published = subprocess.run(
            ["docker", "port", name, f"{port}/tcp"],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        ).stdout.strip()
        host_port = int(published.splitlines()[0].rsplit(":", 1)[1])
        yield GraphContainer(name=name, port=host_port)
    except Exception as error:
        logs = _container_logs(name)
        _remove_container(name)
        raise IsolationSetupError(f"could not start {name}: {error}\n{logs}") from error


def _container_logs(name: str) -> str:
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


def _remove_container(name: str) -> None:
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
class WorkerNeo4j:
    """Own a reusable throwaway Neo4j container for one pytest worker."""

    container: GraphContainer | None = None
    settings: Neo4jSettings | None = None

    def get(self) -> tuple[GraphContainer, Neo4jSettings]:
        """Start the worker container on first use."""
        if self.container is not None and self.settings is not None:
            return self.container, self.settings
        from neo4j import GraphDatabase  # noqa: PLC0415

        password = secrets.token_hex(16)
        with _provision_container(
            "neo4j", _NEO4J_IMAGE, 7687, {"NEO4J_AUTH": f"neo4j/{password}"}
        ) as container:
            uri = f"bolt://127.0.0.1:{container.port}"
            with GraphDatabase.driver(uri, auth=("neo4j", password)) as driver:
                container.wait_until_ready(driver.verify_connectivity)
        self.container = container
        self.settings = Neo4jSettings(
            uri=uri, username="neo4j", password=password, database="neo4j"
        )
        return container, self.settings

    def reset(self) -> None:
        """Remove data and custom schema from the worker-owned database."""
        if self.settings is None:
            return
        from neo4j import GraphDatabase, Query  # noqa: PLC0415

        settings = self.settings
        try:
            with GraphDatabase.driver(
                settings.uri,
                auth=(settings.username, settings.password.get_secret_value()),
            ) as driver:
                driver.execute_query(
                    "MATCH (n) DETACH DELETE n", database_=settings.database
                )
                constraints, _, _ = driver.execute_query(
                    "SHOW CONSTRAINTS YIELD name RETURN name",
                    database_=settings.database,
                )
                for row in constraints:
                    name = row["name"].replace("`", "``")
                    driver.execute_query(
                        Query(f"DROP CONSTRAINT `{name}` IF EXISTS"),
                        database_=settings.database,
                    )
                indexes, _, _ = driver.execute_query(
                    "SHOW INDEXES YIELD name, type, owningConstraint "
                    "WHERE owningConstraint IS NULL AND type <> 'LOOKUP' RETURN name",
                    database_=settings.database,
                )
                for row in indexes:
                    name = row["name"].replace("`", "``")
                    driver.execute_query(
                        Query(f"DROP INDEX `{name}` IF EXISTS"),
                        database_=settings.database,
                    )
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        """Remove the worker-owned container."""
        if self.container is not None:
            self.container.stop()
            self.container = None
            self.settings = None


@dataclass
class TestIsolation:
    """Endpoints and namespaces reserved for one collected test case.

    Attributes:
        run_id: Token unique to this case, used in graph and collection names.
        backend: The graph backend selected for the run.
        patch: Restores the environment after the case.
        containers: Graph containers started by this case.
        neo4j: Connection settings for the case's Neo4j container, if opened.
        falkor: Connection settings for the case's FalkorDB container, if opened.
        relate_dir: Temporary directory for the embedded graph, if opened.
        vector_names: External vector adapters and prefixes this case opened.
    """

    run_id: str
    backend: str
    worker_neo4j: WorkerNeo4j | None = None
    patch: pytest.MonkeyPatch = field(default_factory=pytest.MonkeyPatch)
    containers: list[GraphContainer] = field(default_factory=list)
    neo4j: Neo4jSettings | None = None
    falkor: FalkorDBSettings | None = None
    relate_dir: TemporaryDirectory[str] | None = None
    vector_names: list[tuple[str, str]] = field(default_factory=list)

    @property
    def falkor_graph(self) -> str:
        """Return the FalkorDB graph name reserved for this case."""
        return f"agrag_it_{self.run_id}"

    @property
    def vector_prefix(self) -> str:
        """Return the external vector collection prefix reserved for this case."""
        return f"iso_{self.run_id}"

    def neo4j_settings(self) -> Neo4jSettings:
        """Start Neo4j on first use and point the case environment at it.

        Returns:
            Settings that route the client to this case's container.

        Raises:
            IsolationSetupError: Startup failed for this case's container.
        """
        if self.neo4j is not None:
            return self.neo4j
        if self.worker_neo4j is not None:
            container, settings = self.worker_neo4j.get()
            self.containers.append(container)
            self.patch.setenv("NEO4J_URI", settings.uri)
            self.patch.setenv("NEO4J_USERNAME", settings.username)
            self.patch.setenv("NEO4J_PASSWORD", settings.password.get_secret_value())
            self.patch.setenv("NEO4J_DATABASE", settings.database)
            self.neo4j = settings
            return settings
        from neo4j import GraphDatabase  # noqa: PLC0415

        password = secrets.token_hex(16)
        with _provision_container(
            "neo4j", _NEO4J_IMAGE, 7687, {"NEO4J_AUTH": f"neo4j/{password}"}
        ) as container:
            uri = f"bolt://127.0.0.1:{container.port}"
            with GraphDatabase.driver(uri, auth=("neo4j", password)) as driver:
                container.wait_until_ready(driver.verify_connectivity)
        self.containers.append(container)
        self.patch.setenv("NEO4J_URI", uri)
        self.patch.setenv("NEO4J_USERNAME", "neo4j")
        self.patch.setenv("NEO4J_PASSWORD", password)
        self.patch.setenv("NEO4J_DATABASE", "neo4j")
        self.neo4j = Neo4jSettings()
        return self.neo4j

    def falkor_settings(self) -> FalkorDBSettings:
        """Start FalkorDB on first use and point the case environment at it."""
        if self.falkor is not None:
            return self.falkor
        from redis import Redis  # noqa: PLC0415

        with _provision_container(
            "falkordb",
            _FALKORDB_IMAGE,
            6379,
            {
                "BROWSER": "0",
                "FALKORDB_ARGS": "RESULTSET_SIZE -1 TIMEOUT_MAX 3600000 "
                "MAX_QUEUED_QUERIES 25",
            },
        ) as container:
            url = f"redis://127.0.0.1:{container.port}"
            with Redis.from_url(
                url, socket_connect_timeout=1, socket_timeout=1
            ) as client:
                container.wait_until_ready(client.ping)
        self.containers.append(container)
        self.patch.setenv("FALKORDB_URL", url)
        self.patch.setenv("FALKORDB_PASSWORD", "")
        self.patch.setenv("FALKORDB_GRAPH", self.falkor_graph)
        self.falkor = FalkorDBSettings(url=url, graph=self.falkor_graph, password=None)
        return self.falkor

    def build_neo4j_store(self, tracer: Tracer | None = None) -> GraphStore:
        """Build a graph store bound to this case's Neo4j container."""
        return Neo4jGraphStore(settings=self.neo4j_settings(), tracer=tracer)

    def build_falkor_store(self, tracer: Tracer | None = None) -> GraphStore:
        """Build a graph store bound to this case's FalkorDB container."""
        return FalkorDBGraphStore(settings=self.falkor_settings(), tracer=tracer)

    def relate_directory(self) -> str:
        """Reserve a graph directory for this case and its subprocesses."""
        if self.relate_dir is None:
            self.relate_dir = TemporaryDirectory(prefix="agrag-relate-test-")
            self.patch.setenv("RELATE_GRAPH_DIR", self.relate_dir.name)
        return self.relate_dir.name

    def build_relate_store(self, tracer: Tracer | None = None) -> GraphStore:
        """Build a store bound to this case's embedded graph directory."""
        settings = RelateSettings(graph_dir=Path(self.relate_directory()))
        return RelateGraphStore(settings=settings, tracer=tracer)

    def register_vector_store(self, name: str, prefix: str) -> None:
        """Record an external vector namespace for teardown."""
        if name in _VECTOR_STORE_NAMES:
            self.vector_names.append((name, prefix))

    def subprocess_environment(self) -> dict[str, str]:
        """Return the variables that point a subprocess at this case's stores."""
        if self.backend not in ("neo4j", "falkordb", "relate"):
            raise ValueError(f"unknown graph test backend: {self.backend}")
        environment = {"AGRAG_TEST_RUN_ID": self.run_id}
        if self.backend == "relate":
            environment.update(
                MCP_GRAPH_STORE="relate", RELATE_GRAPH_DIR=self.relate_directory()
            )
        elif self.backend == "neo4j":
            neo4j = self.neo4j_settings()
            environment.update(
                {
                    "MCP_GRAPH_STORE": "neo4j",
                    "NEO4J_URI": neo4j.uri,
                    "NEO4J_USERNAME": neo4j.username,
                    "NEO4J_PASSWORD": neo4j.password.get_secret_value(),
                    "NEO4J_DATABASE": neo4j.database,
                }
            )
        else:
            falkor = self.falkor_settings()
            environment.update(
                {
                    "MCP_GRAPH_STORE": "falkordb",
                    "FALKORDB_URL": falkor.url,
                    "FALKORDB_GRAPH": falkor.graph,
                    "FALKORDB_PASSWORD": "",
                }
            )
        for name in _VECTOR_STORE_NAMES:
            environment[f"{name.upper()}_COLLECTION_PREFIX"] = self.vector_prefix
        return environment

    async def teardown(self) -> None:
        """Release this case's vector data, graph and environment.

        Environment restoration and container removal run even when a vector
        collection cannot be deleted. Cleanup errors are reported together
        after every resource has been released.

        Raises:
            IsolationSetupError: One or more cleanup operations failed.
        """
        errors: list[str] = []
        for name, prefix in self.vector_names:
            try:
                store = _unregistered_vector_store(name, prefix)
                await store.initialize()
                try:
                    for kind in VectorKind:
                        await store.delete_collection(kind)
                finally:
                    await store.close()
            except Exception as error:
                errors.append(f"vector store {name} prefix {prefix}: {error}")
        if self.worker_neo4j is not None and self.neo4j is not None:
            try:
                self.worker_neo4j.reset()
            except Exception as error:
                errors.append(f"Neo4j reset: {error}")
        for container in self.containers:
            if (
                self.worker_neo4j is not None
                and container is self.worker_neo4j.container
            ):
                continue
            try:
                container.stop()
            except Exception as error:
                errors.append(f"container {container.name}: {error}")
        if self.relate_dir is not None:
            try:
                self.relate_dir.cleanup()
            except OSError as error:
                errors.append(f"Relate directory cleanup: {error}")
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
    return isolation.neo4j_settings()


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
