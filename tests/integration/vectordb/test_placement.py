"""Graph.open keeps its vector placement fixed for each graph database."""

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

import pytest
from fastembed import TextEmbedding

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.vector_record import Distance, VectorKind
from agrag.cypher.vector_placement import VECTOR_PLACEMENT_ID, read_placement_query
from agrag.embedding.base import Embedder
from agrag.embedding.fastembed_dense import FastEmbedEmbedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.vectordb.errors import VectorPlacementError
from agrag.vectordb.placement import PROBE_TEXT, validate_placement
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store
from tests.integration._fake_vector_store import FakeVectorStore


pytestmark = pytest.mark.xdist_group(name="vector_placement")


class _FixedEmbedder(Embedder):
    """Provide a small stable embedding shape without external model calls."""

    model = "placement-test"

    def __init__(self, dimensions: int = FAKE_EMBEDDING_DIMENSIONS) -> None:
        self._dimensions = dimensions

    async def dimensions(self) -> int:
        """Return the configured vector dimension."""
        return self._dimensions

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return deterministic vectors for all requested texts."""
        return [[1.0] + [0.0] * (self._dimensions - 1) for _ in texts]


class _DifferentModelEmbedder(_FixedEmbedder):
    """Report another model name with the same vector shape as the fixed one."""

    model = "another-placement-test"


class _DifferentProbeEmbedder(_FixedEmbedder):
    """Produce a stable probe that points away from the fixed embedder's."""

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return vectors on the second axis instead of the first."""
        return [[0.0, 1.0] + [0.0] * (self._dimensions - 2) for _ in texts]


class _NoopExtractor(Extractor):
    """Avoid external extraction dependencies when opening the graph."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return no extracted graph data."""
        return ExtractionResult(entities=[], relations=[], extractor_name="noop")


async def _clear_placement(graph_store: GraphStore) -> None:
    """Clear the singleton placement between isolated integration cases."""
    await graph_store.connect()
    await graph_store.execute_write("MATCH (node:VectorPlacement) DETACH DELETE node")
    await graph_store.close()


async def _open_graph(
    graph_store: GraphStore,
    embedder: Embedder,
    vector_store: FakeVectorStore | None,
) -> Graph:
    """Open a graph using deterministic dependencies and the selected store."""
    return await Graph.open(
        schema=DEFAULT_SCHEMA,
        graph_store=graph_store,
        embedder=embedder,
        vector_store=vector_store,
        extractor=_NoopExtractor(),
        extraction_settings=ExtractionSettings(mode="gliner"),
    )


