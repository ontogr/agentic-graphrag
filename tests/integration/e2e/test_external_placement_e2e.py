"""Exercise external placement through ingestion, retrieval, evidence, and repair.

Runs only when a real vector backend is explicitly selected. The serial CI
suite owns its graph database; collections use a unique prefix per test.
"""

import hashlib
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

import anyio
import pytest
from mcp import Client, StdioServerParameters
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.evidence import (
    EvidenceSearchMode,
    EvidenceSearchStatus,
)
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.common.data_models.vector_record import Distance, VectorKind, VectorRecord
from agrag.embedding import FastEmbedEmbedder
from agrag.embedding.base import Embedder
from agrag.evidence import search_evidence
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.loaders.common import text_sections
from agrag.vectordb.qdrant import QdrantSettings, QdrantVectorStore
from tests.integration._backend import build_test_store
from tests.integration._vector_backend import build_vector_store, selected_vector_stores
from tests.integration.agents.mcp_server._graph_client import text_of
from tests.integration.e2e._artifact import write_artifact


_BACKENDS = [name for name in selected_vector_stores() if name != "fake"]
_MODEL_PREPARATION_TIMEOUT_SECONDS = 120.0
_MODEL_PREPARATION_POLL_SECONDS = 0.25
_PREPARING_MESSAGE = "still preparing"


def _owner_logs(runtime: Path) -> str:
    """Return the path and text of every owner log under a runtime folder."""
    return "\n".join(
        f"{path}:\n{path.read_text(encoding='utf-8')}"
        for path in sorted(runtime.rglob("owner.log"))
    )


class _TopicEmbedder(Embedder):
    """Keep semantic ranking deterministic without model downloads."""

    model = "external-placement-topics"

    async def dimensions(self) -> int:
        """Use the same four dimensions as graph integration fixtures."""
        return 4

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Assign separate directions to three known fixture topics."""
        if any("rollbackmarker" in text for text in texts):
            raise RuntimeError("requested embedding failure")
        return [
            [
                float("orbit" in text.lower()),
                float("forest" in text.lower()),
                float("ocean" in text.lower()),
                0.01,
            ]
            for text in texts
        ]


class _Extractor(Extractor):
    """Keep the lifecycle corpus independent of extraction models."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return no entities for the passage-only corpus."""
        return ExtractionResult(
            entities=[], relations=[], extractor_name="external-e2e"
        )


def _document(key: str, text: str) -> Document:
    """Build a prose document with an explicit stable source key."""
    return Document(
        text=text,
        title=key,
        uri=key,
        document_key=key,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        loader_name="inline",
        encoding="utf-8",
        char_count=len(text),
        line_count=1,
        sections=text_sections(text),
    )


