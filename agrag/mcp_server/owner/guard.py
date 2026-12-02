"""ASGI guard that admits only the proxies that hold the owner's bearer token."""

import json
import secrets
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from agrag.mcp_server.sessions import MCP_SESSION_HEADER, SESSION_HEADER


_SESSION_HEADER = MCP_SESSION_HEADER.encode("ascii")
_DECLARATION_HEADER = SESSION_HEADER.encode("ascii")
_SESSION_TIMEOUT_SECONDS = 60.0

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


class OwnerGuard:
    """Check host, origin and bearer on every HTTP request before the app runs.

    The guard also records the MCP sessions that proxies hold open. A session
    ends when its proxy sends a DELETE, or when it has been silent for longer
    than the session timeout, so a crashed proxy does not keep the owner alive.
    Every request other than the health check must carry the session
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
    ) -> None:
        """Bind the guard to one owner's token, loopback port and generation.

        Args:
            app: The MCP application that serves the admitted requests.
            bearer: The token every request must present.
            port: The loopback port the owner listens on.
            generation: The owner generation the health check reports.
            on_session_closed: Called with the MCP session id when a session ends.
        """
        self._app = app
        self._bearer = f"Bearer {bearer}".encode("ascii")
        self._hosts = {
            f"127.0.0.1:{port}".encode("ascii"),
            f"localhost:{port}".encode("ascii"),
        }
        self._generation = generation
        self._on_session_closed = on_session_closed
        self._sessions: dict[str, float] = {}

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
        return len(self._sessions)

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
            body = json.dumps({"generation": self._generation}).encode("utf-8")
            await _respond(send, 200, body, content_type=b"application/json")
            return
        if _DECLARATION_HEADER not in headers:
            await _respond(send, 400, b"the session declaration is missing")
            return

        now = time.monotonic()
        session_id = headers.get(_SESSION_HEADER)
        if session_id is not None:
            key = session_id.decode("ascii")
            if scope["method"] == "DELETE":
                self._sessions.pop(key, None)
                self._on_session_closed(key)
            else:
                self._sessions[key] = now

        async def watched_send(message: MutableMapping[str, Any]) -> None:
            if message["type"] == "http.response.start" and scope["method"] == "POST":
                for name, value in message.get("headers", []):
                    if name.lower() == _SESSION_HEADER:
                        self._sessions[value.decode("ascii")] = time.monotonic()
            await send(message)

        await self._app(scope, receive, watched_send)


async def _respond(
    send: Send, status: int, body: bytes, *, content_type: bytes = b"text/plain"
) -> None:
    """Send a complete short response."""
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", content_type)],
        }
    )
    await send({"type": "http.response.body", "body": body})
