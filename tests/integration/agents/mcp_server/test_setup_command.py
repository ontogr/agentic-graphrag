"""Integration tests for ``setup codex`` and ``setup claude``.

The PATH holds only fake executables for ``uv``, ``codex`` and ``claude``, so no
real installer or client configuration is touched. Each fake keeps its state in
a temporary directory and refuses duplicates the way the real client CLI does.
"""

import importlib.metadata
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from agrag.mcp_server.__main__ import main


_FAKE_UV = """
import json, os, sys
log = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "uv-calls.jsonl")
with open(log, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\\n")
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

_OTHER_CODEX_SERVER = {"other": {"command": "other-tool", "args": ["--serve"]}}
_OTHER_CLAUDE_SERVER = {
    "other": {"type": "stdio", "command": "other-tool", "args": [], "env": {}}
}


def _write_executable(path: Path, body: str) -> None:
    """Write a Python script that runs with the interpreter running the tests."""
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)


def _run_setup(client: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the command as ``agentic-graphrag setup <client>`` and expect success."""
    monkeypatch.setattr(sys, "argv", ["agentic-graphrag", "setup", client])
    with pytest.raises(SystemExit) as raised:
        main()
    assert raised.value.code == 0


def _expected_install_arguments() -> list[str]:
    """Return the uv tool install arguments for the running package version."""
    version = importlib.metadata.version("agentic-graphrag")
    return ["tool", "install", "--force", f"agentic-graphrag[mcp]=={version}"]


@pytest.fixture
def fake_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put fake uv, codex and claude executables first on PATH and nothing else."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_executable(bin_dir / "uv", _FAKE_UV)
    _write_executable(bin_dir / "codex", _FAKE_CODEX)
    _write_executable(bin_dir / "claude", _FAKE_CLAUDE)
    monkeypatch.setenv("PATH", str(bin_dir))
    return bin_dir


def _uv_calls(bin_dir: Path) -> list[list[str]]:
    """Return every argument list the fake uv received."""
    log = bin_dir / "uv-calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


class TestSetupCodex:
    """``setup codex`` registers the server and keeps other Codex servers."""

    def test_registers_the_server_and_keeps_other_entries_on_repeat(
        self,
        fake_bin: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The first and second runs leave the same Codex configuration."""
        codex_home = tmp_path / "codex-home"
        codex_home.mkdir()
        state = codex_home / "mcp.json"
        state.write_text(json.dumps(_OTHER_CODEX_SERVER), encoding="utf-8")
        monkeypatch.setenv("CODEX_HOME", str(codex_home))

        _run_setup("codex", monkeypatch)
        after_first = json.loads(state.read_text(encoding="utf-8"))
        _run_setup("codex", monkeypatch)
        after_second = json.loads(state.read_text(encoding="utf-8"))

        assert _uv_calls(fake_bin) == [_expected_install_arguments()] * 2
        assert after_first == {
            **_OTHER_CODEX_SERVER,
            "agrag": {"command": "agrag-mcp", "args": []},
        }
        assert after_second == after_first


class TestSetupClaude:
    """``setup claude`` registers a user-scope server and keeps other entries."""

    def test_registers_the_server_and_keeps_other_entries_on_repeat(
        self,
        fake_bin: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The first and second runs leave the same Claude Code configuration."""
        config_dir = tmp_path / "claude-config"
        config_dir.mkdir()
        state = config_dir / ".claude.json"
        seed: dict[str, Any] = {"numStartups": 3, "mcpServers": _OTHER_CLAUDE_SERVER}
        state.write_text(json.dumps(seed), encoding="utf-8")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config_dir))

        _run_setup("claude", monkeypatch)
        after_first = json.loads(state.read_text(encoding="utf-8"))
        _run_setup("claude", monkeypatch)
        after_second = json.loads(state.read_text(encoding="utf-8"))

        assert _uv_calls(fake_bin) == [_expected_install_arguments()] * 2
        assert after_first["numStartups"] == 3
        assert after_first["mcpServers"]["other"] == _OTHER_CLAUDE_SERVER["other"]
        assert after_first["mcpServers"]["agrag"] == {
            "type": "stdio",
            "command": "agrag-mcp",
            "args": [],
            "env": {},
        }
        assert after_second == after_first
