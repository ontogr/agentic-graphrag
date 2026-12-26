"""Run the MCP server and copy its stdout bytes to a log file.

The stdio client reads the protocol from this process's stdout, so every byte
the server writes is forwarded unchanged. The copy in the log file lets a test
check each line of the server's stdout after the session. Usage:
``python _stdio_tee.py LOG_PATH``. The server uses the evidence corpus embedder
with the environment of this process.
"""

import io
import subprocess
import sys
import threading

import anyio
from mcp.server import MCPServer

from agrag.graphdb import build_graph_store
from agrag.graphdb.base import GraphStore
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder


_CHUNK_BYTES = 65536


def _feed_stdin(child: subprocess.Popen[bytes]) -> None:
    """Forward this process's stdin to the server until the client closes it."""
    stdin = child.stdin
    if stdin is None:
        raise RuntimeError("Child process stdin was not opened")
    source = sys.stdin.buffer
    if not isinstance(source, io.BufferedReader):
        raise RuntimeError("The stdio client must use a buffered pipe")
    try:
        for chunk in iter(lambda: source.read1(_CHUNK_BYTES), b""):
            stdin.write(chunk)
            stdin.flush()
    except (BrokenPipeError, OSError):
        pass
    finally:
        stdin.close()


async def _serve(server: MCPServer, store: GraphStore) -> None:
    """Serve over stdio, then close the store in the same event loop.

    The store opens its driver inside the server's event loop, so it has to
    close in that loop too.
    """
    try:
        await server.run_stdio_async()
    finally:
        await store.close()


def main() -> None:
    """Forward the protocol in both directions and exit with the server's code."""
    log_path = sys.argv[1]
    child = subprocess.Popen(
        [sys.executable, __file__, "--serve"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    stdout = child.stdout
    if not isinstance(stdout, io.BufferedReader):
        raise RuntimeError("Child process stdout must be a buffered pipe")
    threading.Thread(target=_feed_stdin, args=(child,), daemon=True).start()
    with open(log_path, "wb") as log:
        for chunk in iter(lambda: stdout.read1(_CHUNK_BYTES), b""):
            log.write(chunk)
            log.flush()
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
    sys.exit(child.wait())


if __name__ == "__main__":
    if sys.argv[1:] == ["--serve"]:
        settings = McpServerSettings()
        store = build_graph_store(settings.graph_store)
        server = build_server(store, BagOfWordsEmbedder(), settings)
        anyio.run(_serve, server, store)
    else:
        main()
