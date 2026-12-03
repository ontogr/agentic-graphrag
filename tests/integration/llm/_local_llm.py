"""A local OpenAI-compatible server for the LLM span tests.

Adapted from the ``baml_collector_spike.py`` component test: the path prefix
picks the response mode, so a test can serve a fixed reply, a rate-limit, or a
server error with real HTTP traffic and no network access. The real BAML
runtime and a real ``ChatOpenAI`` both talk to it, so nothing below the HTTP
boundary is mocked.
"""

import json
import select
import socket
import threading
import time
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


SECRET = "sk-span-contract-sentinel-key"

# The counts the fake endpoint reports, so a test can assert exact token
# attributes on a real span.
PROMPT_TOKENS = 11
COMPLETION_TOKENS = 7

# How many requests the "flaky" mode fails before it serves, so a test can
# drive a real BAML retry over real HTTP.
_FLAKY_FAILURES = 2
# How many requests the "rate-limited" mode answers with HTTP 429 before it
# serves, so a test can drive the provider library's own retry on rate limits.
_RATE_LIMITED_FAILURES = 3
_SLOW_FIRST_SECONDS = 0.3
_STALL_FIRST_SECONDS = 1.2


class _LocalServer(ThreadingHTTPServer):
    """A local model server that records requests and connection probes."""

    received: list[dict[str, Any]]
    closed_connections: list[bool]
    probe_complete: threading.Event


def _reply_for(mode: str) -> str:
    """Return reply text that satisfies the BAML function for that mode.

    ``flaky`` fails before it serves, and serves the ``extract`` reply when it
    does, so a retry test drives the extraction function.
    """
    return {
        "html": "<html>Bad Gateway</html>",
        "extract": "[]",
        "slow-first": "[]",
        "stall-first": "[]",
        "408-first": "[]",
        "verify": "[]",
        "community": json.dumps(
            [
                {
                    "community_number": 1,
                    "title": "Stub Title",
                    "summary": "Stub summary",
                    "rating": 5,
                    "rating_explanation": "stub",
                    "findings": [],
                }
            ]
        ),
        "flaky": "[]",
        "rate-limited": "served after retries",
    }.get(mode, "merged description")


class _Handler(BaseHTTPRequestHandler):
    """Answer chat completions according to the mode in the request path."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        """Stay quiet; pytest captures stderr."""

    def do_POST(self) -> None:  # noqa: N802
        """Serve the reply the path prefix names."""
        mode = self.path.split("/")[1]
        length = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        server = self.server
        if not isinstance(server, _LocalServer):
            raise RuntimeError("The model handler requires a local model server")
        received = server.received
        received.append(body)
        attempts = len(received)
        if mode == "slow-first" and attempts == 1:
            time.sleep(_SLOW_FIRST_SECONDS)
            readable, _, _ = select.select([self.connection], [], [], 0)
            closed = bool(
                readable
                and self.connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
                == b""
            )
            server.closed_connections.append(closed)
            server.probe_complete.set()
        if mode == "stall-first" and attempts == 1:
            time.sleep(_STALL_FIRST_SECONDS)
        if mode == "408-first" and attempts == 1:
            payload = json.dumps({"error": {"message": "request timeout"}}).encode()
            self.send_response(408)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if mode == "500":
            payload = json.dumps({"error": {"message": "boom"}}).encode()
            self.send_response(500)
        elif mode == "rate-limited" and attempts <= _RATE_LIMITED_FAILURES:
            payload = json.dumps({"error": {"message": "rate limited"}}).encode()
            self.send_response(429)
        elif mode == "flaky" and attempts <= _FLAKY_FAILURES:
            # Fail the first requests of this server, then serve, so a test can
            # drive a real retry through BAML over real HTTP.
            payload = json.dumps({"error": {"message": "try again"}}).encode()
            self.send_response(500)
        else:
            reply: dict[str, Any] = {
                "id": "x",
                "object": "chat.completion",
                "created": 0,
                # A served name that differs from the requested one, so a test
                # can tell which of the two the span recorded.
                "model": f"{body.get('model')}-served",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": _reply_for(mode)},
                        "finish_reason": "stop",
                    }
                ],
            }
            if mode != "nousage":
                reply["usage"] = {
                    "prompt_tokens": PROMPT_TOKENS,
                    "completion_tokens": COMPLETION_TOKENS,
                    "total_tokens": PROMPT_TOKENS + COMPLETION_TOKENS,
                }
            payload = json.dumps(reply).encode()
            self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        with suppress(BrokenPipeError):
            self.wfile.write(payload)


class LocalLLM:
    """A running fake endpoint and the client registry pointing at it."""

    def __init__(self) -> None:
        """Start the server on an ephemeral port."""
        self._server = _LocalServer(("127.0.0.1", 0), _Handler)
        self._server.received = []
        self._server.closed_connections = []
        self._server.probe_complete = threading.Event()
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        """Return the server root, without a mode prefix."""
        return f"http://127.0.0.1:{self.port}"

    def url(self, mode: str = "ok") -> str:
        """Return the OpenAI-compatible base URL serving that mode."""
        return f"{self.base_url}/{mode}/v1"

    @property
    def received(self) -> list[dict[str, Any]]:
        """Return every request body the server saw, in order."""
        return self._server.received

    @property
    def closed_connections(self) -> list[bool]:
        """Return whether the client closed each probed slow request socket."""
        return self._server.closed_connections

    def wait_for_connection_probe(self, timeout: float) -> bool:
        """Wait until the slow request's client socket has been probed."""
        return self._server.probe_complete.wait(timeout)

    def close(self) -> None:
        """Stop the server and release its port."""
        self._server.shutdown()
        self._server.server_close()


