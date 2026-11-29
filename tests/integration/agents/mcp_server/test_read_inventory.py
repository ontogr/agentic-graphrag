"""Focused behavior tests for the MCP graph and schema read tools."""

from typing import Any
from uuid import UUID, uuid4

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
            "get_candidate_patch",
            "list_matches",
            "preview_communities",
        ):
            assert name in by_name
            assert by_name[name].annotations is not None
            assert by_name[name].annotations.read_only_hint is True
            assert by_name[name].output_schema is not None
        assert "format" in by_name["get_schema"].input_schema["properties"]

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
                client, "get_schema", {"format": "json_schema"}
            )
            jsonld = await _structured(client, "get_schema", {"format": "jsonld"})
            shacl = await _structured(client, "get_schema", {"format": "shacl"})

        assert canonical["format"] == "agrag"
        assert [item["label"] for item in canonical["schema"]["entities"]] == [
            "Company"
        ]
        assert json_schema["format"] == "json_schema"
        assert json_schema["schema"]["title"] == "mcp-formats"
        assert jsonld["format"] == "jsonld"
        assert any(item["@type"] == "owl:Class" for item in jsonld["schema"]["@graph"])
        assert shacl["format"] == "shacl"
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

    async def test_get_candidate_patch_uses_only_scoped_candidates(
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
                count=3,
            )
            for chunk_id in (visible, hidden)
        ]
        for record in records:
            await evidence_env.store.upsert_candidates([record])
        try:
            async with Client(self._server(evidence_env)) as client:
                patch = await _structured(client, "get_candidate_patch", {})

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

    async def test_list_matches_keeps_only_visible_endpoints(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """List each kind with a bounded typed result and no scope argument."""
        async with Client(self._server(evidence_env)) as client:
            active = await _structured(client, "list_matches", {})
            blocks = await _structured(client, "list_matches", {"kind": "blocks"})
            refused = await client.call_tool(
                "list_matches", {"kind": "blocks", "entity_id": str(uuid4())}
            )

        assert active == {"kind": "active", "result": []}
        assert blocks == {"kind": "blocks", "result": []}
        assert refused.is_error is True
        assert "entity_id applies only to active matches" in str(refused.content)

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
