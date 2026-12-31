"""Integration tests for the stdio server started as a real subprocess.

The first test starts the server through the SDK stdio client, with the server
command wrapped by ``_stdio_tee.py``. The wrapper keeps a copy of the server's
stdout bytes, so the test can check every line of the protocol stream. Stdio
clients skip malformed lines without failing, so the copy is the only reliable
check. Logs go to stderr and are not checked here.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from mcp.types import TextContent

import agrag
from tests.integration._backend import isolated_test_store, selected_backend
from tests.integration.agents.mcp_server._graph_client import text_of
from tests.integration.retrieval.evidence._corpus import (
    GOLD_SENTENCE,
    KEEP_TEXT,
    locate,
    span_evidence_id,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_REPO_ROOT = Path(__file__).resolve().parents[4]
_TEE = Path(__file__).with_name("_stdio_tee.py")
_OWNER_ENTRIES = Path(__file__).with_name("_owner_entries.py")
_WITHOUT_POSIX_FLAGS = """
import asyncio
import os
from unittest.mock import MagicMock

for name in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK"):
    delattr(os, name)

from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings

settings = McpServerSettings()
server = build_server(MagicMock(), MagicMock(), settings)
names = {tool.name for tool in asyncio.run(server.list_tools())}
print("add_file listed", "agrag_add_file" in names)
"""
_WITHOUT_NO_FOLLOW_FLAGS = """
import os

for name in ("O_DIRECTORY", "O_NOFOLLOW"):
    delattr(os, name)
"""
_REAL_PATH_RULE = """
import sys
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from agrag.mcp_server.ingest_paths import read_ingest_file
from agrag.mcp_server.settings import McpServerSettings

settings = McpServerSettings()
inside_link, outside_link = sys.argv[1], sys.argv[2]
print("inside", read_ingest_file(settings, inside_link, cwd=Path.cwd())[1].decode())
try:
    read_ingest_file(settings, outside_link, cwd=Path.cwd())
except ToolError:
    print("outside refused")