def registry(base_url: str, *, name: str = "primary") -> Any:
    """Return a BAML client registry with one client at the given URL.

    Args:
        base_url: The OpenAI-compatible base URL the client should call.
        name: The client name, so a test can tell clients apart.

    Returns:
        A ``ClientRegistry`` with one ``openai-generic`` client as primary.
    """
    from baml_py import ClientRegistry  # noqa: PLC0415

    client_registry = ClientRegistry()
    client_registry.add_llm_client(
        name=name,
        provider="openai-generic",
        options={
            "base_url": base_url,
            "model": "requested-model",
            "api_key": SECRET,
        },
    )
    client_registry.set_primary(name)
    return client_registry


def fallback_registry(local: LocalLLM) -> Any:
    """Return a registry whose primary fails and whose fallback serves.

    BAML only tries the second client when a composite client composes them
    under a fallback strategy, so both are registered and a composite is made
    primary.
    """
    from baml_py import ClientRegistry  # noqa: PLC0415

    client_registry = ClientRegistry()
    for name, mode in (("primary", "500"), ("secondary", "ok")):
        client_registry.add_llm_client(
            name=name,
            provider="openai-generic",
            options={
                "base_url": local.url(mode),
                "model": "requested-model",
                "api_key": SECRET,
            },
        )
    client_registry.add_llm_client(
        name="_composite",
        provider="fallback",
        options={"strategy": ["primary", "secondary"]},
    )
    client_registry.set_primary("_composite")
    return client_registry


def env_for(local: LocalLLM, monkeypatch: Any, mode: str = "ok") -> None:
    """Point the env-backed settings at the fake endpoint.

    Args:
        local: The running fake endpoint.
        monkeypatch: The active pytest monkeypatch fixture.
        mode: The response mode the base URL selects.
    """
    monkeypatch.setenv("LLM_BASE_URL", local.url(mode))
    monkeypatch.setenv("LLM_MODEL_NAME", "requested-model")
    monkeypatch.setenv("LLM_API_KEY", SECRET)


def dead_base_url() -> str:
    """Return a base URL on a port nothing listens on."""
    import socket  # noqa: PLC0415

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}/ok/v1"


def span_tree_path(name: str) -> Path:
    """Return the artifact path for a captured span tree."""
    root = Path(__file__).resolve().parents[3]
    directory = root / "reports" / "llm"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / name


def write_span_tree(path: Path, spans: Any) -> None:
    """Write the captured span tree artifact, verifying the round trip.

    The prompt and response bodies stay out of the artifact, which is checked
    into a report directory; the span names, parents, statuses and non-text
    attributes are what a reader needs.
    """
    payload: dict[str, Any] = {
        "spans": [
            {
                "id": f"{span.context.span_id:016x}",
                "parent": f"{span.parent.span_id:016x}" if span.parent else None,
                "name": span.name,
                "kind": (span.attributes or {}).get("openinference.span.kind"),
                "status": span.status.status_code.name,
                "attributes": {
                    key: value
                    for key, value in (span.attributes or {}).items()
                    if key not in ("input.value", "output.value")
                },
            }
            for span in spans
        ]
    }
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    assert json.loads(path.read_text()) == payload
