"""The stdio front that one client talks to and that forwards to the graph owner."""

import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AsyncExitStack
from pathlib import Path
from typing import IO, Any, TypeVar

import anyio
import anyio.abc
import anyio.to_thread
import httpx2
from mcp import Client
from mcp.client.session import ElicitationFnT
from mcp.client.streamable_http import streamable_http_client
from mcp.server import Server
from mcp.server.context import ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    InputRequiredResult,
    ListToolsResult,
    PaginatedRequestParams,
    RequestParamsMeta,
    TextContent,
)

from agrag import __version__
from agrag.graphdb.location import ensure_graph_dir
from agrag.mcp_server.confirm import supports_form_elicitation
from agrag.mcp_server.owner.elicitation import ElicitationRelay
from agrag.mcp_server.owner.layout import (
    OWNER_PROTOCOL_VERSION,
    Discovery,
    OwnerLayout,
    file_lock,
    owner_layout,
    read_discovery,
)
from agrag.mcp_server.sessions import OWNER_SESSION_HEADER, encode_declaration
from agrag.mcp_server.settings import McpServerSettings


_LOGGER = logging.getLogger(__name__)
# -P keeps the working directory off sys.path, so a project folder that holds
# its own agrag or numpy module cannot replace the owner's imports.
DEFAULT_OWNER_COMMAND: tuple[str, ...] = (
    sys.executable,
    "-P",
    "-m",
    "agrag.mcp_server.owner",
)
_SERVER_NAME = "agrag-evidence"
_READY_PREFIX = b"READY "
_READY_TIMEOUT_SECONDS = 60.0
_HEALTH_TIMEOUT_SECONDS = 5.0
_KEEP_ALIVE_SECONDS = 15.0
_WATCH_SECONDS = 2.0
_WATCH_MISSES = 2
_EXIT_WAIT_SECONDS = 3.0
_DRAIN_WAIT_SECONDS = 20.0
_LOCK_POLL_SECONDS = 0.05
_RESULT_UNKNOWN = (
    "result unknown: the graph owner stopped during this call, so it may or "
    "may not have run. Check the state before retrying the change."
)
_ResultT = TypeVar("_ResultT")


class OwnerUnavailableError(RuntimeError):
    """The graph owner could not be started, or does not accept this proxy."""


class _OwnerLostError(Exception):
    """The owner stopped answering while a call was in flight."""


def _owner_answers(discovery: Discovery) -> bool:
    """Report whether the owner named by a discovery record still answers.

    The check uses the owner's bearer and generation, so a record that names a
    newer owner does not vouch for an older one.
    """
    health = discovery.endpoint.removesuffix("/mcp") + "/healthz"
    try:
        with httpx2.Client(trust_env=False, timeout=_HEALTH_TIMEOUT_SECONDS) as http:
            response = http.get(
                health, headers={"Authorization": f"Bearer {discovery.bearer}"}
            )
    except httpx2.HTTPError:
        return False
    return (
        response.status_code == 200
        and response.json().get("generation") == discovery.generation
    )


