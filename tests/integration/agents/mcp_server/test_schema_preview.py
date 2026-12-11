"""Schema previews through MCP never read files from the server host."""

import json
from pathlib import Path
from uuid import uuid4

from mcp import Client

from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from agrag.schema.canonical import dump_schema
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


def _schema_file(path: Path, label: str) -> Path:
    """Write a valid local schema file carrying a distinctive entity label."""
    schema = GraphSchema(
        name="host-only",
        version="1",
        entities=[EntityType(label=label, description="Host-only schema text")],
        relations=[],
    )
    path.write_text(json.dumps(dump_schema(schema)), encoding="utf-8")
    return path


class TestMcpSchemaPreview:
    """Only shipped names and in-memory schema data can be previewed."""

    def _client(self, evidence_env: EvidenceEnv) -> Client:
        """Build a server with default settings and no writable tools required."""
        settings = McpServerSettings(
            project_id=f"mcp-{uuid4().hex}", agent_id=f"agent-{uuid4().hex}"
        )
        return Client(build_server(evidence_env.store, BagOfWordsEmbedder(), settings))

    async def test_preview_refuses_a_local_schema_file(
        self, evidence_env: EvidenceEnv, tmp_path: Path
    ) -> None:
        """A client cannot turn an in-memory preview into a host file read."""
        label = f"HostOnly{uuid4().hex[:10]}"
        path = _schema_file(tmp_path / "host-schema.json", label)

        async with self._client(evidence_env) as client:
            previewed = await client.call_tool(
                "agrag_preview_schema_source",
                {"source_type": "canonical", "schema_source": str(path)},
            )

            assert previewed.is_error is True
            assert label not in str(previewed)

    async def test_preview_refuses_a_file_in_extends(
        self, evidence_env: EvidenceEnv, tmp_path: Path
    ) -> None:
        """Inline JSON cannot reach a host file through extends."""
        label = f"ExtendedOnly{uuid4().hex[:10]}"
        path = _schema_file(tmp_path / "base-schema.json", label)
        source = json.dumps(
            {"name": "child", "version": "1", "entities": [], "extends": str(path)}
        )

        async with self._client(evidence_env) as client:
            previewed = await client.call_tool(
                "agrag_preview_schema_source",
                {"source_type": "canonical", "schema_source": source},
            )

            assert previewed.is_error is True
            assert label not in str(previewed)

    async def test_preview_accepts_shipped_names_and_inline_json(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The safe forms of input still produce a canonical schema."""
        label = f"InlineOnly{uuid4().hex[:10]}"
        schema = GraphSchema(
            name="inline",
            version="1",
            entities=[EntityType(label=label, description="In-memory entity")],
            relations=[],
        )

        async with self._client(evidence_env) as client:
            named = await client.call_tool(
                "agrag_preview_schema_source",
                {"source_type": "canonical", "schema_source": "default"},
            )
            inline = await client.call_tool(
                "agrag_preview_schema_source",
                {
                    "source_type": "canonical",
                    "schema_source": json.dumps(dump_schema(schema)),
                },
            )

            assert named.is_error is False
            assert named.structured_content["schema"]["name"] == "default"
            assert inline.is_error is False
            assert label in str(inline.structured_content["schema"])
