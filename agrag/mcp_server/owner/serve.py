"""The graph owner: one process per graph that serves the MCP server over loopback."""

import logging
import os
import secrets
import socket
import sys
import time
import uuid
from collections.abc import Callable
from functools import partial

import anyio
import uvicorn
from mcp.server import MCPServer
from pydantic import ValidationError

from agrag.embedding.base import Embedder
from agrag.evidence.rerank import CrossEncoderReranker, reranker_from_settings
from agrag.graphdb import build_graph_store
from agrag.graphdb.location import resolve_graph_dir
from agrag.mcp_server.jobs import JobManager
from agrag.mcp_server.owner.guard import OwnerGuard
from agrag.mcp_server.owner.layout import (
    OWNER_PROTOCOL_VERSION,
    Discovery,
    OwnerLayout,
    file_lock,
    owner_layout,
    remove_discovery,
    write_discovery,
)
from agrag.mcp_server.owner.settings import OwnerSettings
from agrag.mcp_server.server import build_server
from agrag.mcp_server.sessions import SessionRegistry
from agrag.mcp_server.settings import McpServerSettings
from agrag.retrieval.settings import RetrievalSettings
from agrag.vectordb import build_vector_store


_LOGGER = logging.getLogger(__name__)
_EXIT_INVALID_SETTINGS = 2
_EXIT_ALREADY_RUNNING = 3
_IDLE_POLL_SECONDS = 0.5
_STARTUP_POLL_SECONDS = 0.05


def run_owner_process(embedder: Embedder) -> None:
    """Run the owner for the graph in ``AGRAG_GRAPH_DIR`` until it goes idle.

    Logs go to stderr. Once the owner publishes its discovery record, it writes
    one ``READY`` line to stdout and then discards everything else on stdout,
    so a proxy that started it can read the handshake and then close the pipe.

    Args:
        embedder: Embeds queries and documents for the graph.

    Raises:
        SystemExit: The settings are invalid, or another owner holds the graph.
    """
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        settings = McpServerSettings()
        owner_settings = OwnerSettings()
    except ValidationError as exc:
        reasons = "; ".join(str(error["msg"]) for error in exc.errors())
        sys.stderr.write(f"agrag owner: invalid settings: {reasons}\n")
        raise SystemExit(_EXIT_INVALID_SETTINGS) from None
    retrieval_settings = RetrievalSettings()
    anyio.run(
        partial(
            run_owner,
            settings,
            owner_settings,
            embedder,
            retrieval_settings=retrieval_settings,
            reranker=reranker_from_settings(retrieval_settings),
            on_ready=_announce_ready,
        )
    )


def _announce_ready(discovery: Discovery) -> None:
    """Write the handshake line and send the rest of stdout to the null device."""
    sys.stdout.write(f"READY {discovery.generation}\n")
    sys.stdout.flush()
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, sys.stdout.fileno())
    os.close(null)


async def run_owner(
    settings: McpServerSettings,
    owner_settings: OwnerSettings,
    embedder: Embedder,
    *,
    retrieval_settings: RetrievalSettings,
    reranker: CrossEncoderReranker | None,
    on_ready: Callable[[Discovery], None],
) -> None:
    """Serve the graph until no session, running job or waiting job remains.

    The owner holds the graph's lifetime lock from start to exit, so a second
    owner for the same graph cannot start. It publishes its discovery record
    only after the HTTP server is listening.

    Args:
        settings: Scope, limits and the graph store the owner serves.
        owner_settings: Idle period before the owner exits.
        embedder: Embeds queries and documents for the graph.
        retrieval_settings: Fusion and rerank configuration for searches.
        reranker: Optional cross-encoder for hybrid search.
        on_ready: Called once the discovery record is published.

    Raises:
        SystemExit: Another owner already holds the graph.
    """
    graph_dir = resolve_graph_dir()
    layout = owner_layout(graph_dir)
    with file_lock(layout.owner_lock, blocking=False) as acquired:
        if not acquired:
            _LOGGER.error("another graph owner already serves %s", graph_dir)
            raise SystemExit(_EXIT_ALREADY_RUNNING)
        await _serve_graph(
            settings,
            owner_settings,
            embedder,
            layout,
            retrieval_settings=retrieval_settings,
            reranker=reranker,
            on_ready=on_ready,
        )


async def _serve_graph(
    settings: McpServerSettings,
    owner_settings: OwnerSettings,
    embedder: Embedder,
    layout: OwnerLayout,
    *,
    retrieval_settings: RetrievalSettings,
    reranker: CrossEncoderReranker | None,
    on_ready: Callable[[Discovery], None],
) -> None:
    """Open the store, serve over HTTP and exit when idle."""
    store = build_graph_store(settings.graph_store)
    vectors = (
        build_vector_store(settings.vector_store)
        if settings.vector_store is not None
        else None
    )
    jobs = JobManager(store)
    sessions = SessionRegistry(store, settings)
    try:
        if vectors is not None:
            await vectors.initialize()
        server = build_server(
            store,
            embedder,
            settings,
            vector_store=vectors,
            retrieval_settings=retrieval_settings,
            reranker=reranker,
            jobs=jobs,
            sessions=sessions,
        )
        await _listen(
            server, owner_settings, layout, jobs, sessions=sessions, on_ready=on_ready
        )
    finally:
        if vectors is not None:
            await vectors.close()
        await store.close()


async def _listen(
    server: MCPServer,
    owner_settings: OwnerSettings,
    layout: OwnerLayout,
    jobs: JobManager,
    *,
    sessions: SessionRegistry,
    on_ready: Callable[[Discovery], None],
) -> None:
    """Serve the MCP app on a loopback port until the owner goes idle."""
    bearer = secrets.token_urlsafe(32)
    generation = uuid.uuid4().hex
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    guard = OwnerGuard(
        server.streamable_http_app(session_idle_timeout=None, host="127.0.0.1"),
        bearer=bearer,
        port=port,
        generation=generation,
        on_session_closed=sessions.forget,
    )
    uvicorn_server = uvicorn.Server(
        uvicorn.Config(guard, log_config=None, lifespan="on")
    )
    stopped = anyio.Event()

    async def run_uvicorn() -> None:
        try:
            await uvicorn_server.serve(sockets=[listener])
        finally:
            stopped.set()

    async with anyio.create_task_group() as group:
        group.start_soon(run_uvicorn)
        while not uvicorn_server.started:
            if stopped.is_set():
                raise RuntimeError("the graph owner could not start its server")
            await anyio.sleep(_STARTUP_POLL_SECONDS)

        discovery = Discovery(
            endpoint=f"http://127.0.0.1:{port}/mcp",
            protocol_version=OWNER_PROTOCOL_VERSION,
            generation=generation,
            bearer=bearer,
            pid=os.getpid(),
        )
        write_discovery(layout, discovery)
        _LOGGER.info(
            "graph owner started generation=%s pid=%s", generation, os.getpid()
        )
        on_ready(discovery)

        idle_since: float | None = None
        while True:
            await anyio.sleep(_IDLE_POLL_SECONDS)
            if guard.live_sessions() or jobs.running_jobs:
                idle_since = None
                continue
            if idle_since is None:
                idle_since = time.monotonic()
            if time.monotonic() - idle_since >= owner_settings.idle_seconds:
                break

        _LOGGER.info("graph owner idle, stopping generation=%s", generation)
        remove_discovery(layout, generation)
        uvicorn_server.should_exit = True
