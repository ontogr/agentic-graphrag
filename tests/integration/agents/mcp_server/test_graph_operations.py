"""Exercise the graph operations exposed through the in-memory MCP client.

Each destructive operation shows a preview first and runs only after the
client returns its token. Long operations run as jobs that the client reads
with get_job.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from mcp import Client

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.vector_record import VectorKind
from agrag.cypher.cutover_job_write import acquire_lease_query
from agrag.cypher.match_blocks import fetch_keep_apart_query
from agrag.cypher.mcp_jobs import MCP_GRAPH_SCOPE_KEY
from agrag.cypher.resolution_read import list_matches_query
from agrag.graphdb.base import GraphStore
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration._backend import isolated_test_store
from tests.integration._fake_vector_store import FakeVectorStore
from tests.integration.agents.mcp_server._graph_client import (
    finish_job,
    graph_server,
    run_job,
    text_of,
)
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
)


_ENTITY_A = "11111111-1111-4111-8111-111111111111"
_ENTITY_B = "22222222-2222-4222-8222-222222222222"
_SCHEMA = {
    "name": "mcp-operations",
    "version": "1",
    "entities": [],
    "relations": [],
}


@pytest.fixture
async def empty_store() -> AsyncIterator[GraphStore]:
    """Yield an isolated store with no schema or vector placement."""
    async with isolated_test_store() as (store, _environment):
        yield store


@pytest.fixture
async def seeded_store(empty_store: GraphStore) -> AsyncIterator[GraphStore]:
    """Yield an isolated store with the default schema published."""
    async with Client(graph_server(empty_store)) as client:
        await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
    yield empty_store


async def confirm(
    client: Client, tool: str, arguments: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Preview a destructive call, then apply it with the returned token."""
    preview = await client.call_tool(tool, arguments)
    assert preview.is_error is False, text_of(preview)
    token = preview.structured_content["confirmation_token"]
    applied = await client.call_tool(tool, {**arguments, "confirmation_token": token})
    assert applied.is_error is False, text_of(applied)
    return preview.structured_content, applied.structured_content


async def seed_match(store: GraphStore) -> str:
    """Create two entities and one active match between them."""
    match_id = str(uuid4())
    await store.execute_write(
        "CREATE (a:_Node:Person {id: $a, name: 'Alpha', merge_key: 'person:alpha'}), "
        "(b:_Node:Person {id: $b, name: 'Beta', merge_key: 'person:beta'}), "
        "(a)-[r:MATCHES {id: $id, active: true, comparator: 'exact', "
        "score: 1.0, decided_at: '2026-01-01T00:00:00+00:00'}]->(b)",
        {"a": _ENTITY_A, "b": _ENTITY_B, "id": match_id},
    )
    return match_id


async def seed_near_duplicate_organizations(store: GraphStore) -> None:
    """Write two organization names that the fuzzy fast path merges, embedded."""
    names = [
        "Harborview Logistics Group Limited",
        "Harborview Logistics Group Limited.",
    ]
    vectors = await BagOfWordsEmbedder().embed(names)
    entities = [
        Entity(
            id=uuid4(),
            label="Organization",
            name=name,
            properties={},
            embedding=vector,
        )
        for name, vector in zip(names, vectors, strict=True)
    ]
    await store.upsert_nodes(
        "Organization", [entity.to_node_record() for entity in entities]
    )


