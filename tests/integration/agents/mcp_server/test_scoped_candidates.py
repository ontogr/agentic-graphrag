"""Candidate reads through MCP expose only documents in the server scope."""

from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from mcp import Client

from agrag.common.data_models.candidate import CandidateRecord
from agrag.graphdb.base import GraphStore
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration.agents.mcp_server._graph_client import text_of
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


async def _chunk_id(store: GraphStore, document_key: str) -> UUID:
    """Return one committed chunk of the named document."""
    rows = await store.execute_read(
        "MATCH (d:Document {document_key: $key})-[:HAS_PART]->(chunk:Chunk) "
        "RETURN chunk.id AS id LIMIT 1",
        {"key": document_key},
    )
    return UUID(str(rows[0]["id"]))


class TestMcpScopedCandidates:
    """Candidate grouping, counts and search respect the configured scope."""

    @pytest.fixture
    async def candidates(
        self, evidence_env: EvidenceEnv
    ) -> AsyncIterator[tuple[str, str, UUID, UUID]]:
        """Write one candidate key into an in-scope and an out-of-scope document."""
        token = uuid4().hex[:12]
        label = f"ScopedLabel{token}"
        text = f"scopedtext {token}"
        visible = await _chunk_id(evidence_env.store, evidence_env.keep)
        hidden = await _chunk_id(evidence_env.store, evidence_env.harbor)
        records = [
            CandidateRecord(
                kind="entity",
                label=label,
                text=text,
                reason="entity_band",
                chunk_id=visible,
                sighting_count=3,
            ),
            CandidateRecord(
                kind="entity",
                label=label,
                text=text,
                reason="entity_band",
                chunk_id=hidden,
                sighting_count=5,
            ),
        ]
        for record in records:
            await evidence_env.store.upsert_candidates([record])
        try:
            yield label, text, visible, hidden
        finally:
            await evidence_env.store.execute_write(
                "MATCH (c:Candidate) WHERE c.id IN $ids DETACH DELETE c",
                {"ids": [str(record.id) for record in records]},
            )

    def _settings(self, evidence_env: EvidenceEnv) -> McpServerSettings:
        """Allow only the document that holds the scoped candidate."""
        return McpServerSettings(
            scope_document_keys=evidence_env.keep,
            project_id=f"mcp-{uuid4().hex}",
            agent_id=f"agent-{uuid4().hex}",
            read_only=False,
        )

    async def test_grouping_counts_only_scoped_documents(
        self,
        evidence_env: EvidenceEnv,
        candidates: tuple[str, str, UUID, UUID],
    ) -> None:
        """A preview of one document never counts sightings from another."""
        label, _, visible, _ = candidates
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), self._settings(evidence_env)
        )
        async with Client(server) as client:
            listed = await client.call_tool("list_candidates", {"limit": 100})
            groups = [
                group
                for group in listed.structured_content["candidates"]
                if group["candidate"]["label"] == label
            ]

            assert len(groups) == 1
            assert groups[0]["sighting_count"] == 3
            assert set(groups[0]["chunk_ids"]) == {str(visible)}
            assert groups[0]["document_count"] == 1

    async def test_search_hides_excluded_documents(
        self,
        evidence_env: EvidenceEnv,
        candidates: tuple[str, str, UUID, UUID],
    ) -> None:
        """A word search does not return a candidate from an excluded document."""
        label, _, visible, _ = candidates
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), self._settings(evidence_env)
        )
        async with Client(server) as client:
            found = await client.call_tool("list_candidates", {"query": label.lower()})
            hits = [
                hit
                for hit in found.structured_content["candidates"]
                if hit["label"] == label
            ]

            assert len(hits) == 1
            assert hits[0]["sighting_count"] == 3
            assert hits[0]["chunk_id"] == str(visible)

    async def test_review_refuses_a_group_fully_inside_a_narrow_scope(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A narrow scope cannot run a group-wide review, even of visible records."""
        label = f"ScopedVisible{uuid4().hex[:12]}"
        visible = await _chunk_id(evidence_env.store, evidence_env.keep)
        record = CandidateRecord(
            kind="entity",
            label=label,
            text=f"visible {label}",
            reason="entity_band",
            chunk_id=visible,
            sighting_count=2,
        )
        await evidence_env.store.upsert_candidates([record])
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), self._settings(evidence_env)
        )
        try:
            async with Client(server) as client:
                preview = await client.call_tool(
                    "review_candidates", {"keys": [record.key], "action": "reject"}
                )
        finally:
            await evidence_env.store.execute_write(
                "MATCH (c:Candidate {id: $id}) DETACH DELETE c",
                {"id": str(record.id)},
            )

        assert preview.is_error is True
        assert "scope must be '*'" in text_of(preview)

    @pytest.mark.parametrize("action", ["approve", "reject"])
    async def test_review_refuses_a_group_with_hidden_records(
        self,
        evidence_env: EvidenceEnv,
        candidates: tuple[str, str, UUID, UUID],
        action: str,
    ) -> None:
        """A scoped review cannot change a group that also has hidden records."""
        label, _, _, _ = candidates
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), self._settings(evidence_env)
        )
        async with Client(server) as client:
            listed = await client.call_tool("list_candidates", {"limit": 100})
            key = next(
                group["key"]
                for group in listed.structured_content["candidates"]
                if group["candidate"]["label"] == label
            )
            preview = await client.call_tool(
                "review_candidates", {"keys": [key], "action": action}
            )
        states = await evidence_env.store.execute_read(
            "MATCH (c:Candidate {key: $key}) RETURN c.state AS state",
            {"key": key},
        )

        assert preview.is_error is True
        assert "scope must be '*'" in text_of(preview)
        assert sorted(row["state"] for row in states) == ["pending", "pending"]
