"""Integration tests for ``setup codex`` and ``setup claude``.

The PATH holds only fake executables for ``uv``, ``codex`` and ``claude``, so no
real installer or client configuration is touched. The installed server binary
is a stand-in file in a temporary tool bin directory.
"""

import importlib.metadata
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.integration.agents.mcp_server._setup_fakes import (
    run_setup,
    write_executable,
    write_fake_clis,
)


_PACKAGE = f"agentic-graphrag=={importlib.metadata.version('agentic-graphrag')}"
_OTHER_CODEX_SERVER = {"other": {"command": "other-tool", "args": ["--serve"]}}
_OTHER_CLAUDE_SERVER = {
    "other": {"type": "stdio", "command": "other-tool", "args": [], "env": {}}
}


@pytest.fixture
def tool_bin(tmp_path: Path) -> Path:
    """Return a uv tool bin directory that holds the installed server binary."""
    directory = tmp_path / "tool-bin"
    directory.mkdir()
    write_executable(directory / "agrag-mcp", "")
    return directory


@pytest.fixture
def fake_bin(tmp_path: Path, tool_bin: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put fake uv, codex and claude executables first on PATH and nothing else."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    write_fake_clis(bin_dir)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(tool_bin))
    return bin_dir


@pytest.fixture
def codex_home(fake_bin: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a Codex home with one unrelated server and point CODEX_HOME at it."""
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "mcp.json").write_text(json.dumps(_OTHER_CODEX_SERVER), encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    return home


class TestSetupCodex:
    """``setup codex`` registers the server and keeps other Codex servers."""

    def test_registers_the_server_and_keeps_other_entries_on_repeat(
        self,
        fake_bin: Path,
        tool_bin: Path,
        codex_home: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The first and second runs leave the same Codex configuration."""
        state = codex_home / "mcp.json"

        run_setup("codex", monkeypatch)
        installed = fake_bin / "installed-package"
        assert installed.read_text() == _PACKAGE
        after_first = json.loads(state.read_text(encoding="utf-8"))
        run_setup("codex", monkeypatch)
        after_second = json.loads(state.read_text(encoding="utf-8"))

        assert installed.read_text() == _PACKAGE
        assert after_first == {
            **_OTHER_CODEX_SERVER,
            "agrag": {"command": str(tool_bin / "agrag-mcp"), "args": []},
        }
        assert after_second == after_first

    def test_registers_the_chosen_profile(
        self, codex_home: Path, tool_bin: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The registered entry starts the server with the profile."""
        run_setup("codex", monkeypatch, "--profile", "ingestion")

        servers = json.loads((codex_home / "mcp.json").read_text(encoding="utf-8"))
        assert servers["agrag"] == {
            "command": str(tool_bin / "agrag-mcp"),
            "args": ["--profile", "ingestion"],
        }

    def test_registers_bare_name_when_uv_does_not_report_the_bin_directory(
        self, codex_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without a reported bin directory the entry falls back to the bare name."""
        monkeypatch.delenv("UV_TOOL_BIN_DIR")
        state = codex_home / "mcp.json"

        run_setup("codex", monkeypatch)

        registered = json.loads(state.read_text(encoding="utf-8"))["agrag"]
        assert registered == {"command": "agrag-mcp", "args": []}

    @pytest.mark.parametrize("on_path", [True, False])
    def test_names_update_shell_only_when_bin_directory_is_off_path(
        self,
        codex_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        on_path: bool,
    ) -> None:
        """The update-shell hint appears only when uv's bin directory is not on PATH."""
        if on_path:
            tool_bin = os.environ["UV_TOOL_BIN_DIR"]
            monkeypatch.setenv("PATH", f"{os.environ['PATH']}{os.pathsep}{tool_bin}")

        run_setup("codex", monkeypatch)

        assert ("uv tool update-shell" in capsys.readouterr().out) == (not on_path)


class TestSetupClaude:
    """``setup claude`` registers a user-scope server and keeps other entries."""

    def test_registers_the_server_and_keeps_other_entries_on_repeat(
        self,
        fake_bin: Path,
        tool_bin: Path,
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

        run_setup("claude", monkeypatch)
        installed = fake_bin / "installed-package"
        assert installed.read_text() == _PACKAGE
        after_first = json.loads(state.read_text(encoding="utf-8"))
        run_setup("claude", monkeypatch)
        after_second = json.loads(state.read_text(encoding="utf-8"))

        assert installed.read_text() == _PACKAGE
        assert after_first["numStartups"] == 3
        assert after_first["mcpServers"]["other"] == _OTHER_CLAUDE_SERVER["other"]
        assert after_first["mcpServers"]["agrag"] == {
            "type": "stdio",
            "command": str(tool_bin / "agrag-mcp"),
            "args": [],
            "env": {},
        }
        assert after_second == after_first

    def test_registers_the_chosen_profile(
        self,
        fake_bin: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The registered entry starts the server with the profile."""
        config_dir = tmp_path / "claude-config"
        config_dir.mkdir()
        state = config_dir / ".claude.json"
        state.write_text("{}", encoding="utf-8")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config_dir))

        run_setup("claude", monkeypatch, "--profile", "retrieval-memory")

        servers = json.loads(state.read_text(encoding="utf-8"))["mcpServers"]
        assert servers["agrag"]["args"] == ["--profile", "retrieval-memory"]


class TestHelp:
    """The help flag prints the commands without starting a server."""

    @pytest.mark.parametrize("flag", ["--help", "-h"])
    def test_prints_usage_and_starts_no_owner(self, flag: str, tmp_path: Path) -> None:
        """Help exits at once with the command list and leaves no runtime files."""
        runtime = tmp_path / "runtime"
        runtime.mkdir()

        result = subprocess.run(
            [sys.executable, "-m", "agrag.mcp_server", flag],
            cwd=tmp_path,
            env={**os.environ, "XDG_RUNTIME_DIR": str(runtime)},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

        assert result.returncode == 0, result.stderr
        assert "setup codex|claude" in result.stdout
        assert list(runtime.iterdir()) == []
        assert list(tmp_path.glob(".agrag")) == []