class TestMcpGraphOperations:
    """Graph operations are confirmed, scoped, and reported as jobs."""

    async def test_apply_schema_additions_bootstraps_and_extends_the_schema(
        self, empty_store: GraphStore
    ) -> None:
        """An additive schema installs on an empty graph and adds a type later."""
        extended = {
            **_SCHEMA,
            "version": "2",
            "entities": [
                {"label": "Company", "description": "A company.", "properties": {}}
            ],
        }
        async with Client(graph_server(empty_store)) as client:
            first = await run_job(
                client, "agrag_apply_schema_additions", {"schema": _SCHEMA}
            )
            before = await client.call_tool("agrag_get_schema", {})
            second = await run_job(
                client, "agrag_apply_schema_additions", {"schema": extended}
            )
            after = await client.call_tool("agrag_get_schema", {})

        assert first["state"] == "done"
        assert second["state"] == "done"
        assert before.structured_content["schema"]["name"] == "mcp-operations"
        assert "Company" in [
            entity["label"] for entity in after.structured_content["schema"]["entities"]
        ]

    async def test_repair_and_prune_vectors_run_as_jobs(
        self, empty_store: GraphStore
    ) -> None:
        """A vector repair and a vector prune both finish as durable jobs."""
        vectors = FakeVectorStore()
        settings = McpServerSettings(read_only=False)
        server = build_server(
            empty_store,
            BagOfWordsEmbedder(),
            settings,
            vector_store=vectors,
        )
        async with Client(server) as client:
            await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
            await run_job(
                client,
                "agrag_add_document",
                {"document_key": "notes/harbor.txt", "text": "The harbor log."},
            )
            repaired = await run_job(client, "agrag_repair_vectors", {})
            _, applied = await confirm(client, "agrag_prune_vectors", {})
            pruned = await finish_job(client, applied["job_id"])

        assert repaired["state"] == "done"
        assert VectorKind.CHUNK.value in repaired["result"]["kinds"]
        assert pruned["state"] == "done"
        assert VectorKind.CHUNK.value in pruned["result"]["kinds"]

    async def test_deactivate_match_and_lift_keep_apart_require_a_token(
        self, seeded_store: GraphStore
    ) -> None:
        """A match stays active until approval, and the block lifts after approval."""
        match_id = await seed_match(seeded_store)
        async with Client(graph_server(seeded_store)) as client:
            preview, applied = await confirm(
                client, "agrag_deactivate_match", {"match_id": match_id}
            )
            job = await finish_job(client, applied["job_id"])
            rows = await seeded_store.execute_read(
                list_matches_query(),
                {
                    "entity_id": None,
                    "after_decided_at": None,
                    "after_id": None,
                    "limit": 100,
                },
            )
            blocks = await seeded_store.execute_read(
                fetch_keep_apart_query(),
                {
                    "entity_ids": [_ENTITY_A, _ENTITY_B],
                    "pending_job_id": None,
                },
            )
            lifted_preview, lifted = await confirm(
                client,
                "agrag_lift_keep_apart",
                {"entity_a_id": _ENTITY_A, "entity_b_id": _ENTITY_B},
            )
            await finish_job(client, lifted["job_id"])
            remaining = await seeded_store.execute_read(
                fetch_keep_apart_query(),
                {
                    "entity_ids": [_ENTITY_A, _ENTITY_B],
                    "pending_job_id": None,
                },
            )

        assert "match" in preview["preview"]
        # Both endpoints are left alone, so no resolved entity is rebuilt.
        assert job["result"]["matches"] == []
        assert [row for row in rows if str(row["match_id"]) == match_id][0][
            "active"
        ] is False
        assert blocks
        assert "block" in lifted_preview["preview"]
        assert remaining == []

    @pytest.mark.parametrize(
        "tool",
        [
            "agrag_deactivate_match",
            "agrag_lift_keep_apart",
        ],
    )
    async def test_quick_writes_are_refused_while_a_job_holds_the_graph_lease(
        self, seeded_store: GraphStore, tool: str
    ) -> None:
        """A quick write waits behind a running job, like the other graph writes."""
        match_id = await seed_match(seeded_store)
        arguments = {
            "agrag_deactivate_match": {"match_id": match_id},
            "agrag_lift_keep_apart": {
                "entity_a_id": _ENTITY_A,
                "entity_b_id": _ENTITY_B,
            },
        }[tool]
        async with Client(graph_server(seeded_store)) as client:
            await seeded_store.execute_write(
                "MATCH (lock:CutoverJob {document_key: $key}) "
                "SET lock.state = 'pending', lock.lease_token = $token, "
                "lock.lease_expires_at_ms = $expires_at",
                {
                    "key": MCP_GRAPH_SCOPE_KEY,
                    "token": str(uuid4()),
                    "expires_at": int(
                        (datetime.now(UTC) + timedelta(hours=1)).timestamp() * 1000
                    ),
                },
            )
            preview = await client.call_tool(tool, arguments)
            token = preview.structured_content["confirmation_token"]
            applied = await client.call_tool(
                tool, {**arguments, "confirmation_token": token}
            )

        assert applied.is_error is True
        assert "already running" in text_of(applied)

    async def test_consolidation_approval_applies_to_an_unchanged_graph(
        self, seeded_store: GraphStore
    ) -> None:
        """An approved consolidation runs when no entity has changed."""
        await seed_near_duplicate_organizations(seeded_store)
        async with Client(graph_server(seeded_store)) as client:
            _, applied = await confirm(client, "agrag_consolidate_entities", {})
            job = await finish_job(client, applied["job_id"])

        assert job["state"] == "done"
        assert job["result"]["would_match"] == []
        assert job["result"]["failures"] == []
        # Nothing is joined until the client answers the name questions.
        assert job["result"]["applied"] is False

    async def test_consolidation_preview_leaves_a_stale_cutover_job_alone(
        self, seeded_store: GraphStore
    ) -> None:
        """A consolidation preview writes nothing, even when a job lease expired."""
        now = datetime.now(UTC)
        expired_at_ms = int((now - timedelta(hours=1)).timestamp() * 1000)
        await seeded_store.execute_write(
            acquire_lease_query(),
            {
                "job_id": str(uuid4()),
                "document_key": "notes/stale.txt",
                "verb": "add",
                "lease_token": str(uuid4()),
                "lease_expires_at": expired_at_ms,
                "affected_entity_ids": [],
                "created_at": now.isoformat(),
            },
        )
        async with Client(graph_server(seeded_store)) as client:
            preview = await client.call_tool("agrag_consolidate_entities", {})
        jobs = await seeded_store.execute_read(
            "MATCH (job:CutoverJob {document_key: $key}) "
            "RETURN job.state AS state, job.lease_expires_at_ms AS expiry",
            {"key": "notes/stale.txt"},
        )

        assert preview.is_error is False, text_of(preview)
        assert jobs == [{"state": "pending", "expiry": expired_at_ms}]

    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [
            ("agrag_apply_communities", {}),
            ("agrag_consolidate_entities", {}),
            ("agrag_reevaluate_matches", {"entity_ids": []}),
        ],
        ids=["communities", "consolidate", "reevaluate"],
    )
    async def test_graph_wide_changes_run_as_jobs_after_confirmation(
        self,
        seeded_store: GraphStore,
        tool: str,
        arguments: dict[str, Any],
    ) -> None:
        """Approved graph-wide changes finish as durable jobs."""
        async with Client(graph_server(seeded_store)) as client:
            _, applied = await confirm(client, tool, arguments)
            job = await client.call_tool(
                "agrag_get_job", {"job_id": applied["job_id"], "wait_seconds": 20}
            )

        assert job.structured_content["state"] == "done"

    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [
            ("agrag_apply_schema_additions", {"schema": _SCHEMA}),
            ("agrag_delete_document", {"document_key": "notes/harbor.txt"}),
            ("agrag_deactivate_match", {"match_id": _ENTITY_A}),
            (
                "agrag_lift_keep_apart",
                {"entity_a_id": _ENTITY_A, "entity_b_id": _ENTITY_B},
            ),
            ("agrag_apply_communities", {}),
            ("agrag_consolidate_entities", {}),
            ("agrag_reevaluate_matches", {"entity_ids": []}),
        ],
    )
    async def test_read_only_server_refuses_before_a_preview(
        self,
        seeded_store: GraphStore,
        tool: str,
        arguments: dict[str, Any],
    ) -> None:
        """A read-only server refuses each destructive operation without a preview."""
        async with Client(graph_server(seeded_store, read_only=True)) as client:
            result = await client.call_tool(tool, arguments)

        assert result.is_error is True
        assert "read-only" in text_of(result)
        assert "confirmation_token" not in (result.structured_content or {})