class OwnerLink:
    """One proxy's connection to the graph owner, restarted when it stops.

    Each MCP client session runs in its own task inside the proxy's task group,
    because anyio requires a session to open and close in the same task. A call
    whose owner stops answering is cancelled.
    """

    def __init__(
        self,
        graph_dir: Path,
        owner_command: Sequence[str],
        declaration: str,
        *,
        protocol_version: int,
    ) -> None:
        """Bind the link to one canonical graph folder and an owner command.

        Args:
            graph_dir: The canonical graph folder the owner serves.
            owner_command: The command that starts the owner.
            declaration: The session declaration sent with every owner request.
            protocol_version: The owner protocol supported by this proxy.
        """
        self._graph_dir = graph_dir
        self._layout: OwnerLayout = owner_layout(graph_dir)
        self._command = tuple(owner_command)
        self._declaration = declaration
        self._protocol_version = protocol_version
        self._lock = anyio.Lock()
        self._group: anyio.abc.TaskGroup | None = None
        self._client: Client | None = None
        self._discovery: Discovery | None = None
        self._session_done: anyio.Event | None = None
        self._session_ended: anyio.Event | None = None
        self._child: subprocess.Popen[bytes] | None = None
        self._elicitation: ElicitationFnT | None = None

    def bind(self, group: anyio.abc.TaskGroup) -> None:
        """Run the client sessions inside this task group."""
        self._group = group

    async def client(self, *, elicitation: ElicitationFnT | None = None) -> Client:
        """Return the open client session, attaching to an owner when needed."""
        async with self._lock:
            if elicitation is not None and self._elicitation is None:
                self._elicitation = elicitation
                self._client = None
                self._discovery = None
                if self._session_done is not None:
                    self._session_done.set()
                if self._session_ended is not None:
                    with anyio.move_on_after(_HEALTH_TIMEOUT_SECONDS):
                        await self._session_ended.wait()
            if self._client is None:
                await self._attach()
            assert self._client is not None
            return self._client

    async def call(
        self,
        operation: Callable[[Client], Awaitable[_ResultT]],
        *,
        elicitation: ElicitationFnT | None = None,
    ) -> _ResultT:
        """Run one request on the owner.

        A request that fails while the owner still answers re-raises its
        error, since the owner is fine and the caller decides what to report.
        A request whose owner stops answering raises ``_OwnerLostError``.
        """
        client = await self.client(elicitation=elicitation)
        results: list[_ResultT] = []
        failures: list[Exception] = []

        async with anyio.create_task_group() as group:

            async def run_operation() -> None:
                try:
                    results.append(await operation(client))
                except Exception as error:
                    failures.append(error)
                finally:
                    group.cancel_scope.cancel()

            group.start_soon(run_operation)
            group.start_soon(self._watch_owner, group.cancel_scope)

        if results:
            return results[0]
        if failures and await self._owner_answers_now():
            raise failures[0]
        await self._drop(client)
        raise _OwnerLostError

    async def keep_alive(self) -> None:
        """Ping the owner so it knows this proxy is still connected."""
        while True:
            await anyio.sleep(_KEEP_ALIVE_SECONDS)
            client = self._client
            if client is None:
                continue
            try:
                with anyio.fail_after(_HEALTH_TIMEOUT_SECONDS):
                    await client.session.send_ping()
            except Exception:
                await self._drop(client)

    async def close(self) -> None:
        """Close the client session and wait for it to send its goodbye."""
        client = self._client
        if client is None:
            return
        await self._drop(client)
        ended = self._session_ended
        if ended is not None:
            with anyio.move_on_after(_HEALTH_TIMEOUT_SECONDS):
                await ended.wait()

    async def _owner_answers_now(self) -> bool:
        """Report whether the owner this link is attached to still answers."""
        if self._discovery is None:
            return False
        return await anyio.to_thread.run_sync(_owner_answers, self._discovery)

    async def _watch_owner(self, scope: anyio.CancelScope) -> None:
        """Cancel the call in ``scope`` once the owner has stopped answering."""
        misses = 0
        while misses < _WATCH_MISSES:
            await anyio.sleep(_WATCH_SECONDS)
            misses = 0 if await self._owner_answers_now() else misses + 1
        scope.cancel()

    async def _drop(self, client: Client) -> None:
        """End the session of ``client`` so the next request attaches again."""
        async with self._lock:
            if self._client is not client:
                return
            self._client = None
            self._discovery = None
            done, self._session_done = self._session_done, None
        if done is not None:
            done.set()

    async def _attach(self) -> None:
        """Open a client session to the owner, starting one when needed."""
        assert self._group is not None
        for attempt in range(2):
            discovery = await anyio.to_thread.run_sync(self._ensure_owner)
            done = anyio.Event()
            ended = anyio.Event()
            try:
                with anyio.fail_after(_HEALTH_TIMEOUT_SECONDS):
                    self._client = await self._group.start(
                        self._hold_session, discovery, done, ended
                    )
            except Exception as exc:
                if attempt:
                    raise OwnerUnavailableError(
                        "the graph owner could not open an MCP session"
                    ) from exc
                continue
            self._discovery = discovery
            self._session_done = done
            self._session_ended = ended
            return

    async def _hold_session(
        self,
        discovery: Discovery,
        done: anyio.Event,
        ended: anyio.Event,
        *,
        task_status: anyio.abc.TaskStatus[Client],
    ) -> None:
        """Keep one client session open until ``done`` is set.

        ``ended`` is set once the session has closed, including its goodbye to
        the owner.
        """
        started = False
        try:
            async with AsyncExitStack() as stack:
                http = await stack.enter_async_context(
                    httpx2.AsyncClient(
                        headers={
                            "Authorization": f"Bearer {discovery.bearer}",
                            OWNER_SESSION_HEADER: self._declaration,
                        },
                        trust_env=False,
                        timeout=None,
                    )
                )
                transport = streamable_http_client(discovery.endpoint, http_client=http)
                client = await stack.enter_async_context(
                    Client(
                        transport,
                        mode="legacy",
                        cache=None,
                        elicitation_callback=self._elicitation,
                    )
                )
                task_status.started(client)
                started = True
                await done.wait()
        except Exception:
            if not started:
                raise
            _LOGGER.exception("the session to the graph owner ended with an error")
        finally:
            ended.set()

    def _ensure_owner(self) -> Discovery:
        """Return a discovery record for a live owner, starting one if none runs.

        Runs under the startup lock, so two proxies that start together cannot
        start two owners. Wait for an exiting owner to release its lifetime lock
        before replacing discovery. An older owner drains under the same lock.
        """
        with file_lock(self._layout.startup_lock, blocking=True):
            deadline = time.monotonic() + _EXIT_WAIT_SECONDS
            draining = False
            while True:
                with file_lock(self._layout.owner_lock, blocking=False) as free:
                    if free:
                        break
                if not draining:
                    discovery = read_discovery(self._layout)
                    if discovery is not None and _owner_answers(discovery):
                        if discovery.protocol_version == self._protocol_version:
                            return discovery
                        if discovery.protocol_version > self._protocol_version:
                            version = (
                                discovery.package_version or discovery.protocol_version
                            )
                            raise OwnerUnavailableError(
                                "this agrag-mcp is older than the running owner "
                                f"({version}). To reconnect, upgrade this install or "
                                f"stop process {discovery.pid} named in "
                                f"{self._layout.discovery}."
                            )
                        self._request_drain(discovery)
                        draining = True
                        deadline = time.monotonic() + _DRAIN_WAIT_SECONDS
                if time.monotonic() >= deadline:
                    if draining:
                        raise OwnerUnavailableError(
                            "the graph owner did not finish restarting; retry"
                        )
                    raise OwnerUnavailableError(
                        "a graph owner still holds the graph and does not accept "
                        f"the bearer in {self._layout.discovery}; stop that owner "
                        "process, then retry"
                    )
                time.sleep(_LOCK_POLL_SECONDS)
            self._layout.discovery.unlink(missing_ok=True)
            return self._spawn()

    def _request_drain(self, discovery: Discovery) -> None:
        """Ask an older owner to finish its writes and release the graph."""
        control = discovery.endpoint.removesuffix("/mcp") + "/control/drain"
        try:
            with httpx2.Client(
                trust_env=False, timeout=_HEALTH_TIMEOUT_SECONDS
            ) as http:
                response = http.post(
                    control, headers={"Authorization": f"Bearer {discovery.bearer}"}
                )
                response.raise_for_status()
        except httpx2.HTTPError as exc:
            raise OwnerUnavailableError(
                f"owner process {discovery.pid} could not drain. Stop the process "
                f"named in {self._layout.discovery} and reconnect."
            ) from exc

    def _spawn(self) -> Discovery:
        """Start the owner process and wait for its READY line."""
        if self._child is not None:
            self._child.poll()
        environment = {**os.environ, "RELATE_GRAPH_DIR": str(self._graph_dir)}
        with self._layout.log.open("ab") as log:
            child = subprocess.Popen(
                self._command,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=log,
                start_new_session=sys.platform != "win32",
                creationflags=_detached_creation_flags(),
            )
        self._child = child
        assert child.stdout is not None
        line = _read_first_line(child.stdout, _READY_TIMEOUT_SECONDS)
        discovery = read_discovery(self._layout)
        if not line.startswith(_READY_PREFIX) or discovery is None:
            child.kill()
            child.stdout.close()
            child.wait()
            raise OwnerUnavailableError(
                f"the graph owner did not start; see {self._layout.log}"
            )
        child.stdout.close()
        if discovery.protocol_version != self._protocol_version:
            raise OwnerUnavailableError(
                "the graph owner speaks another protocol version"
            )
        return discovery