@pytest.mark.neo4j_only
class TestExternalPlacementE2E:
    """A real external index tracks committed graph data without graph embeddings."""

    @pytest.mark.skipif("qdrant" not in _BACKENDS, reason="Qdrant is not selected")
    async def test_qdrant_trace_describes_storage_without_source_text(self) -> None:
        """A supplied tracer records each network operation with safe DB metadata."""
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        settings = QdrantSettings(collection_prefix=f"trace_{uuid4().hex[:12]}")
        vectors = QdrantVectorStore(
            settings=settings, tracer=provider.get_tracer("external-placement-test")
        )
        record = VectorRecord(
            id=uuid4(),
            vector=[1.0, 0.0],
            labels=["Trace"],
            text="private trace sentinel",
        )
        other = record.model_copy(update={"id": uuid4(), "vector": [0.0, 1.0]})
        third = other.model_copy(update={"id": uuid4()})
        try:
            await vectors.initialize()
            await vectors.ensure_collection(
                VectorKind.CHUNK, dimensions=2, distance=Distance.COSINE
            )
            await vectors.upsert(VectorKind.CHUNK, [record, other, third], batch_size=2)
            hits = await vectors.search(VectorKind.CHUNK, [1.0, 0.0], limit=1)
            assert [hit.id for hit in hits] == [record.id]
            await vectors.hybrid_search(
                VectorKind.CHUNK, [1.0, 0.0], "trace", limit=1, alpha=0.5
            )
            assert set(await vectors.list_ids(VectorKind.CHUNK)) == {
                record.id,
                other.id,
                third.id,
            }
            await vectors.delete(VectorKind.CHUNK, [record.id, other.id, third.id])
            assert await vectors.list_ids(VectorKind.CHUNK) == []
        finally:
            await vectors.delete_collection(VectorKind.CHUNK)
            await vectors.close()
        spans = exporter.get_finished_spans()
        try:
            names = {span.name for span in spans}
            assert names == {
                "qdrant.initialize",
                "qdrant.close",
                "qdrant.ensure_collection",
                "qdrant.collection_info",
                "qdrant.delete_collection",
                "qdrant.upsert",
                "qdrant.upsert_batch",
                "qdrant.search",
                "qdrant.hybrid_search",
                "qdrant.delete",
                "qdrant.delete_batch",
                "qdrant.list_ids",
            }
            for span in spans:
                assert span.kind == (
                    SpanKind.INTERNAL
                    if span.name in {"qdrant.upsert", "qdrant.delete"}
                    else SpanKind.CLIENT
                )
                attributes = span.attributes or {}
                assert attributes["db.system.name"] == "qdrant"
                assert attributes["server.address"]
                assert "://" not in str(attributes["server.address"])
                if span.name not in {"qdrant.initialize", "qdrant.close"}:
                    assert (
                        attributes["db.collection.name"]
                        == f"{settings.collection_prefix}_chunks"
                    )
                assert "private trace sentinel" not in str(attributes)
            counts = {
                span.name: (span.attributes or {}).get("agrag.record_count")
                for span in spans
                if span.name in {"qdrant.upsert", "qdrant.delete"}
            }
            assert counts == {"qdrant.upsert": 3, "qdrant.delete": 3}
            limits = {
                span.name: (span.attributes or {}).get("agrag.limit")
                for span in spans
                if span.name in {"qdrant.search", "qdrant.hybrid_search"}
            }
            assert limits == {"qdrant.search": 1, "qdrant.hybrid_search": 1}
            group = next(span for span in spans if span.name == "qdrant.upsert")
            batches = [span for span in spans if span.name == "qdrant.upsert_batch"]
            assert [
                (
                    (batch.attributes or {}).get("db.operation.batch.size"),
                    batch.parent.span_id if batch.parent else None,
                )
                for batch in batches
            ] == [(2, group.context.span_id), (None, group.context.span_id)]
            artifact = write_artifact(
                "external_placement_qdrant_tracing", {"spans": sorted(names)}
            )
            assert artifact["spans"] == sorted(names)
        finally:
            provider.shutdown()

    @pytest.mark.parametrize("backend", _BACKENDS)
    async def test_mcp_subprocess_searches_external_placement(
        self, backend: str, tmp_path: Path
    ) -> None:
        """The configured CLI opens, searches and closes a real external index."""
        store = build_test_store()
        vectors = build_vector_store(backend)
        key = "external://mcp"
        schema = GraphSchema(
            name="external_mcp",
            version="1",
            entities=[EntityType(label="ExternalTopic", description="A topic.")],
            relations=[],
        )
        await store.connect()
        await store.execute_write("MATCH (node) DETACH DELETE node")
        try:
            graph = await Graph.open(
                schema=schema,
                graph_store=store,
                embedder=FastEmbedEmbedder(),
                extractor=_Extractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
                vector_store=vectors,
            )
            await graph.add(
                documents=[_document(key, "Orbit mechanics describe satellite motion.")]
            )
            args = ["-m", "agrag.mcp_server"]
            repo_root = Path(__file__).resolve().parents[3]
            runtime = tmp_path / "runtime"
            runtime.mkdir()
            runtime.chmod(0o700)
            if os.environ.get("COVERAGE_FILE"):
                args = [
                    "-m",
                    "coverage",
                    "run",
                    f"--rcfile={repo_root / 'pyproject.toml'}",
                    "--parallel-mode",
                    *args,
                ]
            parameters = StdioServerParameters(
                command=sys.executable,
                args=args,
                env={
                    **os.environ,
                    "PYTHONPATH": str(repo_root),
                    "XDG_RUNTIME_DIR": str(runtime),
                    "MCP_GRAPH_STORE": "neo4j",
                    "MCP_VECTOR_STORE": backend,
                    "MCP_SCOPE_DOCUMENT_KEYS": key,
                    f"{backend.upper()}_COLLECTION_PREFIX": vectors.collection_prefix,
                },
                cwd=os.getcwd(),
            )
            async with Client(parameters, raise_exceptions=True) as client:
                listing = await client.list_tools()
                # The owner answers tool listings before its model is ready, so
                # poll a semantic call until preparation finishes.
                deadline = time.monotonic() + _MODEL_PREPARATION_TIMEOUT_SECONDS
                while True:
                    result = await client.call_tool(
                        "agrag_search",
                        {"query": "spacecraft trajectories", "target": "passages"},
                    )
                    reply = text_of(result)
                    if _PREPARING_MESSAGE not in reply:
                        assert result.is_error is False, (
                            f"{reply}\n{_owner_logs(runtime)}"
                        )
                        break
                    if time.monotonic() >= deadline:
                        raise AssertionError(f"{reply}\n{_owner_logs(runtime)}")
                    await anyio.sleep(_MODEL_PREPARATION_POLL_SECONDS)
                assert "agrag_search" in [tool.name for tool in listing.tools]
                assert "Orbit mechanics" in reply
            evidence = await search_evidence(
                store,
                FastEmbedEmbedder(),
                "spacecraft trajectories",
                mode=EvidenceSearchMode.HYBRID,
                scope=frozenset({key}),
                vector_store=vectors,
            )
            lexical_evidence = await search_evidence(
                store,
                FastEmbedEmbedder(),
                "spacecraft trajectories",
                mode=EvidenceSearchMode.LEXICAL,
                scope=frozenset({key}),
            )
            assert lexical_evidence.hits == []
            assert evidence.status == EvidenceSearchStatus.OK
            assert [hit.document_key for hit in evidence.hits] == [key]
            assert "Orbit mechanics" in evidence.hits[0].text
            artifact = write_artifact(
                f"external_placement_mcp_{backend}",
                {"backend": backend, "hit": evidence.hits[0].text},
            )
            assert artifact["hit"] == "Orbit mechanics describe satellite motion."
        finally:
            for kind in VectorKind:
                await vectors.delete_collection(kind)
            await vectors.close()
            await store.execute_write("MATCH (node) DETACH DELETE node")
            await store.close()

    @pytest.mark.parametrize("backend", _BACKENDS)
    async def test_document_lifecycle_and_repair(self, backend: str) -> None:  # noqa: PLR0915
        """Search stays current across updates, retirement, rollback, and repair."""
        store = build_test_store()
        vectors = build_vector_store(
            backend, collection_prefix=f"e2e_{uuid4().hex[:12]}"
        )
        embedder = _TopicEmbedder()
        schema = GraphSchema(
            name="external",
            version="1",
            entities=[EntityType(label="ExternalTopic", description="A topic.")],
            relations=[],
        )
        keys = ("external://orbit", "external://forest")
        scope = frozenset(keys)
        await store.connect()
        await store.execute_write("MATCH (node) DETACH DELETE node")
        try:
            graph = await Graph.open(
                schema=schema,
                graph_store=store,
                embedder=embedder,
                extractor=_Extractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
                vector_store=vectors,
            )
            await graph.add(
                documents=[
                    _document(keys[0], "Orbit mechanics describe satellite motion."),
                    _document(keys[1], "Forest ecology describes trees and wildlife."),
                ]
            )
            rows = await store.execute_read(
                "MATCH (node) WHERE node.embedding IS NOT NULL "
                "RETURN count(node) AS count"
            )
            assert rows == [{"count": 0}]
            evidence = await search_evidence(
                store,
                embedder,
                "orbit",
                scope=scope,
                vector_store=vectors,
            )
            assert evidence.hits
            assert evidence.hits[0].document_key == keys[0]
            assert "Orbit mechanics" in evidence.hits[0].text
            modes = (EvidenceSearchMode.SEMANTIC, EvidenceSearchMode.HYBRID)
            for mode in modes:
                evidence = await search_evidence(
                    store,
                    embedder,
                    "orbit",
                    mode=mode,
                    limit=5,
                    scope=scope,
                    vector_store=vectors,
                )
                assert evidence.status == EvidenceSearchStatus.OK
                assert evidence.hits[0].document_key == keys[0]

            await graph.update(
                keys[0], text="Ocean currents carry heat around the planet."
            )
            await graph.delete_document(keys[1])
            for mode in modes:
                evidence = await search_evidence(
                    store,
                    embedder,
                    "ocean",
                    mode=mode,
                    limit=5,
                    scope=scope,
                    vector_store=vectors,
                )
                assert evidence.status == EvidenceSearchStatus.OK
                assert [hit.document_key for hit in evidence.hits] == [keys[0]]
                assert "Ocean currents" in evidence.hits[0].text

            before_rollback = await vectors.list_ids(VectorKind.CHUNK)
            with pytest.raises(RuntimeError, match="requested embedding failure"):
                await graph.add(
                    documents=[_document("external://failed", "orbit rollbackmarker")]
                )
            assert await vectors.list_ids(VectorKind.CHUNK) == before_rollback
            failed_nodes = await store.execute_read(
                "MATCH (node:Chunk) WHERE node.text CONTAINS $marker "
                "RETURN count(node) AS count",
                {"marker": "rollbackmarker"},
            )
            assert failed_nodes == [{"count": 0}]

            await vectors.delete(VectorKind.CHUNK, before_rollback)
            empty = await search_evidence(
                store,
                embedder,
                "ocean",
                mode=EvidenceSearchMode.SEMANTIC,
                limit=5,
                scope=scope,
                vector_store=vectors,
            )
            assert empty.status == EvidenceSearchStatus.NO_MATCH
            repaired = await graph.repair_vectors()
            assert repaired.kinds[VectorKind.CHUNK].upserted > 0
            assert repaired.kinds[VectorKind.CHUNK].failures == []
            assert set(repaired.kinds) == set(VectorKind)
            assert repaired.kinds[VectorKind.RELATION].failures == []
            restored = await search_evidence(
                store,
                embedder,
                "ocean",
                mode=EvidenceSearchMode.HYBRID,
                limit=5,
                scope=scope,
                vector_store=vectors,
            )
            assert [hit.document_key for hit in restored.hits] == [keys[0]]
            artifact = write_artifact(
                f"external_placement_{backend}",
                {
                    "backend": backend,
                    "graph_embedding_count": 0,
                    "updated_hit": restored.hits[0].text,
                    "rollback_vectors_unchanged": True,
                    "repair_upserted": repaired.kinds[VectorKind.CHUNK].upserted,
                },
            )
            assert (
                artifact["updated_hit"]
                == "Ocean currents carry heat around the planet."
            )
        finally:
            for kind in VectorKind:
                await vectors.delete_collection(kind)
            await vectors.close()
            await store.execute_write("MATCH (node) DETACH DELETE node")
            await store.close()
