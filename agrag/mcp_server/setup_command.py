"""Install the server as a uv tool and register it with a coding client.

``setup codex`` and ``setup claude`` install the package at the version of the
running command. The client's own CLI then replaces the
``agrag`` server entry with the absolute path of the installed binary, so
desktop clients can start it without the shell's ``PATH``. Other servers and
settings in the client configuration are left to that CLI.
"""

import argparse
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import get_args

from agrag.mcp_server.settings import McpProfile


PACKAGE_NAME = "agentic-graphrag"
SERVER_NAME = "agrag"
SERVER_COMMAND = "agrag-mcp"
CLIENTS: tuple[str, ...] = ("codex", "claude")

CommandRunner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def main(argv: Sequence[str], *, run: CommandRunner | None = None) -> int:
    """Parse ``setup <client> [--profile name]`` and set that client up.

    Args:
        argv: Arguments starting with the ``setup`` command.
        run: Runs one command and returns its result. Defaults to a subprocess
            that captures output. Tests pass a runner that stays off the network.

    Returns:
        Zero after the tool is installed and the client registration succeeds.
        One when a step fails or the client CLI is not on PATH.
    """
    parser = argparse.ArgumentParser(
        prog="agrag-mcp",
        description="Install the server and register it with a coding client.",
    )
    parser.add_argument("command", choices=("setup",))
    parser.add_argument("client", choices=CLIENTS)
    parser.add_argument("--profile", choices=get_args(McpProfile))
    arguments = parser.parse_args(argv)
    return setup_client(
        arguments.client, profile=arguments.profile, run=run or _run_command
    )


def setup_client(
    client: str, *, profile: McpProfile | None = None, run: CommandRunner
) -> int:
    """Install the uv tool, prepare the model and register the server.

    Args:
        client: Name of the coding client, one of ``CLIENTS``.
        profile: The tool profile that the registered server starts with. None
            registers no profile, so ``MCP_PROFILE`` or the default applies.
        run: Runs one command and returns its result.

    Returns:
        Zero on success, otherwise one.
    """
    args = [] if profile is None else ["--profile", profile]
    client_cli = shutil.which(client)
    if client_cli is None:
        print(f"{client} is not on PATH; register the server by hand:", file=sys.stderr)
        _print_portable_configuration(SERVER_COMMAND, args)
        return 1
    if shutil.which("uv") is None:
        print(
            "uv is not on PATH; install uv first: https://docs.astral.sh/uv/",
            file=sys.stderr,
        )
        return 1

    version = importlib.metadata.version(PACKAGE_NAME)
    installed = run(["uv", "tool", "install", "--force", f"{PACKAGE_NAME}=={version}"])
    if installed.returncode != 0:
        _report_failure("uv tool install", installed)
        return 1
    print(f"installed {PACKAGE_NAME} {version} as a uv tool")

    _prepare_embedding_model()
    command = _server_command(run)

    if client == "codex":
        registered = run([client_cli, "mcp", "add", SERVER_NAME, "--", command, *args])
    else:
        # The Claude CLI refuses to add a name that already exists, so the entry
        # is removed first. A missing entry makes remove fail, which is expected.
        run([client_cli, "mcp", "remove", SERVER_NAME, "--scope", "user"])
        registered = run(
            [
                client_cli,
                "mcp",
                "add",
                "--scope",
                "user",
                SERVER_NAME,
                "--",
                command,
                *args,
            ]
        )
    if registered.returncode != 0:
        _report_failure(f"{client} mcp add", registered)
        return 1
    print(f"registered {SERVER_NAME} with {client}")
    _print_portable_configuration(command, args)
    return 0


def _server_command(run: CommandRunner) -> str:
    """Return the absolute path of the installed server binary.

    The path comes from ``uv tool dir --bin``. The bare name is returned when uv
    does not report the directory or the binary is not in it. When the directory
    is not on ``PATH``, the user is told how to add it.
    """
    listed = run(["uv", "tool", "dir", "--bin"])
    bin_dir = listed.stdout.strip()
    if listed.returncode != 0 or not bin_dir:
        return SERVER_COMMAND
    binary = shutil.which(SERVER_COMMAND, path=bin_dir)
    if binary is None:
        return SERVER_COMMAND
    path_entries = {
        Path(entry) for entry in os.environ.get("PATH", "").split(os.pathsep) if entry
    }
    if Path(bin_dir) not in path_entries:
        print(f"{bin_dir} is not on PATH; run `uv tool update-shell` to add it")
    return binary


def _prepare_embedding_model() -> None:
    """Download and verify the default embedding model before the first search."""
    from agrag.embedding.readiness import prepare_embedding_model  # noqa: PLC0415
    from agrag.embedding.settings import EmbeddingSettings  # noqa: PLC0415

    settings = EmbeddingSettings()
    print(f"preparing embedding model {settings.model_name}", flush=True)
    readiness = prepare_embedding_model(settings)
    if readiness.state == "failed":
        print(f"embedding model preparation failed: {readiness.cause}", flush=True)
    else:
        print(f"embedding model {settings.model_name} is ready", flush=True)


def _print_portable_configuration(command: str, args: list[str]) -> None:
    """Print a stdio entry for clients that are configured by hand."""
    entry = {"command": command, "args": args}
    print(json.dumps({"mcpServers": {SERVER_NAME: entry}}, indent=2))


def _report_failure(step: str, result: subprocess.CompletedProcess[str]) -> None:
    """Print the output of a failed step to stderr."""
    output = (result.stderr or result.stdout).strip()
    print(
        f"{step} failed with exit code {result.returncode}: {output}", file=sys.stderr
    )


def _run_command(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run one command with its output captured."""
    return subprocess.run(argv, capture_output=True, text=True, check=False)
