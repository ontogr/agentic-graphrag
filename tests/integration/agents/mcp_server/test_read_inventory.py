"""Focused behavior tests for the MCP graph and schema read tools."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from mcp import Client
from mcp.server import MCPServer

from agrag.common.data_models.candidate import CandidateRecord
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.graphdb.base import GraphStore
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration._schema_fixtures import publish_fixture_schema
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


async def _structured(
    client: Client, name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Call a tool and return its structured content, failing on a tool error."""
    result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    return result.structured_content


async def _seed_hidden_then_visible(
    store: GraphStore,
    *,
    visible_chunk: UUID,
    hidden_chunk: UUID,
    relation: str,
    time_property: str,
    visible_from: int = 3,
) -> list[str]:
    """Seed four matches or blocks; rows from ``visible_from`` on are in scope."""
    ids: list[str] = []
    base = datetime(2026, 1, 1, tzinfo=UTC)
    for index in range(4):
        edge_id = uuid4()
        first, second = uuid4(), uuid4()
        chunk = visible_chunk if index >= visible_from else hidden_chunk
        decided_at = (base + timedelta(seconds=index)).isoformat()
        await store.execute_write(
            f"CREATE (a:_Node {{id: $first, name: 'a'}})-"
            f"[m:{relation} {{id: $edge, active: true, comparator: 'exact', "
            f"score: 1.0, source: 'model', reason: null, "
            f"{time_property}: $at}}]->"
            "(b:_Node {id: $second, name: 'b'}) "
            "WITH a, b MATCH (chunk:Chunk {id: $chunk}) "
            "CREATE (chunk)-[:MENTIONED_IN]->(a) "
            "CREATE (chunk)-[:MENTIONED_IN]->(b)",
            {
                "first": str(first),
                "second": str(second),
                "edge": str(edge_id),
                "at": decided_at,
                "chunk": str(chunk),
            },
        )
        ids.append(str(edge_id))
    return ids


