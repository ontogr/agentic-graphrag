"""Exercise graph write tools through the in-memory MCP client.

The store is an empty isolated graph. Tests use client work or inject a
local extractor that finds no entities. Each test waits for its write jobs
to finish.
"""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from mcp import Client

from agrag.graphdb.base import GraphStore
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration._backend import isolated_test_store
from tests.integration.agents.mcp_server._graph_client import (
    graph_server,
    run_job,
    text_of,
)
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    NoEntityExtractor,
)


@pytest.fixture
async def empty_store() -> AsyncIterator[GraphStore]:
    """Yield an unconnected store whose graph has no schema yet."""
    async with isolated_test_store() as (store, _environment):
        yield store


class TestMcpGraphWrites:
    """Graph writes need a schema, a writable server and an in-scope key."""

    async def test_default_mode_queues_short_text_for_client(
        self, empty_store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The default mode queues every chunk without a local extractor."""
        monkeypatch.delenv("EXTRACTION_MODE", raising=False)
        monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")
        monkeypatch.setenv("LLM_MODEL_ID", "unused-model")
        server = build_server(
            empty_store,
            BagOfWordsEmbedder(),
            McpServerSettings(read_only=False, scope_document_keys="*"),
        )
        async with Client(server) as client:
            schema = await run_job(
                client, "apply_schema_additions", {"schema": "default"}
            )
            assert schema["state"] == "done"
            added = await run_job(
                client,
                "add_document",
                {"document_key": "notes/short.txt", "text": "Ada met Bob in Paris."},
            )
            assert added["state"] == "done"
            result = await client.call_tool("list_pending_work", {"kind": "extraction"})
            assert result.is_error is False
            assert [
                item["input"]["text"] for item in result.structured_content["items"]
            ] == ["Ada met Bob in Paris."]

    @pytest.mark.parametrize(("mode", "pending"), [("hybrid", 1), ("gliner", 0)])
    async def test_selected_local_mode_controls_client_work(
        self,
        empty_store: GraphStore,
        monkeypatch: pytest.MonkeyPatch,
        mode: str,
        pending: int,
    ) -> None:
        """The selected local mode controls whether the client gets work."""
        monkeypatch.setenv("EXTRACTION_MODE", mode)
        async with Client(
            graph_server(empty_store, extractor=NoEntityExtractor())
        ) as client:
            schema = await run_job(
                client, "apply_schema_additions", {"schema": "default"}
            )
            assert schema["state"] == "done"
            added = await run_job(
                client,
                "add_document",
                {
                    "document_key": "notes/local.txt",
                    "text": "One two three four five six seven eight nine.",
                },
            )
            assert added["state"] == "done"
            result = await client.call_tool("list_pending_work", {"kind": "extraction"})
            assert result.is_error is False
            assert len(result.structured_content["items"]) == pending

    async def test_add_is_refused_until_the_graph_has_a_schema(
        self, empty_store: GraphStore
    ) -> None:
        """A write on a graph with no stored schema fails with a correctable error."""
        async with Client(graph_server(empty_store)) as client:
            result = await client.call_tool(
                "add_document",
                {"document_key": "notes/harbor.txt", "text": "Harbor log."},
            )

        assert result.is_error is True
        assert "apply_schema_additions" in text_of(result)

    async def test_schema_add_and_update_run_as_jobs_and_change_the_graph(
        self, empty_store: GraphStore
    ) -> None:
        """Adding then updating a document changes what search finds."""
        key = "notes/harbor.txt"
        async with Client(graph_server(empty_store)) as client:
            schema = await run_job(
                client, "apply_schema_additions", {"schema": "default"}
            )
            assert schema["state"] == "done"

            added = await run_job(
                client,
                "add_document",
                {"document_key": key, "text": "The lighthouse logged ferry signals."},
            )
            assert added["state"] == "done"
            listed = await client.call_tool("list_documents", {})
            assert [
                row["document_key"] for row in listed.structured_content["result"]
            ] == [key]
            found = await client.call_tool(
                "search_evidence", {"query": "lighthouse", "mode": "lexical"}
            )
            assert found.structured_content["hits"]

            updated = await run_job(
                client,
                "update_document",
                {"document_key": key, "text": "The harbor log lists tide tables."},
            )
            assert updated["state"] == "done"
            stale = await client.call_tool(
                "search_evidence", {"query": "lighthouse", "mode": "lexical"}
            )
            fresh = await client.call_tool(
                "search_evidence", {"query": "tide", "mode": "lexical"}
            )

        assert stale.structured_content["hits"] == []
        assert fresh.structured_content["hits"]

    @pytest.mark.parametrize(
        ("narrow_settings", "reason"),
        [
            ({"read_only": True}, "read-only"),
            ({"scope_document_keys": "reports/"}, "outside the configured scope"),
        ],
        ids=["read-only", "out-of-scope"],
    )
    async def test_refused_writes_leave_the_graph_unchanged(
        self,
        empty_store: GraphStore,
        narrow_settings: dict[str, Any],
        reason: str,
    ) -> None:
        """A narrow server refuses a write before a job starts and stores nothing."""
        async with Client(graph_server(empty_store)) as writer:
            await run_job(writer, "apply_schema_additions", {"schema": "default"})

        async with Client(graph_server(empty_store, **narrow_settings)) as client:
            result = await client.call_tool(
                "add_document",
                {"document_key": "notes/harbor.txt", "text": "Harbor log."},
            )
        async with Client(graph_server(empty_store)) as writer:
            listed = await writer.call_tool("list_documents", {})

        assert result.is_error is True
        assert reason in text_of(result)
        assert listed.structured_content["result"] == []

    async def test_refuses_a_schema_that_names_an_external_base(
        self, empty_store: GraphStore
    ) -> None:
        """A schema argument cannot pull in a schema from outside the call."""
        async with Client(graph_server(empty_store)) as client:
            result = await client.call_tool(
                "apply_schema_additions",
                {"schema": {"entities": [], "relations": [], "extends": "base.json"}},
            )

        assert result.is_error is True
        assert "external" in text_of(result).lower()

    async def test_graph_wide_schema_needs_every_document_in_scope(
        self, empty_store: GraphStore
    ) -> None:
        """Setting the schema is refused when the server only sees some documents."""
        narrow = graph_server(empty_store, scope_document_keys="reports/")
        async with Client(narrow) as client:
            result = await client.call_tool(
                "apply_schema_additions", {"schema": "default"}
            )

        assert result.is_error is True
        assert "scope must be '*'" in text_of(result)