class TestVectorPlacement:
    """Placement is created on first open and mismatches are rejected."""

    async def test_fp16_embedder_opens_fp32_placement(self) -> None:
        """A graph recorded with fp32 accepts the default fp16 embedder."""
        graph_store = build_test_store()
        await _clear_placement(graph_store)
        model_name = "ibm-granite/granite-embedding-small-english-r2"
        fp32 = await asyncio.to_thread(TextEmbedding, model_name=model_name)
        probe = list(fp32.embed([PROBE_TEXT]))[0].tolist()
        embedder = FastEmbedEmbedder()
        try:
            await graph_store.connect()
            await validate_placement(
                graph_store,
                vector_store=None,
                dimensions=384,
                distance=Distance.COSINE,
                embedding_model=model_name,
                probe_vector=probe,
                record_placement_if_missing=True,
            )
            await validate_placement(
                graph_store,
                vector_store=None,
                dimensions=await embedder.dimensions(),
                distance=embedder.distance,
                embedding_model=embedder.model,
                probe_vector=await embedder.embed_one(PROBE_TEXT),
                record_placement_if_missing=False,
            )
        finally:
            await graph_store.close()
            await _clear_placement(graph_store)

    async def test_external_open_creates_collections_and_records_placement(
        self,
    ) -> None:
        """External open provisions every kind and persists its exact placement."""
        graph_store = build_test_store()
        await _clear_placement(graph_store)
        vector_store = FakeVectorStore(collection_prefix="placement")
        try:
            await _open_graph(graph_store, _FixedEmbedder(), vector_store)
            rows = await graph_store.execute_read(
                "MATCH (node:VectorPlacement) RETURN node.store AS store, "
                "node.collection_prefix AS collection_prefix, "
                "node.dimensions AS dimensions, node.distance AS distance"
            )
            assert rows == [
                {
                    "store": "fake",
                    "collection_prefix": "placement",
                    "dimensions": FAKE_EMBEDDING_DIMENSIONS,
                    "distance": Distance.COSINE.value,
                }
            ]
            for kind in VectorKind:
                collection_details = await vector_store.collection_info(kind)
                assert collection_details is not None
                assert collection_details.dimensions == FAKE_EMBEDDING_DIMENSIONS
                assert collection_details.distance == Distance.COSINE
        finally:
            await vector_store.close()
            await graph_store.close()
            await _clear_placement(graph_store)

    @pytest.mark.parametrize(
        ("new_store", "new_embedder"),
        [
            (FakeVectorStore(collection_prefix="other"), _FixedEmbedder()),
            (FakeVectorStore(collection_prefix="placement"), _FixedEmbedder(5)),
            (None, _FixedEmbedder()),
        ],
    )
    async def test_reopen_rejects_a_different_vector_placement(
        self, new_store: FakeVectorStore | None, new_embedder: Embedder
    ) -> None:
        """A different prefix, dimension, or graph-native mode cannot reopen it."""
        graph_store = build_test_store()
        await _clear_placement(graph_store)
        original_store = FakeVectorStore(collection_prefix="placement")
        try:
            await _open_graph(graph_store, _FixedEmbedder(), original_store)
            with pytest.raises(VectorPlacementError):
                await _open_graph(graph_store, new_embedder, new_store)
        finally:
            await original_store.close()
            if new_store is not None:
                await new_store.close()
            await graph_store.close()
            await _clear_placement(graph_store)

    async def test_graph_native_placement_rejects_later_external_store(self) -> None:
        """A graph first opened without a vector store rejects a later one."""
        graph_store = build_test_store()
        await _clear_placement(graph_store)
        vector_store = FakeVectorStore(collection_prefix="later")
        try:
            await _open_graph(graph_store, _FixedEmbedder(), None)
            with pytest.raises(VectorPlacementError):
                await _open_graph(graph_store, _FixedEmbedder(), vector_store)
        finally:
            await vector_store.close()
            await graph_store.close()
            await _clear_placement(graph_store)

    async def test_reopen_rejects_a_different_embedding_model(self) -> None:
        """The stored model name prevents a reopen with another embedder."""
        graph_store = build_test_store()
        await _clear_placement(graph_store)
        try:
            await _open_graph(graph_store, _FixedEmbedder(), None)
            with pytest.raises(VectorPlacementError, match="embedding_model"):
                await _open_graph(graph_store, _DifferentModelEmbedder(), None)
        finally:
            await graph_store.close()
            await _clear_placement(graph_store)

    async def test_reopen_rejects_a_probe_from_different_weights(self) -> None:
        """The stored probe prevents a reopen with another embedder's weights."""
        graph_store = build_test_store()
        await _clear_placement(graph_store)
        try:
            await _open_graph(graph_store, _FixedEmbedder(), None)
            with pytest.raises(VectorPlacementError, match="probe"):
                await _open_graph(graph_store, _DifferentProbeEmbedder(), None)
        finally:
            await graph_store.close()
            await _clear_placement(graph_store)

    async def test_open_claims_identity_for_a_graph_with_nodes_but_no_vectors(
        self,
    ) -> None:
        """A graph that holds only vector-free nodes claims an identity on open."""
        graph_store = build_test_store()
        await _clear_placement(graph_store)
        await graph_store.connect()
        node_id = str(uuid4())
        await graph_store.execute_write(
            "CREATE (node:_Node {id: $id})", {"id": node_id}
        )
        await graph_store.close()
        try:
            await _open_graph(graph_store, _FixedEmbedder(), None)
            with pytest.raises(VectorPlacementError, match="embedding_model"):
                await _open_graph(graph_store, _DifferentModelEmbedder(), None)
        finally:
            await graph_store.connect()
            await graph_store.execute_write(
                "MATCH (node:_Node {id: $id}) DETACH DELETE node", {"id": node_id}
            )
            await graph_store.close()
            await _clear_placement(graph_store)

    async def test_open_claims_identity_on_a_legacy_empty_placement(
        self, tmp_path: Path
    ) -> None:
        """An older empty graph's placement can claim its embedding identity."""
        graph_store = build_test_store()
        await _clear_placement(graph_store)
        await graph_store.connect()
        await graph_store.execute_write(
            "MERGE (node:VectorPlacement {id: $id}) "
            "SET node.store = 'graph', node.collection_prefix = '', "
            "node.dimensions = $dimensions, node.distance = $distance",
            {
                "id": str(VECTOR_PLACEMENT_ID),
                "dimensions": FAKE_EMBEDDING_DIMENSIONS,
                "distance": Distance.COSINE.value,
            },
        )
        await graph_store.close()
        try:
            await _open_graph(graph_store, _FixedEmbedder(), None)
            with pytest.raises(VectorPlacementError, match="embedding_model"):
                await _open_graph(graph_store, _DifferentModelEmbedder(), None)
            await graph_store.connect()
            rows = await graph_store.execute_read(
                "MATCH (node:VectorPlacement) "
                "RETURN node.embedding_model AS embedding_model"
            )
            assert rows == [{"embedding_model": "placement-test"}]
            (tmp_path / "legacy-placement.json").write_text(
                json.dumps({"embedding_model": rows[0]["embedding_model"]})
            )
        finally:
            await _clear_placement(graph_store)

    async def test_concurrent_claims_cannot_adopt_two_models(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A claim that loses to another model rechecks the winner's identity."""
        losing_store = build_test_store()
        winning_store = build_test_store()
        await _clear_placement(losing_store)
        await losing_store.connect()
        await losing_store.execute_write(
            "MERGE (node:VectorPlacement {id: $id}) "
            "SET node.store = 'graph', node.collection_prefix = '', "
            "node.dimensions = $dimensions, node.distance = $distance",
            {
                "id": str(VECTOR_PLACEMENT_ID),
                "dimensions": FAKE_EMBEDDING_DIMENSIONS,
                "distance": Distance.COSINE.value,
            },
        )
        await winning_store.connect()
        placement_query = read_placement_query()
        read_done = asyncio.Event()
        release = asyncio.Event()
        original_read = losing_store.execute_read

        async def paused_read(query, parameters=None, **kwargs):
            rows = await original_read(query, parameters, **kwargs)
            if query == placement_query:
                read_done.set()
                await release.wait()
            return rows

        monkeypatch.setattr(losing_store, "execute_read", paused_read)

        async def claim_placement(embedder: Embedder, store: GraphStore) -> None:
            await validate_placement(
                store,
                vector_store=None,
                dimensions=await embedder.dimensions(),
                distance=embedder.distance,
                embedding_model=embedder.model,
                probe_vector=await embedder.embed_one(PROBE_TEXT),
                record_placement_if_missing=True,
            )

        loser = None
        try:
            loser = asyncio.create_task(
                claim_placement(_DifferentModelEmbedder(), losing_store)
            )
            await asyncio.wait_for(read_done.wait(), timeout=30)
            await asyncio.wait_for(
                claim_placement(_FixedEmbedder(), winning_store), timeout=30
            )
            release.set()
            outcome = await asyncio.wait_for(
                asyncio.gather(loser, return_exceptions=True), timeout=30
            )
            assert isinstance(outcome[0], VectorPlacementError)
            monkeypatch.undo()
            rows = await winning_store.execute_read(
                placement_query, {"id": str(VECTOR_PLACEMENT_ID)}
            )
            assert rows[0]["embedding_model"] == "placement-test"
            (tmp_path / "concurrent-claim.json").write_text(
                json.dumps({"embedding_model": rows[0]["embedding_model"]})
            )
        finally:
            release.set()
            if loser is not None and not loser.done():
                loser.cancel()
            await losing_store.close()
            await winning_store.close()
            await _clear_placement(losing_store)

    async def test_open_refuses_a_graph_with_vectors_and_no_placement(self) -> None:
        """A graph that already holds a vector cannot claim an identity on open."""
        graph_store = build_test_store()
        await _clear_placement(graph_store)
        await graph_store.connect()
        node_id = str(uuid4())
        await graph_store.execute_write(
            "CREATE (node:_Node {id: $id, embedding: $embedding})",
            {"id": node_id, "embedding": [0.5] * FAKE_EMBEDDING_DIMENSIONS},
        )
        await graph_store.close()
        try:
            with pytest.raises(VectorPlacementError, match="no vector placement"):
                await _open_graph(graph_store, _FixedEmbedder(), None)
        finally:
            await graph_store.connect()
            await graph_store.execute_write(
                "MATCH (node:_Node {id: $id}) DETACH DELETE node", {"id": node_id}
            )
            await graph_store.close()
            await _clear_placement(graph_store)
