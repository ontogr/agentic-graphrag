"""The graph owner: one process per graph that serves the MCP server over loopback."""

import asyncio
import logging
import os
import secrets
import socket
import sys
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from concurrent.futures import Future
from functools import partial

import anyio
import uvicorn
from mcp.server import MCPServer
from pydantic import ValidationError

from agrag.common.data_models.owner_readiness import OwnerReadiness, OwnerReadinessState
from agrag.embedding.base import Embedder
from agrag.embedding.readiness import ModelPreparationError, ModelReadiness
from agrag.evidence.rerank import CrossEncoderReranker, reranker_from_settings
from agrag.graphdb import build_graph_store
from agrag.graphdb.location import resolve_graph_dir
from agrag.mcp_server.graph_slot import GraphSlot
from agrag.mcp_server.graph_write_tools import execute_graph_write
from agrag.mcp_server.jobs import JobHandle, JobManager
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
from agrag.mcp_server.owner.readiness import OwnerEmbedder
from agrag.mcp_server.owner.settings import OwnerSettings
from agrag.mcp_server.server import build_server
from agrag.mcp_server.sessions import SessionRegistry
from agrag.mcp_server.settings import McpServerSettings
from agrag.retrieval.settings import RetrievalSettings
from agrag.vectordb import build_vector_store
from agrag.vectordb.errors import VectorPlacementError
from agrag.vectordb.placement import PROBE_TEXT, validate_placement


_LOGGER = logging.getLogger(__name__)
_EXIT_INVALID_SETTINGS = 2
_EXIT_ALREADY_RUNNING = 3
_IDLE_POLL_SECONDS = 0.5
_STARTUP_POLL_SECONDS = 0.05


def run_owner_process(
    embedder: Embedder, *, prepare_model: Callable[[], ModelReadiness]
) -> None:
    """Run the owner for the graph in ``AGRAG_GRAPH_DIR`` until it goes idle.

    Logs go to stderr. Once the owner publishes its discovery record, it writes
    one ``READY`` line to stdout and then discards everything else on stdout,
    so a proxy that started it can read the handshake and then close the pipe.

    Args:
        embedder: Embeds queries and documents for the graph.
        prepare_model: Downloads and verifies the model in a worker thread.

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
            prepare_model=prepare_model,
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
    prepare_model: Callable[[], ModelReadiness],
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
        prepare_model: Downloads and verifies the model in a worker thread.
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
            prepare_model=prepare_model,
            retrieval_settings=retrieval_settings,
            reranker=reranker,
            on_ready=on_ready,
        )


async def _prepare_in_thread(
    prepare_model: Callable[[], ModelReadiness],
) -> ModelReadiness:
    """Wait for preparation without joining the transfer thread on owner exit."""
    result: Future[ModelReadiness] = Future()

    def transfer() -> None:
        # The transfer owns the artifact lock even if the caller stops waiting.
        if not result.set_running_or_notify_cancel():
            return
        try:
            result.set_result(prepare_model())
        except Exception as exc:
            result.set_exception(exc)

    threading.Thread(target=transfer, name="agrag-model-prepare", daemon=True).start()
    return await asyncio.wrap_future(result)


async def _serve_graph(
    settings: McpServerSettings,
    owner_settings: OwnerSettings,
    embedder: Embedder,
    layout: OwnerLayout,
    *,
    prepare_model: Callable[[], ModelReadiness],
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
    readiness = OwnerReadiness()
    jobs = JobManager(store, readiness=readiness)
    sessions = SessionRegistry(store, settings)
    graph = GraphSlot(store, embedder, vectors, extractor=None)

    async def resume(handle: JobHandle) -> None:
        """Open the graph under the job lease so it can resume document runs."""
        await handle.progress("resuming document runs")
        await graph.open()

    async def prepare() -> None:
        """Enable embedding after model preparation and the placement check."""
        if jobs.task_group is None:
            return
        readiness.state = OwnerReadinessState.MODEL_PREPARING
        try:
            result = await _prepare_in_thread(prepare_model)
            if result.state != "ready":
                raise ModelPreparationError(
                    result.cause or "model preparation did not complete"
                )
            await validate_placement(
                store,
                vector_store=vectors,
                dimensions=await embedder.dimensions(),
                distance=embedder.distance,
                embedding_model=embedder.model,
                probe_vector=await embedder.embed_one(PROBE_TEXT),
                write=False,
            )
            if reranker is not None:
                try:
                    await reranker.warm_up()
                except Exception:
                    _LOGGER.exception("The reranker model did not load")
            await jobs.finish_preparation(
                resume if await graph.has_schema() else None,
                partial(execute_graph_write, graph),
            )
        except VectorPlacementError as exc:
            readiness.cause = str(exc)
            readiness.state = OwnerReadinessState.PLACEMENT_MISMATCH
        except Exception as exc:
            readiness.cause = str(exc)
            readiness.state = OwnerReadinessState.FAILED
            _LOGGER.exception("Could not prepare the embedding model")
        if (error := readiness.embedding_error) is not None:
            await jobs.fail_waiting(error)

    try:
        if vectors is not None:
            await vectors.initialize()
        server = build_server(
            store,
            OwnerEmbedder(embedder, readiness),
            settings,
            vector_store=vectors,
            retrieval_settings=retrieval_settings,
            reranker=reranker,
            jobs=jobs,
            sessions=sessions,
            graph_slot=graph,
        )
        readiness.state = OwnerReadinessState.OPENING_STORE
        await _listen(
            server,
            owner_settings,
            layout,
            jobs,
            sessions=sessions,
            on_ready=on_ready,
            prepare=prepare,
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
    prepare: Callable[[], Awaitable[None]],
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

    preparation_scope = anyio.CancelScope()

    async def prepare_until_shutdown() -> None:
        """Stop waiting for the preparation worker when the owner shuts down."""
        with preparation_scope:
            await prepare()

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
        group.start_soon(prepare_until_shutdown)

        idle_since: float | None = None
        while True:
            await anyio.sleep(_IDLE_POLL_SECONDS)
            if (
                guard.live_sessions()
                or jobs.running_jobs
                or (jobs.task_group is not None and await jobs.has_waiting_jobs())
            ):
                idle_since = None
                continue
            if idle_since is None:
                idle_since = time.monotonic()
            if time.monotonic() - idle_since >= owner_settings.idle_seconds:
                break

        _LOGGER.info("graph owner idle, stopping generation=%s", generation)
        remove_discovery(layout, generation)
        preparation_scope.cancel()
        uvicorn_server.should_exit = True
