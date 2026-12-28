"""Fake uv, codex and claude executables for the setup command tests.

The fakes keep their state in the client configuration directory the test
names, and they refuse duplicates the way the real client CLIs do. The fake uv
reports the tool bin directory named by ``UV_TOOL_BIN_DIR``, and it refuses to
report one when the variable is unset.
"""

import sys
from pathlib import Path

import pytest

from agrag.mcp_server.__main__ import main


_FAKE_UV = """
import os, sys
from pathlib import Path
args = sys.argv[1:]
if args[:2] == ["tool", "install"]:
    package, = [arg for arg in args[2:] if not arg.startswith("-")]
    bin_dir = os.environ.get("UV_TOOL_BIN_DIR")
    if bin_dir and Path(bin_dir, "agrag-mcp").exists() and "--force" not in args:
        sys.exit("Executable already exists: agrag-mcp (use `--force` to overwrite)")
    Path(sys.argv[0]).with_name("installed-package").write_text(package)
elif args == ["tool", "dir", "--bin"]:
    if "UV_TOOL_BIN_DIR" not in os.environ:
        sys.exit(2)
    print(os.environ["UV_TOOL_BIN_DIR"])
else:
    sys.exit(2)
"""

_FAKE_CODEX = """
import json, os, sys
from pathlib import Path
state = Path(os.environ["CODEX_HOME"]) / "mcp.json"
servers = json.loads(state.read_text(encoding="utf-8"))
args = sys.argv[1:]
if args[:2] == ["mcp", "add"]:
    command = args[args.index("--") + 1 :]
    servers[args[2]] = {"command": command[0], "args": command[1:]}
elif args[:2] == ["mcp", "remove"]:
    servers.pop(args[2], None)
else:
    sys.exit(2)
state.write_text(json.dumps(servers, indent=2, sort_keys=True), encoding="utf-8")
"""

_FAKE_CLAUDE = """
import json, os, sys
from pathlib import Path
state = Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".claude.json"
config = json.loads(state.read_text(encoding="utf-8"))
servers = config.setdefault("mcpServers", {})
args = sys.argv[1:]
if args[:2] == ["mcp", "add"]:
    name = args[args.index("--") - 1]
    if name in servers:
        print(f"MCP server {name} already exists in user config")
        sys.exit(1)
    command = args[args.index("--") + 1 :]
    servers[name] = {
        "type": "stdio",
        "command": command[0],
        "args": command[1:],
        "env": {},
    }
elif args[:2] == ["mcp", "remove"]:
    if args[2] not in servers:
        print(f'No MCP server named "{args[2]}" in user scope')
        sys.exit(1)
    del servers[args[2]]
else:
    sys.exit(2)
state.write_text(json.dumps(config, indent=2), encoding="utf-8")
"""


def write_executable(path: Path, body: str) -> None:
    """Write a Python script that runs with the interpreter running the tests."""
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)


def write_fake_clis(bin_dir: Path) -> None:
    """Write the fake uv, codex and claude executables into one directory."""
    write_executable(bin_dir / "uv", _FAKE_UV)
    write_executable(bin_dir / "codex", _FAKE_CODEX)
    write_executable(bin_dir / "claude", _FAKE_CLAUDE)


def run_setup(client: str, monkeypatch: pytest.MonkeyPatch, *more: str) -> None:
    """Run the command as ``agentic-graphrag setup <client>`` and expect success."""
    monkeypatch.setattr(sys, "argv", ["agentic-graphrag", "setup", client, *more])
    with pytest.raises(SystemExit) as raised:
        main()
    assert raised.value.code == 0
