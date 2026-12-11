"""Exercise destructive graph tools through the in-memory MCP client.

A client without form elicitation receives a preview and a single-use token.
The change runs only when the token comes back, and only while the previewed
state is still current.
"""

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from mcp import Client

from agrag.cypher.stored_schema import read_stored_schema_query
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.schema.loader import load_schema
from agrag.schema.stored import read_stored_schema
from tests.integration._backend import isolated_test_store
from tests.integration.agents.mcp_server._graph_client import (
    finish_job,
    graph_server,
    run_job,
    text_of,
)
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    NoEntityExtractor,
)


_KEY = "notes/harbor.txt"


@pytest.fixture
async def seeded_store() -> AsyncIterator[GraphStore]:
    """Yield a store whose graph has a schema and one lighthouse document."""
    async with isolated_test_store() as (store, _environment):
        async with Client(graph_server(store)) as client:
            await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
            await run_job(
                client,
                "agrag_add_document",
                {"document_key": _KEY, "text": "The lighthouse logged ferries."},
            )
        yield store


class _InterleavedStore:
    """Forward to a store and let another writer publish between two schema reads.

    After arming, the second read of the stored schema runs the publish after it
    returns. That read sits between the approval check and the write that the
    approved change makes, so a publish there is invisible to the check.
    """

    def __init__(
        self, inner: GraphStore, publish: Callable[[], Awaitable[None]]
    ) -> None:
        self._inner = inner
        self._publish = publish
        self.armed = False
        self._schema_reads = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def execute_read(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        rows = await self._inner.execute_read(query, parameters, timeout=timeout)
        if self.armed and query == read_stored_schema_query():
            self._schema_reads += 1
            if self._schema_reads == 2:
                self.armed = False
                await self._publish()
        return rows


async def _lexical_hits(client: Client, query: str) -> list[Any]:
    """Return the evidence hits of a lexical search."""
    found = await client.call_tool(
        "agrag_search_evidence", {"query": query, "mode": "lexical"}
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
            preview = await client.call_tool(
                "agrag_delete_document", {"document_key": _KEY}
            )
            token = preview.structured_content["confirmation_token"]
            before_apply = await _lexical_hits(client, "lighthouse")

            applied = await client.call_tool(
                "agrag_delete_document",
                {"document_key": _KEY, "confirmation_token": token},
            )
            job = await finish_job(client, applied.structured_content["job_id"])
            after_apply = await _lexical_hits(client, "lighthouse")

        assert before_apply
        assert job["state"] == "done"
        assert after_apply == []

    async def test_token_is_refused_when_the_document_changed_after_preview(
        self, seeded_store: GraphStore
    ) -> None:
        """A token whose previewed text has changed cannot remove the document."""
        async with Client(graph_server(seeded_store)) as client:
            preview = await client.call_tool(
                "agrag_delete_document", {"document_key": _KEY}
            )
            token = preview.structured_content["confirmation_token"]
            await run_job(
                client,
                "agrag_update_document",
                {"document_key": _KEY, "text": "The harbor log lists tide tables."},
            )
            refused = await client.call_tool(
                "agrag_delete_document",
                {"document_key": _KEY, "confirmation_token": token},
            )
            still_there = await _lexical_hits(client, "tide")

        assert refused.is_error is True
        assert "invalid or has expired" in text_of(refused)
        assert still_there

    async def test_token_applies_while_the_document_has_a_pending_job(
        self, seeded_store: GraphStore
    ) -> None:
        """A live job on the document does not invalidate the approval."""
        await seeded_store.execute_write(
            "MATCH (job:CutoverJob {document_key: $key}) "
            "SET job.state = 'pending', job.lease_expires_at_ms = $expires_at",
            {
                "key": _KEY,
                "expires_at": int(
                    (datetime.now(UTC) + timedelta(hours=1)).timestamp() * 1000
                ),
            },
        )
        async with Client(graph_server(seeded_store)) as client:
            preview = await client.call_tool(
                "agrag_delete_document", {"document_key": _KEY}
            )
            token = preview.structured_content["confirmation_token"]
            applied = await client.call_tool(
                "agrag_delete_document",
                {"document_key": _KEY, "confirmation_token": token},
            )
            if applied.is_error is False:
                await finish_job(client, applied.structured_content["job_id"])

        assert applied.is_error is False, text_of(applied)
        assert "job_id" in applied.structured_content

    async def test_token_applies_after_the_live_job_renews_its_lease(
        self, seeded_store: GraphStore
    ) -> None:
        """A lease renewal after the preview does not invalidate the approval."""
        await seeded_store.execute_write(
            "MATCH (job:CutoverJob {document_key: $key}) "
            "SET job.state = 'pending', job.lease_expires_at_ms = $expires_at",
            {
                "key": _KEY,
                "expires_at": int(
                    (datetime.now(UTC) + timedelta(hours=1)).timestamp() * 1000
                ),
            },
        )
        async with Client(graph_server(seeded_store)) as client:
            preview = await client.call_tool(
                "agrag_delete_document", {"document_key": _KEY}
            )
            token = preview.structured_content["confirmation_token"]
            await seeded_store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) "
                "SET job.lease_expires_at_ms = $expires_at",
                {
                    "key": _KEY,
                    "expires_at": int(
                        (datetime.now(UTC) + timedelta(hours=2)).timestamp() * 1000
                    ),
                },
            )
            applied = await client.call_tool(
                "agrag_delete_document",
                {"document_key": _KEY, "confirmation_token": token},
            )
            if applied.is_error is False:
                await finish_job(client, applied.structured_content["job_id"])

        assert applied.is_error is False, text_of(applied)
        assert "job_id" in applied.structured_content

    async def test_replace_schema_changes_nothing_until_the_token_returns(
        self, seeded_store: GraphStore
    ) -> None:
        """The stored schema changes only after the client confirms the preview."""
        async with Client(graph_server(seeded_store)) as client:
            stored = await client.call_tool("agrag_get_schema", {})
            preview = await client.call_tool(
                "agrag_replace_schema", {"schema": "operations"}
            )
            token = preview.structured_content["confirmation_token"]
            unchanged = await client.call_tool("agrag_get_schema", {})

            applied = await client.call_tool(
                "agrag_replace_schema",
                {"schema": "operations", "confirmation_token": token},
            )
            job = await finish_job(client, applied.structured_content["job_id"])
            replaced = await client.call_tool("agrag_get_schema", {})

        assert (
            unchanged.structured_content["schema"]["name"]
            == stored.structured_content["schema"]["name"]
        )
        assert job["state"] == "done"
        assert (
            replaced.structured_content["schema"]["name"]
            != stored.structured_content["schema"]["name"]
        )

    async def test_cached_graph_uses_schema_replaced_by_another_server(
        self, seeded_store: GraphStore
    ) -> None:
        """A server writes under a schema that another server published."""
        async with (
            Client(graph_server(seeded_store)) as first,
            Client(graph_server(seeded_store)) as second,
        ):
            await run_job(
                first,
                "agrag_add_document",
                {"document_key": "first", "text": "First document."},
            )
            preview = await second.call_tool(
                "agrag_replace_schema", {"schema": "operations"}
            )
            token = preview.structured_content["confirmation_token"]
            applied = await second.call_tool(
                "agrag_replace_schema",
                {"schema": "operations", "confirmation_token": token},
            )
            replacement = await finish_job(second, applied.structured_content["job_id"])
            assert replacement["state"] == "done"
            write = await run_job(
                first,
                "agrag_add_document",
                {"document_key": "second", "text": "Second document."},
            )
            assert write["state"] == "done", write
            stored = await read_stored_schema(seeded_store)

        assert stored is not None
        assert stored.name == load_schema("operations").name

    async def test_replace_schema_refuses_a_schema_published_after_the_preview(
        self, seeded_store: GraphStore
    ) -> None:
        """An approved replacement keeps a schema that another writer published."""

        async def publish_legal() -> None:
            await Graph.open(
                schema="legal",
                graph_store=seeded_store,
                embedder=BagOfWordsEmbedder(),
                extractor=NoEntityExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
                max_llm_pairs=0,
                replace_schema=True,
                close_stores_on_error=False,
            )

        racing = _InterleavedStore(seeded_store, publish_legal)
        async with Client(graph_server(racing)) as client:
            preview = await client.call_tool(
                "agrag_replace_schema", {"schema": "operations"}
            )
            token = preview.structured_content["confirmation_token"]
            racing.armed = True
            applied = await client.call_tool(
                "agrag_replace_schema",
                {"schema": "operations", "confirmation_token": token},
            )
            job = await finish_job(client, applied.structured_content["job_id"])
        stored = await read_stored_schema(seeded_store)

        assert job["state"] == "failed"
        assert stored is not None
        assert stored.name == load_schema("legal").name

    async def test_read_only_server_refuses_before_any_preview(
        self, seeded_store: GraphStore
    ) -> None:
        """A read-only server returns an error and no preview or token."""
        async with Client(graph_server(seeded_store, read_only=True)) as client:
            result = await client.call_tool(
                "agrag_delete_document", {"document_key": _KEY}
            )

        assert result.is_error is True
        assert "read-only" in text_of(result)
        assert "confirmation_token" not in (result.structured_content or {})
