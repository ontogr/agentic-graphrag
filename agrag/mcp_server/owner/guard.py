"""ASGI guard that admits only the proxies that hold the owner's bearer token."""

import json
import secrets
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

import anyio

from agrag.mcp_server.sessions import MCP_SESSION_HEADER, OWNER_SESSION_HEADER


_MCP_SESSION_HEADER = MCP_SESSION_HEADER.encode("ascii")
_DECLARATION_HEADER = OWNER_SESSION_HEADER.encode("ascii")
_SESSION_TIMEOUT_SECONDS = 60.0

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


class OwnerGuard:
    """Check host, origin and bearer on every HTTP request before the app runs.

    The guard also records the MCP sessions that proxies hold open. A session
    ends when its proxy sends a DELETE, or when it has been silent for longer
    than the session timeout, so a crashed proxy does not keep the owner alive.
    Every MCP request must carry the session
    declaration that the proxy sends.
    """

    def __init__(
        self,
        app: Any,
        *,
        bearer: str,
        port: int,
        generation: str,
        on_session_closed: Callable[[str], None],
        on_drain: Callable[[], None],
    ) -> None:
        """Bind the guard to one owner's token, loopback port and generation.

        Args:
            app: The MCP application that serves the admitted requests.
            bearer: The token every request must present.
            port: The loopback port the owner listens on.
            generation: The owner generation the health check reports.
            on_session_closed: Called with the MCP session id when a session ends.
            on_drain: Stop accepting new mutations on the current owner.
        """
        self._app = app
        self._bearer = f"Bearer {bearer}".encode("ascii")
        self._hosts = {
            f"127.0.0.1:{port}".encode("ascii"),
            f"localhost:{port}".encode("ascii"),
        }
        self._generation = generation
        self._on_session_closed = on_session_closed
        self._on_drain = on_drain
        self._sessions: dict[str, float] = {}
        self._opening = 0
        self._closing = False
        self._lock = anyio.Lock()

    def live_sessions(self) -> int:
        """Return the number of MCP sessions that have not expired."""
        now = time.monotonic()
        expired = [
            session_id
            for session_id, seen in self._sessions.items()
            if now - seen > _SESSION_TIMEOUT_SECONDS
        ]
        for session_id in expired:
            del self._sessions[session_id]
            self._on_session_closed(session_id)
        return len(self._sessions) + self._opening

    async def close_admission(self, *, idle: bool) -> bool:
        """Close the server to new sessions, or keep it open if one arrived."""
        async with self._lock:
            self._closing = True
            if idle and self.live_sessions():
                self._closing = False
                return False
            return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer or forward one ASGI message, refusing unauthenticated requests."""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        headers = dict(scope["headers"])
        if headers.get(b"host") not in self._hosts or b"origin" in headers:
            await _respond(send, 403, b"forbidden")
            return
        if not secrets.compare_digest(headers.get(b"authorization", b""), self._bearer):
            await _respond(send, 401, b"unauthorized")
            return
        if scope["path"] == "/healthz" and scope["method"] == "GET":
            if self._closing:
                await _respond(send, 503, b"closing")
            else:
                body = json.dumps({"generation": self._generation}).encode("utf-8")
                await _respond(send, 200, body, content_type=b"application/json")
            return
        if scope["path"] == "/control/drain" and scope["method"] == "POST":
            self._on_drain()
            await _respond(send, 202, b"draining")
            return
        if _DECLARATION_HEADER not in headers:
            await _respond(send, 400, b"the session declaration is missing")
            return

        await self._serve_mcp(scope, receive, send, headers.get(_MCP_SESSION_HEADER))

    async def _serve_mcp(
        self, scope: Scope, receive: Receive, send: Send, session_id: bytes | None
    ) -> None:
        """Keep session admission and registration in sync with owner shutdown."""
        opening = session_id is None and scope["method"] == "POST"
        async with self._lock:
            refused = opening and self._closing
            if opening and not refused:
                self._opening += 1
            if session_id is not None:
                key = session_id.decode("ascii")
                if scope["method"] == "DELETE":
                    self._sessions.pop(key, None)
                    self._on_session_closed(key)
                else:
                    self._sessions[key] = time.monotonic()
        if refused:
            await _respond(send, 503, b"closing")
            return

        async def watched_send(message: MutableMapping[str, Any]) -> None:
            if message["type"] == "http.response.start" and scope["method"] == "POST":
                for name, value in message.get("headers", []):
                    if name.lower() == _MCP_SESSION_HEADER:
                        async with self._lock:
                            self._sessions[value.decode("ascii")] = time.monotonic()
            await send(message)

        try:
            await self._app(scope, receive, watched_send)
        finally:
            if opening:
                self._opening -= 1


async def _respond(
    send: Send, status: int, body: bytes, *, content_type: bytes = b"text/plain"
) -> None:
    """Send a complete short response."""
    headers = [(b"content-type", content_type)]
    if status == 503:
        headers.append((b"retry-after", b"1"))
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": headers,
        }
    )
    await send({"type": "http.response.body", "body": body})
