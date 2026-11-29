"""Exercise destructive graph tools through the in-memory MCP client.

A client without form elicitation receives a preview and a single-use token.
The change runs only when the token comes back, and only while the previewed
state is still current.
"""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from mcp import Client

from agrag.graphdb.base import GraphStore
from tests.integration._backend import isolated_test_store
from tests.integration.agents.mcp_server._graph_client import (
    finish_job,
    graph_server,
    run_job,
    text_of,
)


_KEY = "notes/harbor.txt"


@pytest.fixture
async def seeded_store() -> AsyncIterator[GraphStore]:
    """Yield a store whose graph has a schema and one lighthouse document."""
    async with isolated_test_store() as (store, _environment):
        async with Client(graph_server(store)) as client:
            await run_job(client, "apply_schema_additions", {"schema": "default"})
            await run_job(
                client,
                "add_document",
                {"document_key": _KEY, "text": "The lighthouse logged ferries."},
            )
        yield store


async def _lexical_hits(client: Client, query: str) -> list[Any]:
    """Return the evidence hits of a lexical search."""
    found = await client.call_tool(
        "search_evidence", {"query": query, "mode": "lexical"}
    )
    assert found.is_error is False, text_of(found)
    return found.structured_content["hits"]


class TestMcpDestructiveGraphTools:
    """Destructive graph changes wait for a token and a current preview."""

    async def test_delete_removes_the_document_only_after_the_token(
        self, seeded_store: GraphStore
    ) -> None:
        """The preview changes nothing, and the token removes the document."""
        async with Client(graph_server(seeded_store)) as client:
            preview = await client.call_tool("delete_document", {"document_key": _KEY})
            token = preview.structured_content["confirmation_token"]
            before_apply = await _lexical_hits(client, "lighthouse")

            applied = await client.call_tool(
                "delete_document",
                {"document_key": _KEY, "confirmation_token": token},
            )
            job = await finish_job(client, applied.structured_content["id"])
            after_apply = await _lexical_hits(client, "lighthouse")

        assert before_apply
        assert job["state"] == "done"
        assert after_apply == []

    async def test_token_is_refused_when_the_document_changed_after_preview(
        self, seeded_store: GraphStore
    ) -> None:
        """A token whose previewed text has changed cannot remove the document."""
        async with Client(graph_server(seeded_store)) as client:
            preview = await client.call_tool("delete_document", {"document_key": _KEY})
            token = preview.structured_content["confirmation_token"]
            await run_job(
                client,
                "update_document",
                {"document_key": _KEY, "text": "The harbor log lists tide tables."},
            )
            refused = await client.call_tool(
                "delete_document",
                {"document_key": _KEY, "confirmation_token": token},
            )
            still_there = await _lexical_hits(client, "tide")

        assert refused.is_error is True
        assert "invalid or has expired" in text_of(refused)
        assert still_there

    async def test_replace_schema_changes_nothing_until_the_token_returns(
        self, seeded_store: GraphStore
    ) -> None:
        """The stored schema changes only after the client confirms the preview."""
        async with Client(graph_server(seeded_store)) as client:
            stored = await client.call_tool("get_schema", {})
            preview = await client.call_tool("replace_schema", {"schema": "operations"})
            token = preview.structured_content["confirmation_token"]
            unchanged = await client.call_tool("get_schema", {})

            applied = await client.call_tool(
                "replace_schema",
                {"schema": "operations", "confirmation_token": token},
            )
            job = await finish_job(client, applied.structured_content["id"])
            replaced = await client.call_tool("get_schema", {})

        assert (
            unchanged.structured_content["schema"]["name"]
            == stored.structured_content["schema"]["name"]
        )
        assert job["state"] == "done"
        assert (
            replaced.structured_content["schema"]["name"]
            != stored.structured_content["schema"]["name"]
        )

    async def test_read_only_server_refuses_before_any_preview(
        self, seeded_store: GraphStore
    ) -> None:
        """A read-only server returns an error and no preview or token."""
        async with Client(graph_server(seeded_store, read_only=True)) as client:
            result = await client.call_tool("delete_document", {"document_key": _KEY})

        assert result.is_error is True
        assert "read-only" in text_of(result)
        assert "confirmation_token" not in (result.structured_content or {})