def _detached_creation_flags() -> int:
    """Return the process flags that keep the owner out of this console."""
    if sys.platform == "win32":
        return subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    return 0


def _read_first_line(stream: IO[bytes], timeout: float) -> bytes:
    """Return the first line a pipe delivers, or b"" when none arrives in time.

    ``select`` does not accept pipes on Windows, so the read runs on a thread.
    A read that times out stays blocked until the caller ends the process.
    """
    lines: list[bytes] = []
    reader = threading.Thread(
        target=lambda: lines.append(stream.readline()), daemon=True
    )
    reader.start()
    reader.join(timeout)
    return lines[0] if lines else b""


async def run_proxy(
    owner_command: Sequence[str] = DEFAULT_OWNER_COMMAND,
    *,
    protocol_version: int = OWNER_PROTOCOL_VERSION,
) -> None:
    """Serve one stdio client by forwarding its requests to the graph owner.

    The owner is started or attached before the client's first message is
    read, so a failure to start it stops the proxy with a message. The client's
    scope, identity, limits and working directory come from this process's
    settings and working directory, and every request carries them.

    Args:
        owner_command: The command that runs the graph owner. It inherits this
            process's environment with ``RELATE_GRAPH_DIR`` set to the graph.
        protocol_version: The owner protocol supported by this proxy.

    Raises:
        OwnerUnavailableError: The owner could not be started or attached.
    """
    declaration = encode_declaration(McpServerSettings(), Path.cwd())
    link = OwnerLink(
        ensure_graph_dir(),
        owner_command,
        declaration,
        protocol_version=protocol_version,
    )
    async with anyio.create_task_group() as group:
        link.bind(group)
        client = await link.client()
        relay = ElicitationRelay()
        server = Server(
            _SERVER_NAME,
            version=__version__,
            instructions=client.instructions,
            on_list_tools=_list_tools_handler(link, relay),
            on_call_tool=_call_tool_handler(link, relay),
        )
        group.start_soon(link.keep_alive)
        try:
            async with stdio_server() as (read_stream, write_stream):
                await server.run(
                    read_stream,
                    write_stream,
                    server.create_initialization_options(),
                )
        finally:
            await link.close()
            group.cancel_scope.cancel()


