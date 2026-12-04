"""Exercise the graph operations exposed through the in-memory MCP client.

Each destructive operation shows a preview first and runs only after the
client returns its token. Long operations run as jobs that the client reads
with get_job.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from mcp import Client

from agrag.candidates.patch import candidate_patch
from agrag.candidates.review import list_candidates
from agrag.common.data_models.candidate import CandidateState
from agrag.common.data_models.candidate_review import CandidateQuery, CandidateRecord
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.vector_record import VectorKind
from agrag.cypher.cutover_job_write import acquire_lease_query
from agrag.cypher.match_blocks import fetch_keep_apart_query
from agrag.cypher.mcp_jobs import MCP_GRAPH_SCOPE_KEY
from agrag.cypher.resolution_read import list_matches_query
from agrag.graphdb.base import GraphStore
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from agrag.schema.stored import read_stored_schema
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
        await run_job(client, "apply_schema_additions", {"schema": "default"})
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


async def seed_candidate(
    client: Client, store: GraphStore, *, state: CandidateState = "pending"
) -> CandidateRecord:
    """Ingest a document and write one candidate that cites its chunk."""
    await run_job(
        client,
        "add_document",
        {"document_key": "notes/gamma.txt", "text": "Gamma is in the notes."},
    )
    rows = await store.execute_read(
        "MATCH (d:Document {document_key: $key})-[:HAS_PART]->(chunk:Chunk) "
        "RETURN chunk.id AS id LIMIT 1",
        {"key": "notes/gamma.txt"},
    )
    record = CandidateRecord(
        kind="entity",
        label="Person",
        text="Gamma",
        reason="proposed_type",
        chunk_id=UUID(str(rows[0]["id"])),
        state=state,
    )
    written = await store.upsert_candidates([record])
    assert written.written == 1
    return record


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
            first = await run_job(client, "apply_schema_additions", {"schema": _SCHEMA})
            before = await client.call_tool("get_schema", {})
            second = await run_job(
                client, "apply_schema_additions", {"schema": extended}
            )
            after = await client.call_tool("get_schema", {})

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
            await run_job(client, "apply_schema_additions", {"schema": "default"})
            await run_job(
                client,
                "add_document",
                {"document_key": "notes/harbor.txt", "text": "The harbor log."},
            )
            repaired = await run_job(client, "repair_vectors", {})
            _, applied = await confirm(client, "prune_vectors", {})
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
                client, "deactivate_match", {"match_id": match_id}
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
                "lift_keep_apart",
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

    async def test_review_refuses_an_unknown_candidate_key_on_the_full_scope(
        self, seeded_store: GraphStore
    ) -> None:
        """An unknown candidate key is reported as unknown, not as out of scope."""
        async with Client(graph_server(seeded_store)) as client:
            refused = await client.call_tool(
                "review_candidates", {"keys": ["missing"], "action": "reject"}
            )

        assert refused.is_error is True
        assert "does not exist" in text_of(refused)

    async def test_candidate_review_and_prune_change_only_after_approval(
        self, seeded_store: GraphStore
    ) -> None:
        """Rejecting and pruning candidates both wait for a token."""
        async with Client(graph_server(seeded_store)) as client:
            record = await seed_candidate(client, seeded_store)
            _, rejected_applied = await confirm(
                client,
                "review_candidates",
                {"keys": [record.key], "action": "reject"},
            )
            rejected = await finish_job(client, rejected_applied["job_id"])
            groups = await list_candidates(
                seeded_store, CandidateQuery(state="rejected")
            )
            replay = await client.call_tool(
                "review_candidates", {"keys": [record.key], "action": "reject"}
            )
            _, pruned_applied = await confirm(
                client, "prune_candidates", {"include_rejected": True}
            )
            pruned = await finish_job(client, pruned_applied["job_id"])
            after = await list_candidates(seeded_store, CandidateQuery(state=None))

        assert rejected["result"]["changed"] == [record.key]
        assert [group.key for group in groups] == [record.key]
        assert replay.is_error is True
        assert pruned["result"]["deleted"] == 1
        assert after == []

    async def test_reject_undoes_an_approved_candidate_group(
        self, seeded_store: GraphStore
    ) -> None:
        """Rejecting an approved candidate group moves it to rejected."""
        async with Client(graph_server(seeded_store)) as client:
            record = await seed_candidate(client, seeded_store, state="approved")
            _, applied = await confirm(
                client,
                "review_candidates",
                {"keys": [record.key], "action": "reject"},
            )
            rejected = await finish_job(client, applied["job_id"])
            groups = await list_candidates(
                seeded_store, CandidateQuery(state="rejected")
            )

        assert rejected["result"]["changed"] == [record.key]
        assert [group.key for group in groups] == [record.key]

    @pytest.mark.parametrize(
        "tool",
        [
            "deactivate_match",
            "lift_keep_apart",
            "review_candidates",
            "prune_candidates",
        ],
    )
    async def test_quick_writes_are_refused_while_a_job_holds_the_graph_lease(
        self, seeded_store: GraphStore, tool: str
    ) -> None:
        """A quick write waits behind a running job, like the other graph writes."""
        match_id = await seed_match(seeded_store)
        arguments = {
            "deactivate_match": {"match_id": match_id},
            "lift_keep_apart": {"entity_a_id": _ENTITY_A, "entity_b_id": _ENTITY_B},
            "review_candidates": {"keys": ["missing"], "action": "reject"},
            "prune_candidates": {"include_rejected": True},
        }[tool]
        async with Client(graph_server(seeded_store)) as client:
            if tool == "review_candidates":
                record = await seed_candidate(client, seeded_store)
                arguments = {**arguments, "keys": [record.key]}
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

    async def test_review_reaches_a_key_below_the_first_page_of_groups(
        self, seeded_store: GraphStore
    ) -> None:
        """A key ranked past the first page of candidate groups can be reviewed."""
        busy = [
            CandidateRecord(
                kind="entity",
                label="Person",
                text=f"Busy {index}",
                reason="entity_band",
                chunk_id=uuid4(),
                sighting_count=2,
            )
            for index in range(201)
        ]
        quiet = CandidateRecord(
            kind="entity",
            label="Person",
            text="Quiet",
            reason="entity_band",
            chunk_id=uuid4(),
            sighting_count=1,
        )
        rows = [
            {**record.model_dump(mode="json"), "key": record.key}
            for record in [*busy, quiet]
        ]
        await seeded_store.execute_write(
            "UNWIND $rows AS properties CREATE (c:Candidate) SET c += properties",
            {"rows": rows},
        )
        async with Client(graph_server(seeded_store)) as client:
            _, applied = await confirm(
                client,
                "review_candidates",
                {"keys": [quiet.key], "action": "reject"},
            )
            rejected = await finish_job(client, applied["job_id"])

        assert rejected["result"]["changed"] == [quiet.key]

    async def test_consolidation_approval_applies_to_an_unchanged_graph(
        self, seeded_store: GraphStore
    ) -> None:
        """An approved consolidation applies when no entity has changed."""
        await seed_near_duplicate_organizations(seeded_store)
        async with Client(graph_server(seeded_store)) as client:
            _, applied = await confirm(client, "consolidate_entities", {})
            job = await finish_job(client, applied["job_id"])

        assert job["state"] == "done"
        assert len(job["result"]["would_match"]) == 1
        assert job["result"]["applied"] is True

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
            preview = await client.call_tool("consolidate_entities", {})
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
            ("apply_communities", {}),
            ("consolidate_entities", {}),
            ("reevaluate_matches", {"entity_ids": []}),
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
                "get_job", {"job_id": applied["job_id"], "wait_seconds": 20}
            )

        assert job.structured_content["state"] == "done"

    @pytest.mark.parametrize("tool", ["convert_candidates", "apply_schema_patch"])
    async def test_patch_operations_run_as_jobs_after_confirmation(
        self, seeded_store: GraphStore, tool: str
    ) -> None:
        """A patch from the stored schema can be converted or applied."""
        schema = await read_stored_schema(seeded_store)
        assert schema is not None
        patch = await candidate_patch(seeded_store, schema)
        async with Client(graph_server(seeded_store)) as client:
            _, applied = await confirm(
                client, tool, {"patch": patch.model_dump(mode="json")}
            )
            job = await client.call_tool(
                "get_job", {"job_id": applied["job_id"], "wait_seconds": 20}
            )

        assert job.structured_content["state"] == "done"

    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [
            ("apply_schema_additions", {"schema": _SCHEMA}),
            ("deactivate_match", {"match_id": _ENTITY_A}),
            ("lift_keep_apart", {"entity_a_id": _ENTITY_A, "entity_b_id": _ENTITY_B}),
            ("review_candidates", {"keys": ["missing"], "action": "reject"}),
            ("prune_candidates", {"include_rejected": True}),
            ("convert_candidates", {"patch": {}}),
            ("apply_communities", {}),
            ("consolidate_entities", {}),
            ("reevaluate_matches", {"entity_ids": []}),
            ("apply_schema_patch", {"patch": {}}),
        ],
    )
    async def test_read_only_server_refuses_before_a_preview(
        self,
        seeded_store: GraphStore,
        tool: str,
        arguments: dict[str, Any],
    ) -> None:
        """A read-only server refuses each new operation without a preview."""
        async with Client(graph_server(seeded_store, read_only=True)) as client:
            result = await client.call_tool(tool, arguments)

        assert result.is_error is True
        assert "read-only" in text_of(result)
        assert "confirmation_token" not in (result.structured_content or {})
