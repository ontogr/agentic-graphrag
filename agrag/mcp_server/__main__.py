"""Start the evidence MCP server on stdio."""

import logging
import os
import sys
from typing import get_args

import anyio
from pydantic import ValidationError

from agrag.mcp_server.install_skills import main as install_skills_main
from agrag.mcp_server.settings import McpProfile, McpServerSettings
from agrag.mcp_server.setup_command import main as setup_main


_EXIT_INVALID_SETTINGS = 2
_EXIT_OWNER_UNAVAILABLE = 1
_USAGE = """usage: agrag-mcp [--profile full|ingestion|retrieval-memory]
       agrag-mcp command

With no command, serve the evidence tools over stdio for an MCP client.

options:
  --profile full              serve every tool (the default)
  --profile ingestion         serve the tools that import and maintain documents
  --profile retrieval-memory  serve the tools that answer questions and keep
                              tasks and decisions

commands:
  setup codex|claude [--profile name]
                       install the server and register it with a coding client
  install-skills       write the workflow guides into the project folders

The server reads its settings from the MCP_* and RELATE_* environment variables.
"""


def main() -> None:
    """Serve the evidence tools over stdio through the graph owner.

    The command starts the project's graph owner when none runs, and then
    forwards this client's session to it. The ``install-skills`` command writes
    the guides into the project folders and exits without importing the MCP
    server. The ``setup`` command installs the server as a uv tool and registers
    it with a coding client. ``--profile name`` or ``--profile=name`` chooses the
    tools, and takes the place of ``MCP_PROFILE``. ``--help`` prints the commands
    and exits. Any other arguments print the usage and exit before the server
    starts.
    """
    if sys.argv[1:2] in (["-h"], ["--help"]):
        sys.stdout.write(_USAGE)
        raise SystemExit(0)
    if sys.argv[1:2] == ["install-skills"]:
        raise SystemExit(install_skills_main(sys.argv[1:]))
    if sys.argv[1:2] == ["setup"]:
        raise SystemExit(setup_main(sys.argv[1:]))
    arguments = sys.argv[1:]
    if arguments:
        profile = None
        if len(arguments) == 2 and arguments[0] == "--profile":
            profile = arguments[1]
        elif len(arguments) == 1 and arguments[0].startswith("--profile="):
            profile = arguments[0].removeprefix("--profile=")
        if profile is None or profile not in get_args(McpProfile):
            sys.stderr.write(_USAGE)
            raise SystemExit(_EXIT_INVALID_SETTINGS)
        os.environ["MCP_PROFILE"] = profile

    logging.basicConfig(
        stream=sys.stderr,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    try:
        McpServerSettings()
    except ValidationError as exc:
        reasons = "; ".join(str(error["msg"]) for error in exc.errors())
        sys.stderr.write(f"agrag-mcp: invalid settings: {reasons}\n")
        raise SystemExit(_EXIT_INVALID_SETTINGS) from None

    from agrag.mcp_server.owner.proxy import (  # noqa: PLC0415
        OwnerUnavailableError,
        run_proxy,
    )

    try:
        anyio.run(run_proxy)
    except OwnerUnavailableError as exc:
        sys.stderr.write(f"agrag-mcp: {exc}\n")
        raise SystemExit(_EXIT_OWNER_UNAVAILABLE) from None


if __name__ == "__main__":
    main()