def _list_tools_handler(
    link: OwnerLink, relay: ElicitationRelay
) -> Callable[
    [ServerRequestContext[Any], PaginatedRequestParams | None],
    Awaitable[ListToolsResult],
]:
    """Return the handler that lists the owner's tools for the proxy's client."""

    async def list_tools(
        ctx: ServerRequestContext[Any], params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        cursor = params.cursor if params is not None else None
        callback = (
            relay.request
            if supports_form_elicitation(ctx.session.client_capabilities)
            else None
        )
        return await link.call(
            lambda client: client.list_tools(cursor=cursor), elicitation=callback
        )

    return list_tools


def _call_tool_handler(
    link: OwnerLink, relay: ElicitationRelay
) -> Callable[
    [ServerRequestContext[Any, Any], CallToolRequestParams],
    Awaitable[CallToolResult | InputRequiredResult],
]:
    """Return the handler that forwards tool calls to the owner."""

    async def call_tool(
        ctx: ServerRequestContext[Any, Any], params: CallToolRequestParams
    ) -> CallToolResult | InputRequiredResult:
        callback = (
            relay.request
            if supports_form_elicitation(ctx.session.client_capabilities)
            else None
        )

        async def send(meta: RequestParamsMeta) -> CallToolResult:
            """Forward the tool call with the relay's correlation metadata."""
            return await link.call(
                lambda client: client.call_tool(
                    params.name, params.arguments, meta=meta
                ),
                elicitation=callback,
            )

        try:
            return await relay.forward(ctx, params, send)
        except _OwnerLostError:
            return CallToolResult(
                is_error=True, content=[TextContent(type="text", text=_RESULT_UNKNOWN)]
            )

    return call_tool