"""


def _server_environment(
    scope_keys: str, graph_environment: dict[str, str]
) -> dict[str, str]:
    """Return the environment of a server process, with a given scope."""
    return {
        **os.environ,
        **graph_environment,
        "PYTHONPATH": str(_REPO_ROOT),
        "MCP_SCOPE_DOCUMENT_KEYS": scope_keys,
        "OPENAI_API_KEY": "",
        "LLM_API_KEY": "",
        "LLM_BASE_URL": "",
        "LLM_MODEL_NAME": "",
    }


class TestStdioSession:
    """A real stdio session answers every call with clean protocol output."""

    async def test_busy_graph_allows_discovery_and_reports_tool_error(
        self, tmp_path: Path
    ) -> None:
        """The stdio proxy lists tools while a writer holds the graph."""
        if selected_backend() != "relate":
            pytest.skip("requires the Relate backend")
        async with isolated_test_store() as (store, environment):
            await store.connect()
            parameters = StdioServerParameters(
                command=sys.executable,
                args=[str(_OWNER_ENTRIES), "proxy"],
                env={
                    **_server_environment("*", environment),
                    "XDG_RUNTIME_DIR": str(tmp_path),
                    "MCP_OWNER_IDLE_SECONDS": "1",
                },
                cwd=os.getcwd(),
            )
            async with Client(parameters, raise_exceptions=False) as client:
                info = client.server_info
                assert info is not None
                assert info.version == agrag.__version__
                listing = await client.list_tools()
                assert "agrag_open" in {tool.name for tool in listing.tools}
                result = await client.call_tool(
                    "agrag_open",
                    {"ids": [span_evidence_id("notes/keep.txt", KEEP_TEXT, 0, 40)]},
                )

        assert result.is_error
        assert any(
            isinstance(block, TextContent) and "graph busy" in block.text
            for block in result.content
        )

    async def test_full_session_writes_only_protocol_lines_to_stdout(
        self, evidence_env: EvidenceEnv, tmp_path: Path
    ) -> None:
        """Check every stdout line of a session that lists, searches and fetches."""
        env = evidence_env
        stdout_log = tmp_path / "server_stdout.log"
        parameters = StdioServerParameters(
            command=sys.executable,
            args=[str(_TEE), str(stdout_log)],
            env=_server_environment(f"{env.keep},{env.harbor}", env.server_environment),
            cwd=os.getcwd(),
        )
        # Relate admits one open writer per graph folder, and the server process
        # opens that folder itself, so the fixture's store is closed first.
        await env.store.close()

        async with Client(parameters, raise_exceptions=True) as client:
            info = client.server_info
            assert info is not None
            assert info.version == agrag.__version__
            listing = await client.list_tools()
            evidence_id = span_evidence_id(
                env.keep, KEEP_TEXT, *locate(KEEP_TEXT, GOLD_SENTENCE)
            )
            opened = await client.call_tool("agrag_open", {"ids": [evidence_id]})

        assert sorted(tool.name for tool in listing.tools) == [
            "agrag_add_document",
            "agrag_add_file",
            "agrag_apply_communities",
            "agrag_apply_schema_additions",
            "agrag_cancel_job",
            "agrag_consolidate_entities",
            "agrag_continue_decision_review",
            "agrag_create_task",
            "agrag_deactivate_match",
            "agrag_delete_document",
            "agrag_delete_task",
            "agrag_fetch_event",
            "agrag_find_path",
            "agrag_get_decision",
            "agrag_get_job",
            "agrag_get_schema",
            "agrag_get_started",
            "agrag_get_task",
            "agrag_guide",
            "agrag_lift_keep_apart",
            "agrag_list_conflicts",
            "agrag_list_decisions",
            "agrag_list_decisions_for_review",
            "agrag_list_documents",
            "agrag_list_events",
            "agrag_list_matches",
            "agrag_list_neighbors",
            "agrag_list_pending_work",
            "agrag_list_steps",
            "agrag_list_support_history",
            "agrag_open",
            "agrag_preview_communities",
            "agrag_preview_schema_source",
            "agrag_prune_vectors",
            "agrag_reaffirm_decision",
            "agrag_record_decision",
            "agrag_record_event",
            "agrag_redact_event",
            "agrag_reevaluate_matches",
            "agrag_reject_decision",
            "agrag_repair_vectors",
            "agrag_replace_schema",
            "agrag_search",
            "agrag_search_decisions",
            "agrag_search_themes",
            "agrag_set_step",
            "agrag_submit_work_results",
            "agrag_supersede_decision",
            "agrag_update_document",
        ]
        assert GOLD_SENTENCE in text_of(opened)
        lines = stdout_log.read_bytes().splitlines()
        assert lines
        for line in lines:
            assert json.loads(line)["jsonrpc"] == "2.0"


class TestStdioRefusal:
    """The server refuses to start without a scope and writes nothing to stdout."""

    def test_empty_scope_exits_non_zero_with_message_and_no_stdout(
        self, tmp_path: Path
    ) -> None:
        """Exit with the settings error, empty stdout and no owner started."""
        completed = subprocess.run(
            [sys.executable, "-m", "agrag.mcp_server"],
            env=_server_environment("", {"XDG_RUNTIME_DIR": str(tmp_path)}),
            cwd=os.getcwd(),
            capture_output=True,
            timeout=120,
            check=False,
        )

        assert completed.returncode == 2
        assert completed.stdout == b""
        assert b"agrag-mcp: invalid settings:" in completed.stderr
        assert b"at least one document key" in completed.stderr
        assert list(tmp_path.glob("agrag-*/*/discovery.json")) == []

    @pytest.mark.parametrize(
        "arguments",
        [
            ["--profile=retrieval"],
            ["--profile", "retrieval"],
            ["--profiles", "ingestion"],
            ["--profile"],
            ["--profile="],
            ["--profile", "ingestion", "--verbose"],
            ["--profile=ingestion", "--profile=full"],
            ["ingestion"],
        ],
    )
    def test_an_argument_it_cannot_read_starts_no_server(
        self, arguments: list[str], tmp_path: Path
    ) -> None:
        """A wrong selection never falls back to the full profile."""
        completed = subprocess.run(
            [sys.executable, "-m", "agrag.mcp_server", *arguments],
            env=_server_environment("*", {"XDG_RUNTIME_DIR": str(tmp_path)}),
            cwd=os.getcwd(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=120,
            check=False,
        )

        assert completed.returncode == 2
        assert completed.stdout == b""
        assert b"usage: agrag-mcp" in completed.stderr
        assert list(tmp_path.glob("agrag-*/*/discovery.json")) == []


class TestIngestRealPathRule:
    """File ingestion follows symbolic links to their real location."""

    @pytest.mark.parametrize(
        "prelude",
        [
            pytest.param("", id="no-follow-open"),
            pytest.param(_WITHOUT_NO_FOLLOW_FLAGS, id="real-path-only"),
        ],
    )
    def test_link_inside_a_root_is_read_and_link_outside_is_refused(
        self, tmp_path: Path, prelude: str
    ) -> None:
        """A link is read when its target is under a root, and refused otherwise."""
        root = tmp_path / "roots"
        root.mkdir()
        target = root / "notes.txt"
        target.write_text("Kept text.", encoding="utf-8")
        (root / "alias.txt").symlink_to(target)
        outside = tmp_path / "outside.txt"
        outside.write_text("Outside text.", encoding="utf-8")
        (root / "escape.txt").symlink_to(outside)

        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                prelude + _REAL_PATH_RULE,
                str(root / "alias.txt"),
                str(root / "escape.txt"),
            ],
            env=_server_environment("*", {"MCP_INGEST_ROOTS": str(root)}),
            cwd=os.getcwd(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

        assert completed.returncode == 0, completed.stderr
        assert completed.stdout.splitlines() == ["inside Kept text.", "outside refused"]


class TestPlatformWithoutPosixFlags:
    """The server starts where os.O_DIRECTORY and os.O_NOFOLLOW are missing."""

    def test_server_imports_and_lists_tools_without_the_flags(self) -> None:
        """Import the server and list its tools without the POSIX flags."""
        completed = subprocess.run(
            [sys.executable, "-c", _WITHOUT_POSIX_FLAGS],
            env=_server_environment("*", {}),
            cwd=os.getcwd(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

        assert completed.returncode == 0, completed.stderr
        assert "add_file listed True" in completed.stdout
