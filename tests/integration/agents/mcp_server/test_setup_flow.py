"""Set up a clean machine and retrieve cited evidence through the stdio server.

The test runs ``setup codex`` or ``setup claude`` with fake clients and a fake
uv. The uv tool bin directory holds a stand-in server binary. That binary runs
the real server entry point with a deterministic embedder and with the
``extract`` extra hidden, so no model is downloaded and no LLM is called.

The test then starts the command the client was given, with a minimal
environment whose PATH lacks the tool bin directory, as a desktop client does.
It adds a document, submits a fixed client extraction result, and checks that
a search cites the authored sentence.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from mcp import Client, StdioServerParameters

from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.evidence import (
    CheckedAnswer,
    CitationVerdict,
    EvidenceSearchResult,
    FetchResult,
    FetchStatus,
)
from tests.integration.agents.mcp_server._graph_client import run_job
from tests.integration.agents.mcp_server._setup_fakes import (
    run_setup,
    write_executable,
    write_fake_clis,
)
from tests.integration.e2e._artifact import write_artifact


_REPO_ROOT = Path(__file__).resolve().parents[4]
_DOCUMENT_KEY = "notes/harbor-ledger.txt"
_SENTENCE = "The crew replaced the copper lantern gasket on the third landing."
_TEXT = f"{_SENTENCE} The keeper logged the repair in the harbor ledger."
_QUERY = "copper lantern gasket"
_ENTITY = "copper lantern gasket"
_STAND_IN = """
import sys

sys.modules["gliner2"] = None

import agrag.mcp_server.__main__ as entry
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder

entry.FastEmbedEmbedder = lambda *, settings: BagOfWordsEmbedder()
entry.main()
"""


def _registered_server(client: str, home: Path) -> dict[str, Any]:
    """Return the ``agrag`` entry that the client configuration holds."""
    if client == "codex":
        servers = json.loads((home / "mcp.json").read_text(encoding="utf-8"))
    else:
        config = json.loads((home / ".claude.json").read_text(encoding="utf-8"))
        servers = config["mcpServers"]
    return servers["agrag"]


def _seed_client_home(client: str, home: Path) -> None:
    """Write the empty configuration that the fake client CLI edits."""
    home.mkdir()
    if client == "codex":
        (home / "mcp.json").write_text("{}", encoding="utf-8")
    else:
        (home / ".claude.json").write_text("{}", encoding="utf-8")


def _extraction_result(item: dict[str, Any], label: str) -> dict[str, Any]:
    """Return a fixed result that names one entity copied from the item text."""
    return {
        "item_id": item["item_id"],
        "content_version": item["content_version"],
        "output": {
            "entities": [{"label": label, "text": _ENTITY}],
        },
    }


@pytest.mark.parametrize("client", ["codex", "claude"])
async def test_clean_machine_setup_serves_cited_evidence_over_stdio(
    client: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A registered client gets the server, client work, and a citable passage."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    write_fake_clis(bin_dir)
    tool_bin = tmp_path / "tool-bin"
    tool_bin.mkdir()
    write_executable(tool_bin / "agrag-mcp", _STAND_IN)
    home = tmp_path / "client-home"
    _seed_client_home(client, home)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(tool_bin))
    monkeypatch.setenv(
        "CODEX_HOME" if client == "codex" else "CLAUDE_CONFIG_DIR", str(home)
    )

    run_setup(client, monkeypatch)
    registered = _registered_server(client, home)
    assert registered["command"] == str(tool_bin / "agrag-mcp")
    assert registered["args"] == []

    parameters = StdioServerParameters(
        command=registered["command"],
        args=registered["args"],
        env={
            "PATH": str(bin_dir),
            "PYTHONPATH": str(_REPO_ROOT),
            "RELATE_GRAPH_DIR": str(tmp_path / "graph"),
            "MCP_SCOPE_DOCUMENT_KEYS": "*",
            "MCP_READ_ONLY": "false",
            "HOME": str(tmp_path),
        },
        cwd=str(tmp_path),
    )

    async with Client(parameters, raise_exceptions=True) as session:
        listing = await session.list_tools()
        names = {tool.name for tool in listing.tools}
        assert {
            "agrag_add_document",
            "agrag_list_pending_work",
            "agrag_submit_work_results",
            "agrag_search_evidence",
            "agrag_fetch_evidence",
            "agrag_check_citations",
        } <= names

        schema = await run_job(
            session, "agrag_apply_schema_additions", {"schema": "default"}
        )
        assert schema["state"] == "done"
        added = await run_job(
            session,
            "agrag_add_document",
            {"document_key": _DOCUMENT_KEY, "text": _TEXT},
        )
        assert added["state"] == "done"

        pending = await session.call_tool(
            "agrag_list_pending_work", {"kind": "extraction"}
        )
        batch = pending.structured_content
        assert batch is not None
        label = DEFAULT_SCHEMA.entities[0].label
        results = [_extraction_result(item, label) for item in batch["items"]]
        submitted = await run_job(
            session,
            "agrag_submit_work_results",
            {"kind": "extraction", "results": results},
        )
        assert submitted["state"] == "done"
        assert submitted["result"]["accepted"] == len(results)
        assert submitted["result"]["errors"] == []

        search = await session.call_tool(
            "agrag_search_evidence", {"query": _QUERY, "mode": "lexical"}
        )
        hits = EvidenceSearchResult.model_validate(search.structured_content).hits
        assert hits[0].document_key == _DOCUMENT_KEY
        fetched = await session.call_tool(
            "agrag_fetch_evidence", {"evidence_ids": [hits[0].evidence_id]}
        )
        outcome = FetchResult.model_validate(fetched.structured_content).outcomes[0]
        checked = await session.call_tool(
            "agrag_check_citations",
            {
                "question": "What did the document say?",
                "draft": f"Answer [{hits[0].evidence_id}].",
            },
        )

    assert outcome.status is FetchStatus.OK
    assert outcome.text is not None
    assert _SENTENCE in outcome.text
    verdicts = CheckedAnswer.model_validate(checked.structured_content).checks
    assert verdicts[0].verdict is CitationVerdict.VALID

    write_artifact(
        f"setup_flow_{client}",
        {
            "client": client,
            "registered_command": Path(registered["command"]).name,
            "document_key": _DOCUMENT_KEY,
            "pending_items": len(results),
            "accepted": submitted["result"]["accepted"],
            "cited_sentence": _SENTENCE,
            "citation_verdict": verdicts[0].verdict.value,
        },
    )
