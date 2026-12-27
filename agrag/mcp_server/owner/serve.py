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
from collections.abc import AsyncGenerator, Awaitable, Callable
from concurrent.futures import Future
from contextlib import asynccontextmanager
from functools import partial

import anyio
import uvicorn
from anyio.abc import TaskGroup, TaskStatus
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Mount
from starlette.types import Receive, Scope, Send

from agrag import __version__
from agrag.common.data_models.owner_readiness import OwnerReadiness, OwnerReadinessState
from agrag.embedding.base import Embedder
from agrag.embedding.readiness import ModelPreparationError, ModelReadiness
from agrag.evidence.rerank import CrossEncoderReranker, reranker_from_settings
from agrag.graphdb import build_graph_store
from agrag.graphdb.location import ensure_graph_dir
from agrag.ingestion.errors import GraphNeedsRebuildError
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
from agrag.mcp_server.sessions import OWNER_SESSION_HEADER, SessionRegistry
from agrag.mcp_server.settings import McpProfile, McpServerSettings
from agrag.retrieval.settings import RetrievalSettings
from agrag.vectordb import build_vector_store
from agrag.vectordb.errors import VectorPlacementError
from agrag.vectordb.placement import PROBE_TEXT, validate_placement


_LOGGER = logging.getLogger(__name__)
_EXIT_INVALID_SETTINGS = 2
_EXIT_ALREADY_RUNNING = 3
_IDLE_POLL_SECONDS = 0.5
_STARTUP_POLL_SECONDS = 0.05
_DRAIN_TIMEOUT_SECONDS = 15.0


def run_owner_process(
    embedder: Embedder,
    *,
    prepare_model: Callable[[], ModelReadiness],
    protocol_version: int = OWNER_PROTOCOL_VERSION,
    on_idle: Callable[[str], Awaitable[None]] | None = None,
) -> None:
    """Run the owner for the graph in ``RELATE_GRAPH_DIR`` until it goes idle.

    Logs go to stderr. Once the owner publishes its discovery record, it writes
    one ``READY`` line to stdout and then discards everything else on stdout,
    so a proxy that started it can read the handshake and then close the pipe.

    Args:
        embedder: Embeds queries and documents for the graph.
        prepare_model: Downloads and verifies the model in a worker thread.
        protocol_version: The protocol version published in discovery.
        on_idle: Optional callback at the idle decision and after discovery removal.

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
            protocol_version=protocol_version,
            on_idle=on_idle,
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
    protocol_version: int = OWNER_PROTOCOL_VERSION,
    on_idle: Callable[[str], Awaitable[None]] | None = None,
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
        retrieval_settings: Retrieval configuration for theme search.
        reranker: Optional cross-encoder for hybrid search.
        on_ready: Called once the discovery record is published.
        protocol_version: The protocol version published in discovery.
        on_idle: Optional callback at the idle decision and after discovery removal.

    Raises:
        SystemExit: Another owner already holds the graph.
    """
    graph_dir = ensure_graph_dir()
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
            protocol_version=protocol_version,
            on_idle=on_idle,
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


