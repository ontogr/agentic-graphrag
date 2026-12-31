"""Start an installed MCP server over stdio and list its tools.

Usage: ``python mcp_smoke.py <server command> [args...]``. The server runs in an
empty temporary folder. The script exits non-zero when the server does not answer
``initialize`` or lists no tools, and prints the graph owner's log.
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path


TIMEOUT_SECONDS = 600


def main(command: list[str]) -> None:
    """Run ``initialize`` and ``tools/list`` against ``command``."""
    # The graph owner can still be writing when the folder is removed.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        server = subprocess.Popen(
            command,
            cwd=folder,
            env={
                **os.environ,
                "XDG_RUNTIME_DIR": folder,
                "MCP_OWNER_IDLE_SECONDS": "1",
            },
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        stdin, stdout = server.stdin, server.stdout
        if stdin is None or stdout is None:
            raise SystemExit("the server process has no stdio pipes")
        timer = threading.Timer(TIMEOUT_SECONDS, server.kill)
        # A failed check must not wait for the timer before the script exits.
        timer.daemon = True
        timer.start()

        def send(message: dict) -> None:
            stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            stdin.flush()

        def receive(request_id: int) -> dict:
            for line in stdout:
                message = json.loads(line)
                if message.get("id") == request_id:
                    if "result" in message:
                        return message["result"]
                    print(message.get("error"), file=sys.stderr)
                    break
            for log in Path(folder).rglob("owner.log"):
                print(log.read_text(), file=sys.stderr)
            raise SystemExit(f"the server did not answer request {request_id}")

        send(
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "smoke", "version": "0"},
                },
            }
        )
        info = receive(1)["serverInfo"]
        send({"method": "notifications/initialized"})
        send({"id": 2, "method": "tools/list"})
        tools = receive(2)["tools"]
        if not tools:
            raise SystemExit("the server listed no tools")
        print(f"{info['name']} {info['version']}: {len(tools)} tools")

        stdin.close()
        server.wait(timeout=60)


if __name__ == "__main__":
    main(sys.argv[1:])
