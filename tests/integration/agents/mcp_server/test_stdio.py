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

from agrag.common.data_models.evidence import (
    CitationResult,
    CitationVerdict,
    EvidenceSearchResult,
    FetchResult,
    FetchStatus,
)
from tests.integration._backend import isolated_test_store, selected_backend
from tests.integration.retrieval.evidence._corpus import KEEP_TEXT
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_REPO_ROOT = Path(__file__).resolve().parents[4]
_TEE = Path(__file__).with_name("_stdio_tee.py")
_OWNER_ENTRIES = Path(__file__).with_name("_owner_entries.py")
_QUERY = "keep upload activity database"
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
print("add_file listed", "add_file" in names)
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
                listing = await client.list_tools()
                assert "search_evidence" in {tool.name for tool in listing.tools}
                result = await client.call_tool("search_evidence", {"query": _QUERY})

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
            listing = await client.list_tools()
            search = await client.call_tool(
                "search_evidence", {"query": _QUERY, "mode": "lexical"}
            )
            hits = EvidenceSearchResult.model_validate(search.structured_content).hits
            fetched = await client.call_tool(
                "fetch_evidence", {"evidence_ids": [hits[0].evidence_id]}
            )
            outcome = FetchResult.model_validate(fetched.structured_content).outcomes[0]
            checked = await client.call_tool(
                "check_citations", {"evidence_ids": [hits[0].evidence_id]}
            )

        assert sorted(tool.name for tool in listing.tools) == [
            "add_document",
            "add_file",
            "apply_communities",
            "apply_schema_additions",
            "apply_schema_patch",
            "build_candidate_patch",
            "cancel_job",
            "check_citations",
            "consolidate_entities",
            "continue_decision_review",
            "convert_candidates",
            "create_task",
            "deactivate_match",
            "delete_document",
            "delete_task",
            "entity_search",
            "explore_relationships",
            "fetch_event",
            "fetch_evidence",
            "get_decision",
            "get_job",
            "get_schema",
            "get_task",
            "guide",
            "lift_keep_apart",
            "list_candidates",
            "list_conflicts",
            "list_decisions",
            "list_decisions_for_review",
            "list_documents",
            "list_events",
            "list_matches",
            "list_pending_work",
            "list_steps",
            "list_support_history",
            "navigate_document_tree",
            "preview_communities",
            "preview_schema_source",
            "prune_candidates",
            "prune_vectors",
            "reaffirm_decision",
            "record_decision",
            "record_event",
            "redact_event",
            "reevaluate_matches",
            "reject_decision",
            "repair_vectors",
            "replace_schema",
            "review_candidates",
            "search_decisions",
            "search_evidence",
            "search_themes",
            "set_step",
            "submit_work_results",
            "supersede_decision",
            "update_document",
        ]
        assert hits[0].document_key == env.keep
        assert outcome.status is FetchStatus.OK
        assert outcome.text is not None
        assert outcome.text in KEEP_TEXT
        verdicts = CitationResult.model_validate(checked.structured_content).checks
        assert verdicts[0].verdict is CitationVerdict.VALID

        lines = stdout_log.read_bytes().splitlines()
        assert lines
        for line in lines:
            assert json.loads(line)["jsonrpc"] == "2.0"


class TestStdioRefusal:
    """The server refuses to start without a scope and writes nothing to stdout."""

    def test_empty_scope_exits_non_zero_with_message_and_no_stdout(self) -> None:
        """Exit non-zero with a stderr message and empty stdout for an empty scope."""
        completed = subprocess.run(
            [sys.executable, "-m", "agrag.mcp_server"],
            env=_server_environment("", {}),
            cwd=os.getcwd(),
            capture_output=True,
            timeout=120,
            check=False,
        )

        assert completed.returncode != 0
        assert completed.stdout == b""
        assert b"at least one document key" in completed.stderr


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