class TestReadInventory:
    """The graph and schema reads stay scoped, bounded and read-only."""

    def _server(self, env: EvidenceEnv, **overrides: Any) -> MCPServer:
        """Build a server whose scope holds the Keep document only."""
        settings = McpServerSettings(
            scope_document_keys=env.keep,
            project_id=f"mcp-{uuid4().hex}",
            agent_id=f"agent-{uuid4().hex}",
            _env_file=None,
            **overrides,
        )
        return build_server(env.store, BagOfWordsEmbedder(), settings)

    async def test_new_tools_are_registered_as_read_only(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Register the new reads as read-only tools with output schemas."""
        async with Client(self._server(evidence_env)) as client:
            listing = await client.list_tools()

        by_name = {tool.name: tool for tool in listing.tools}
        for name in (
            "build_candidate_patch",
            "list_matches",
            "preview_communities",
        ):
            assert name in by_name
            annotations = by_name[name].annotations
            if annotations is None:
                pytest.fail(f"{name} must expose its tool annotations")
            assert annotations.read_only_hint is True
            assert by_name[name].output_schema is not None
        assert "schema_format" in by_name["get_schema"].input_schema["properties"]

    async def test_get_schema_exports_the_requested_format(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Return the stored schema in each supported export format."""
        schema = GraphSchema(
            name="mcp-formats",
            version="1",
            entities=[EntityType(label="Company", description="A company.")],
            relations=[],
        )
        await publish_fixture_schema(evidence_env.store, schema)

        async with Client(self._server(evidence_env)) as client:
            canonical = await _structured(client, "get_schema", {})
            json_schema = await _structured(
                client, "get_schema", {"schema_format": "json_schema"}
            )
            jsonld = await _structured(
                client, "get_schema", {"schema_format": "jsonld"}
            )
            shacl = await _structured(client, "get_schema", {"schema_format": "shacl"})

        assert canonical["schema_format"] == "canonical"
        assert [item["label"] for item in canonical["schema"]["entities"]] == [
            "Company"
        ]
        assert json_schema["schema_format"] == "json_schema"
        assert json_schema["schema"]["title"] == "mcp-formats"
        assert jsonld["schema_format"] == "jsonld"
        assert any(item["@type"] == "owl:Class" for item in jsonld["schema"]["@graph"])
        assert shacl["schema_format"] == "shacl"
        assert "sh:NodeShape" in shacl["schema"]

    async def test_document_status_is_scope_checked(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Read the status of an in-scope key and refuse an out-of-scope one."""
        async with Client(self._server(evidence_env)) as client:
            status = await _structured(
                client, "list_documents", {"document_key": evidence_env.keep}
            )
            refused = await client.call_tool(
                "list_documents", {"document_key": evidence_env.viber}
            )

        assert status["document_key"] == evidence_env.keep
        assert status["state"] == "current"
        assert refused.is_error is True
        assert "outside the configured scope" in str(refused.content)

    async def test_build_candidate_patch_uses_only_scoped_candidates(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Approved candidates from hidden documents do not enter the patch."""
        token = uuid4().hex[:10]
        label = f"PatchLabel{token}"
        schema = GraphSchema(name="mcp-patch", version="1", entities=[], relations=[])
        await publish_fixture_schema(evidence_env.store, schema)
        visible = await _chunk_id(evidence_env.store, evidence_env.keep)
        hidden = await _chunk_id(evidence_env.store, evidence_env.harbor)
        records = [
            CandidateRecord(
                kind="entity",
                label=label,
                text=f"patchtext {token}",
                reason="entity_band",
                chunk_id=chunk_id,
                state="approved",
                sighting_count=3,
            )
            for chunk_id in (visible, hidden)
        ]
        for record in records:
            await evidence_env.store.upsert_candidates([record])
        try:
            async with Client(self._server(evidence_env)) as client:
                patch = await _structured(client, "build_candidate_patch", {})

            assert patch["candidate_ids"] == [str(records[0].id)]
            assert any(
                addition["label"] == label
                for addition in patch["additions"]["entities"]
            )
        finally:
            await evidence_env.store.execute_write(
                "MATCH (c:Candidate) WHERE c.id IN $ids DETACH DELETE c",
                {"ids": [str(record.id) for record in records]},
            )

    async def test_build_candidate_patch_includes_all_approved_groups(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Include approved groups beyond the first page."""
        token = uuid4().hex[:10]
        await publish_fixture_schema(
            evidence_env.store,
            GraphSchema(name="mcp-patch-pages", version="1", entities=[], relations=[]),
        )
        chunk_id = await _chunk_id(evidence_env.store, evidence_env.keep)
        records = [
            CandidateRecord(
                kind="entity",
                label=f"Page{token}{index}",
                text=f"page {token} {index}",
                reason="entity_band",
                chunk_id=chunk_id,
                state="approved",
                sighting_count=3,
            )
            for index in range(501)
        ]
        await evidence_env.store.upsert_candidates(records)
        try:
            async with Client(
                self._server(evidence_env, max_response_chars=1000000)
            ) as client:
                patch = await _structured(client, "build_candidate_patch", {})
            assert set(patch["candidate_ids"]) == {str(record.id) for record in records}
        finally:
            await evidence_env.store.execute_write(
                "MATCH (c:Candidate) WHERE c.id IN $ids DETACH DELETE c",
                {"ids": [str(record.id) for record in records]},
            )

    async def test_list_matches_returns_empty_kinds_and_refuses_entity_id_on_blocks(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """List each kind with a bounded typed result and no scope argument."""
        async with Client(self._server(evidence_env)) as client:
            active = await _structured(client, "list_matches", {})
            blocks = await _structured(client, "list_matches", {"kind": "blocks"})
            refused = await client.call_tool(
                "list_matches", {"kind": "blocks", "entity_id": str(uuid4())}
            )

        assert active == {"kind": "active", "matches": [], "next_after_key": None}
        assert blocks == {"kind": "blocks", "matches": [], "next_after_key": None}
        assert refused.is_error is True
        assert "entity_id applies only to active matches" in str(refused.content)

    async def test_list_matches_scans_past_hidden_rows(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Visible matches are returned even when earlier pages are hidden."""
        store = evidence_env.store
        visible = await _chunk_id(store, evidence_env.keep)
        hidden = await _chunk_id(store, evidence_env.harbor)
        match_ids = await _seed_hidden_then_visible(
            store,
            visible_chunk=visible,
            hidden_chunk=hidden,
            relation="MATCHES",
            time_property="decided_at",
        )
        block_ids = await _seed_hidden_then_visible(
            store,
            visible_chunk=visible,
            hidden_chunk=hidden,
            relation="KEEP_APART",
            time_property="created_at",
        )
        try:
            async with Client(self._server(evidence_env)) as client:
                matches = await _structured(client, "list_matches", {"limit": 2})
                blocks = await _structured(
                    client, "list_matches", {"kind": "blocks", "limit": 2}
                )
        finally:
            await store.execute_write(
                "MATCH ()-[m:MATCHES|KEEP_APART]->() WHERE m.id IN $ids DELETE m",
                {"ids": match_ids + block_ids},
            )
            await store.execute_write(
                "MATCH (n:_Node) WHERE n.name IN ['a', 'b'] DETACH DELETE n"
            )

        assert [row["match_id"] for row in matches["matches"]] == [match_ids[-1]]
        assert [row["match_id"] for row in blocks["matches"]] == [block_ids[-1]]

    async def test_list_matches_pages_by_next_after_key_past_hidden_rows(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Walking next_after_key returns every visible row exactly once.

        The first row is hidden and the rest are visible, so a two-row page
        holds rows that the scan read past the page limit. The cursor must
        come from the last returned row, or the third match would be skipped.
        """
        store = evidence_env.store
        visible = await _chunk_id(store, evidence_env.keep)
        hidden = await _chunk_id(store, evidence_env.harbor)
        match_ids = await _seed_hidden_then_visible(
            store,
            visible_chunk=visible,
            hidden_chunk=hidden,
            relation="MATCHES",
            time_property="decided_at",
            visible_from=1,
        )
        seen: list[str] = []
        try:
            async with Client(self._server(evidence_env)) as client:
                arguments: dict[str, Any] = {"limit": 2}
                for _ in range(len(match_ids)):
                    page = await _structured(client, "list_matches", arguments)
                    seen.extend(row["match_id"] for row in page["matches"])
                    if page["next_after_key"] is None:
                        break
                    arguments = {"limit": 2, "after_key": page["next_after_key"]}
        finally:
            await store.execute_write(
                "MATCH ()-[m:MATCHES]->() WHERE m.id IN $ids DELETE m",
                {"ids": match_ids},
            )
            await store.execute_write(
                "MATCH (n:_Node) WHERE n.name IN ['a', 'b'] DETACH DELETE n"
            )

        assert seen == match_ids[1:]

    async def test_list_candidates_pages_groups_by_next_offset(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Walking next_offset lists each seeded pending group exactly once."""
        token = uuid4().hex[:10]
        labels = [f"PageLabel{token}{index}" for index in range(3)]
        visible = await _chunk_id(evidence_env.store, evidence_env.keep)
        records = [
            CandidateRecord(
                kind="entity",
                label=label,
                text=f"pagetext {token} {index}",
                reason="entity_band",
                chunk_id=visible,
                sighting_count=3,
            )
            for index, label in enumerate(labels)
        ]
        await evidence_env.store.upsert_candidates(records)
        seen: list[str] = []
        try:
            async with Client(self._server(evidence_env)) as client:
                arguments: dict[str, Any] = {"limit": 1}
                for _ in range(200):
                    page = await _structured(client, "list_candidates", arguments)
                    seen.extend(row["candidate"]["label"] for row in page["candidates"])
                    if page["next_offset"] is None:
                        break
                    arguments = {"limit": 1, "offset": page["next_offset"]}
        finally:
            await evidence_env.store.execute_write(
                "MATCH (c:Candidate) WHERE c.id IN $ids DETACH DELETE c",
                {"ids": [str(record.id) for record in records]},
            )

        assert sorted(label for label in seen if token in label) == sorted(labels)
        assert len(seen) == len(set(seen))

    async def test_preview_communities_is_a_dry_run(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Return an empty, unapplied report without writing a Community."""
        schema = GraphSchema(
            name="mcp-communities", version="1", entities=[], relations=[]
        )
        await publish_fixture_schema(evidence_env.store, schema)

        async with Client(self._server(evidence_env)) as client:
            report = await _structured(client, "preview_communities", {})

        assert report["applied"] is False
        assert report["communities"] == []
        rows = await evidence_env.store.execute_read(
            "MATCH (c:Community) RETURN count(c) AS count", {}
        )
        assert rows[0]["count"] == 0