async def _serve_graph(  # noqa: PLR0915
    settings: McpServerSettings,
    owner_settings: OwnerSettings,
    embedder: Embedder,
    layout: OwnerLayout,
    *,
    prepare_model: Callable[[], ModelReadiness],
    retrieval_settings: RetrievalSettings,
    reranker: CrossEncoderReranker | None,
    on_ready: Callable[[Discovery], None],
    protocol_version: int,
    on_idle: Callable[[str], Awaitable[None]] | None,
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
    graph = GraphSlot(
        store,
        embedder,
        vectors,
        extractor=None,
        before_write=partial(jobs.require_writes, allow_job=True),
    )

    async def resume(handle: JobHandle) -> None:
        """Open the graph under the job lease so it can resume document runs."""
        await handle.progress("resuming document runs")
        try:
            await graph.open()
        except GraphNeedsRebuildError as error:
            _LOGGER.warning("%s", error)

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
                record_placement_if_missing=False,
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
            if jobs.draining:
                return
            readiness.cause = str(exc)
            readiness.state = OwnerReadinessState.PLACEMENT_MISMATCH
        except Exception as exc:
            if jobs.draining:
                return
            readiness.cause = str(exc)
            readiness.state = OwnerReadinessState.FAILED
            _LOGGER.exception("Could not prepare the embedding model")
        if not jobs.draining and (error := readiness.embedding_error) is not None:
            await jobs.fail_waiting(error)

    try:
        if vectors is not None:
            await vectors.initialize()

        def build(profile: McpProfile) -> MCPServer:
            return build_server(
                store,
                OwnerEmbedder(embedder, readiness),
                settings.model_copy(update={"profile": profile}),
                vector_store=vectors,
                retrieval_settings=retrieval_settings,
                reranker=reranker,
                jobs=jobs,
                sessions=sessions,
                graph_slot=graph,
            )

        readiness.state = OwnerReadinessState.OPENING_STORE
        await _listen(
            build,
            owner_settings,
            layout,
            jobs,
            sessions=sessions,
            on_ready=on_ready,
            prepare=prepare,
            protocol_version=protocol_version,
            on_idle=on_idle,
        )
    finally:
        if vectors is not None:
            await vectors.close()
        await store.close()


def _profile_app(
    build: Callable[[McpProfile], MCPServer], sessions: SessionRegistry
) -> Starlette:
    """Return an app that sends each request to the server of its declared profile.

    Each server has its own HTTP session manager and knows only the MCP sessions
    that it opened. A session that declares another profile later finds no session
    on that server and is refused. A declaration that cannot be read is refused
    too, so no request reaches the full profile by accident.

    The full server starts with the app and runs the jobs. A server takes long
    enough to build that building all of them would delay the first listing, so
    each other server starts when the first session of its profile arrives.
    """
    apps: dict[McpProfile, Starlette] = {}
    running: list[TaskGroup] = []
    starting = anyio.Lock()
    closing = anyio.Event()
    header = OWNER_SESSION_HEADER.encode("ascii")

    async def run(
        profile: McpProfile,
        *,
        task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED,
    ) -> None:
        app = build(profile).streamable_http_app(
            session_idle_timeout=None, host="127.0.0.1"
        )
        async with app.router.lifespan_context(app):
            apps[profile] = app
            task_status.started()
            await closing.wait()

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncGenerator[None]:
        async with anyio.create_task_group() as group:
            running.append(group)
            await group.start(run, "full")
            try:
                yield
            finally:
                closing.set()

    async def route(scope: Scope, receive: Receive, send: Send) -> None:
        try:
            declaration = dict(scope["headers"])[header].decode("ascii")
            profile = sessions.profile(declaration)
        except (ToolError, UnicodeDecodeError):
            response = PlainTextResponse(
                "the session declaration is not valid", status_code=400
            )
            await response(scope, receive, send)
            return
        async with starting:
            if profile not in apps:
                await running[0].start(run, profile)
        await apps[profile](scope, receive, send)

    return Starlette(lifespan=lifespan, routes=[Mount("/", app=route)])


async def _listen(
    build: Callable[[McpProfile], MCPServer],
    owner_settings: OwnerSettings,
    layout: OwnerLayout,
    jobs: JobManager,
    *,
    sessions: SessionRegistry,
    on_ready: Callable[[Discovery], None],
    prepare: Callable[[], Awaitable[None]],
    protocol_version: int,
    on_idle: Callable[[str], Awaitable[None]] | None,
) -> None:
    """Serve the MCP app on a loopback port until the owner goes idle."""
    bearer = secrets.token_urlsafe(32)
    generation = uuid.uuid4().hex
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    drain_requested = anyio.Event()

    def drain() -> None:
        """Close write admission and wake the owner shutdown loop."""
        jobs.begin_drain()
        drain_requested.set()

    guard = OwnerGuard(
        _profile_app(build, sessions),
        bearer=bearer,
        port=port,
        generation=generation,
        on_session_closed=sessions.forget,
        on_drain=drain,
    )
    uvicorn_server = uvicorn.Server(
        uvicorn.Config(
            guard, log_config=None, lifespan="on", timeout_graceful_shutdown=2
        )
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
            protocol_version=protocol_version,
            package_version=__version__,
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

        await _wait_for_shutdown(
            guard,
            jobs,
            drain_requested,
            idle_seconds=owner_settings.idle_seconds,
            on_idle=on_idle,
        )
        remove_discovery(layout, generation)
        if on_idle is not None and not jobs.draining:
            await on_idle("closing")
        _LOGGER.info("graph owner stopping generation=%s", generation)
        preparation_scope.cancel()
        uvicorn_server.should_exit = True


async def _wait_for_shutdown(
    guard: OwnerGuard,
    jobs: JobManager,
    drain_requested: anyio.Event,
    *,
    idle_seconds: float,
    on_idle: Callable[[str], Awaitable[None]] | None,
) -> None:
    """Close session admission once the owner is idle or has drained."""
    idle_since: float | None = None
    while not jobs.draining:
        with anyio.move_on_after(_IDLE_POLL_SECONDS):
            await drain_requested.wait()
        if jobs.draining:
            break
        if (
            guard.live_sessions()
            or jobs.active_writes
            or (jobs.task_group is not None and await jobs.has_waiting_jobs())
        ):
            idle_since = None
            continue
        if idle_since is None:
            idle_since = time.monotonic()
        if time.monotonic() - idle_since < idle_seconds:
            continue
        if on_idle is not None:
            await on_idle("idle")
        if not jobs.draining and await guard.close_admission(idle=True):
            return
        idle_since = None

    with anyio.move_on_after(_DRAIN_TIMEOUT_SECONDS) as drain_scope:
        while jobs.active_writes:
            await anyio.sleep(_STARTUP_POLL_SECONDS)
    if drain_scope.cancel_called and jobs.task_group is not None:
        jobs.task_group.cancel_scope.cancel()
    await guard.close_admission(idle=False)
