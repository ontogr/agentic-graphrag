"""Exercise Graph ingestion helpers and pipeline wiring through the public Graph API."""

import hashlib
from collections.abc import Mapping, Sequence
from contextlib import (
    AbstractAsyncContextManager,
    AbstractContextManager,
    nullcontext,
)
from pathlib import Path
from typing import Any
from unittest import mock
from uuid import UUID, uuid4

import pytest

import agrag.ingestion._resolution_maintenance as maintenance_module
from agrag.chunking.chunker import ChunkedDocument, Chunker
from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.chunk import Chunk as ChunkModel
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.dropped import DroppedCount
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import (
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_record import (
    DeferredWrites,
    NodeRecord,
    RelationRecord,
    UpsertFailure,
    UpsertResult,
)
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    RelationType,
)
from agrag.common.data_models.provenance import TextProvenance
from agrag.common.data_models.vector_record import VectorHit
from agrag.cypher.cutover_job_read import find_incomplete_jobs_query
from agrag.cypher.document_runs import (
    committed_chunk_exists_query,
    committed_chunk_ids_query,
)
from agrag.cypher.stored_schema import (
    read_stored_fingerprint_query,
    read_stored_schema_query,
    write_stored_schema_query,
)
from agrag.cypher.vector_placement import (
    graph_vectors_exist_query,
    read_placement_query,
)
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.serialize import parse_entity_node
from agrag.ingestion._ingest_pipeline import (
    _embed_and_upsert_chunks,
    _embed_and_upsert_survivors,
)
from agrag.ingestion._merge_stage import _global_relation_lookup
from agrag.ingestion._walk import resolve_paths
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.reports import AddResult
from agrag.ingestion.settings import ExtractionSettings
from agrag.loaders.types import ErrorPolicy
from tests.unit.ingestion._index_fake import NoIndexesMixin
from tests.unit.ingestion._lease_fake import CutoverJobLeaseFake


class RecordingGraphStore(NoIndexesMixin, CutoverJobLeaseFake, GraphStore):
    """In-memory graph store that records calls for assertions."""

    def __init__(self) -> None:
        """Create a fresh fake store."""
        self.connect_calls = 0
        self.register_labels_calls: list[list[str]] = []
        self.register_types_calls: list[list[str]] = []
        self.setup_constraints_calls = 0
        self.setup_indexes_calls = 0
        self.upsert_nodes_calls: list[tuple[str, list[NodeRecord]]] = []
        self.upsert_relations_calls: list[list[RelationRecord]] = []
        self.execute_read_responses: list[list[dict[str, Any]]] = []
        self.execute_write_calls: list[tuple[str, Any]] = []
        self._read_index = 0

    async def connect(self) -> None:
        """Record a connect call."""
        self.connect_calls += 1

    async def close(self) -> None:
        """No-op close."""
        pass

    def session(self) -> AbstractAsyncContextManager[Any]:
        """Return a no-op async session."""

        class S:
            async def __aenter__(self) -> Any:
                return self

            async def __aexit__(self, *a: object) -> None:
                return None

        return S()  # type: ignore[return-value]

    async def execute_read(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        """Record the read and return the next canned response.

        Index-readiness and crash-recovery reads from ``Graph.open()`` do not
        consume responses intended for the test.
        """
        del timeout
        handled = self.handle_cutover_query(query, parameters)
        if handled is not None:
            return handled
        if query == committed_chunk_ids_query():
            return [
                {"chunk_id": str(node.id)}
                for label, nodes in self.upsert_nodes_calls
                if label == CHUNK_LABEL
                for node in nodes
            ]
        if query == committed_chunk_exists_query():
            chunk_id = "" if parameters is None else parameters.get("chunk_id", "")
            return [
                {"chunk_id": chunk_id}
                for label, nodes in self.upsert_nodes_calls
                if label == CHUNK_LABEL
                for node in nodes
                if str(node.id) == chunk_id
            ]
        if query in {
            find_incomplete_jobs_query(),
            graph_vectors_exist_query(),
            read_placement_query(),
            read_stored_schema_query(),
            read_stored_fingerprint_query(),
        }:
            return []
        if self._read_index < len(self.execute_read_responses):
            response = self.execute_read_responses[self._read_index]
            self._read_index += 1
            return response
        return []

    async def execute_write(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Record the write, answering Cutover Job queries in-memory."""
        self.execute_write_calls.append((query, parameters))
        handled = self.handle_cutover_query(query, parameters)
        if handled is not None:
            return handled
        if query == write_stored_schema_query() and parameters is not None:
            return [{"fingerprint": parameters["fingerprint"]}]
        return []

    async def setup_constraints(self) -> None:
        """Record a setup_constraints call."""
        self.setup_constraints_calls += 1

    async def setup_indexes(self) -> None:
        """Record a setup_indexes call."""
        self.setup_indexes_calls += 1

    async def upsert_nodes(
        self,
        label: str,
        nodes: Sequence[NodeRecord],
        *,
        batch_size: int = 256,
        pending_job_id: UUID | None = None,
        deferred: DeferredWrites | None = None,
    ) -> UpsertResult:
        """Record a node upsert."""
        self.upsert_nodes_calls.append((label, list(nodes)))
        return UpsertResult(written=len(nodes))

    async def upsert_relations(
        self,
        relations: Sequence[RelationRecord],
        *,
        batch_size: int = 256,
        pending_job_id: UUID | None = None,
        deferred: DeferredWrites | None = None,
    ) -> UpsertResult:
        """Record a relation upsert."""
        self.upsert_relations_calls.append(list(relations))
        return UpsertResult(written=len(relations))

    async def ensure_vector_index(self, **kw: Any) -> None:
        """No-op vector index creation."""
        pass

    async def ensure_fulltext_index(self, **kw: Any) -> None:
        """No-op full-text index creation."""
        pass

    async def vector_search(self, **kw: Any) -> list[VectorHit]:
        """Return no hits."""
        return []

    async def register_labels(self, labels: Sequence[str]) -> None:
        """Record registered labels."""
        self.register_labels_calls.append(list(labels))

    async def register_relation_types(self, types: Sequence[str]) -> None:
        """Record registered relation types."""
        self.register_types_calls.append(list(types))


class FixedVectorEmbedder(Embedder):
    """Embedder that returns a fixed vector."""

    model = "fake"

    async def dimensions(self) -> int:
        """Return fixed dimensions."""
        return 3

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return a constant vector for each input text."""
        return [[1.0, 2.0, 3.0] for _ in texts]


class RecordingExtractor(Extractor):
    """Extractor that returns a canned result and records calls."""

    def __init__(self, result: ExtractionResult | None = None) -> None:
        """Create the fake extractor."""
        self.result = result or ExtractionResult(
            entities=[], relations=[], extractor_name="fake"
        )
        self.calls: list[str] = []

    async def extract(self, chunk: ChunkModel, schema: GraphSchema) -> ExtractionResult:
        """Record the chunk text and return the canned result."""
        self.calls.append(chunk.text)
        return self.result


def _document(key: str, *, text: str) -> Document:
    """Build a plain-text document with its own key."""
    return Document(
        text=text,
        title="t",
        uri=key,
        document_key=key,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        loader_name="text",
        char_count=len(text),
        line_count=1,
    )


class TestParseEntityNode:
    """Tests for parse_entity_node."""

    def test_parses_stored_node(self) -> None:
        """A stored node's properties become an Entity."""
        cid = uuid4()
        eid = uuid4()
        node = {
            "id": str(eid),
            "name": "Alice",
            "merge_key": "Person:alice",
            "merge_count": 2,
            "source_chunk_ids": [str(cid)],
            "created_at": "2020-01-01T00:00:00+00:00",
            "_pending_job_id": str(uuid4()),
            "age": "30",
        }
        ent = parse_entity_node(node)
        assert ent is not None
        assert ent.id == eid
        assert ent.label == "Person"
        assert ent.name == "Alice"
        assert ent.merge_count == 2
        assert ent.properties == {"age": "30"}
        assert ent.source_chunk_ids == [cid]

    def test_label_is_the_merge_key_prefix(self) -> None:
        """The label comes from the merge key, and a name may hold a colon."""
        node = {
            "id": str(uuid4()),
            "name": "Star Trek: Voyager",
            "merge_key": "Show:star trek: voyager",
        }
        ent = parse_entity_node(node)
        assert ent is not None
        assert ent.label == "Show"
        assert ent.name == "Star Trek: Voyager"

    def test_filters_system_keys(self) -> None:
        """System keys are not kept in properties."""
        node = {
            "id": str(uuid4()),
            "name": "Frank",
            "merge_key": "Person:frank",
            "embedding": [1, 2, 3],
            "custom": "keep",
        }
        ent = parse_entity_node(node)
        assert ent is not None
        assert ent.properties == {"custom": "keep"}
        assert ent.embedding == [1, 2, 3]

    def test_ignores_malformed_created_at_and_merge_count(self) -> None:
        """A bad created_at or merge_count falls back to its default."""
        node = {
            "id": str(uuid4()),
            "name": "Grace",
            "merge_key": "Person:grace",
            "merge_count": "not_an_int",
            "created_at": "bad-date",
        }
        ent = parse_entity_node(node)
        assert ent is not None
        assert ent.name == "Grace"
        assert ent.merge_count == 1

    def test_name_falls_back_to_merge_key_suffix(self) -> None:
        """A missing name falls back to the merge key suffix."""
        ent = parse_entity_node({"id": str(uuid4()), "merge_key": "Person:heidi"})
        assert ent is not None
        assert ent.name == "heidi"

    @pytest.mark.parametrize(
        "node",
        [
            {"name": "x", "merge_key": "Person:x"},
            {"id": str(uuid4()), "name": "x"},
            {"id": str(uuid4()), "merge_key": "nocolon"},
            {"id": "not-a-uuid", "merge_key": "Person:x"},
            {"id": str(uuid4()), "merge_key": "Person:x", "source_chunk_ids": ["bad"]},
            None,
            object(),
        ],
    )
    def test_unusable_node_returns_none(self, node: object) -> None:
        """A node without a usable id or merge key yields None."""
        assert parse_entity_node(node) is None


class TestGlobalRelationLookup:
    """Tests for _global_relation_lookup."""

    async def test_groups_by_type_and_maps_rows(self) -> None:
        """Only the triples with a stored edge are returned, under their type."""
        store = RecordingGraphStore()
        s1, t1 = uuid4(), uuid4()
        s2, t2 = uuid4(), uuid4()
        triples = [(s1, t1, "WORKS_AT"), (s2, t2, "WORKS_AT"), (s1, t1, "LIVES_AT")]
        rel_id = uuid4()
        cid = uuid4()
        store.execute_read_responses = [
            [
                {
                    "source_id": str(s1),
                    "target_id": str(t1),
                    "id": str(rel_id),
                    "source_chunk_ids": [str(cid)],
                }
            ],
            [],
        ]
        result = await _global_relation_lookup(
            triples,
            graph_store=store,
            error_policy=ErrorPolicy.RAISE,
            failures=[],
        )
        assert result == {(s1, t1, "WORKS_AT"): (rel_id, [cid])}

    async def test_raises_on_malformed_row_instead_of_hiding_its_edge(self) -> None:
        """A malformed row fails the lookup, so no duplicate edge is written."""
        store = RecordingGraphStore()
        s, t = uuid4(), uuid4()
        store.execute_read_responses = [
            [{"source_id": "bad-uuid", "target_id": str(t), "id": str(uuid4())}]
        ]
        with pytest.raises(ValueError):
            await _global_relation_lookup(
                [(s, t, "WORKS_AT")],
                graph_store=store,
                error_policy=ErrorPolicy.RAISE,
                failures=[],
            )


class _GuardedNodeStore(RecordingGraphStore):
    """Graph store whose execute_write honors the embedding write/clear guard.

    ``set_embedding_query`` / ``clear_property_query`` apply a record
    only when the target node's current name/description match the
    record's ``expected_name`` / ``expected_description``. The chunk
    variants (``set_chunk_embedding_query`` /
    ``clear_chunk_embedding_query``) guard on ``text`` instead. Real
    Neo4j enforces those WHERE clauses; this fake reproduces them in
    memory so a concurrent-write test can prove a stale record is
    rejected without a live database. ``execute_read`` answers the by-id
    loading queries from the same ``nodes`` mapping, so a test can also
    drive the chunk-write recovery from it.
    """

    def __init__(self, nodes: dict[str, dict[str, Any]]) -> None:
        super().__init__()
        self.nodes = nodes

    async def execute_read(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        """Answer the by-id loading reads from the in-memory nodes."""
        del timeout
        if "RETURN n" not in query:
            return await super().execute_read(query, parameters)
        rows: list[dict[str, Any]] = []
        for node_id in (parameters or {}).get("ids", []):
            node = self.nodes.get(str(node_id))
            if node is None:
                continue
            # The chunk variant matches the Chunk label instead.
            rows.append({"n": {"id": str(node_id), **node}})
        return rows

    async def execute_write(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        rows = await super().execute_write(query, parameters)
        # The Cutover Job machinery answers its own queries; only the
        # embedding writes reach the guard below.
        if rows:
            return rows
        records = (parameters or {}).get("records", [])
        matched_ids: list[str] = []
        for record in records:
            node = self.nodes.get(record["id"])
            if node is None:
                continue
            # Entity guard: name + description.
            if "expected_name" in record and node["name"] != record["expected_name"]:
                continue
            if (
                "expected_description" in record
                and (node.get("description") or "") != record["expected_description"]
            ):
                continue
            # Chunk guard: text.
            if (
                "expected_text" in record
                and node.get("text") != record["expected_text"]
            ):
                continue
            if "REMOVE n.embedding" in query:
                node["embedding"] = None
            elif "SET n.embedding" in query:
                node["embedding"] = record["vector"]
                matched_ids.append(record["id"])
        if "SET n.embedding" in query:
            return [{"id": record_id} for record_id in matched_ids]
        return []


class _FailingEmbedder(FixedVectorEmbedder):
    """Embedder whose backend is down."""

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Raise for every batch."""
        raise RuntimeError("embed backend down")


class TestEmbedAndUpsertSurvivors:
    """Regression tests for the name/description guard on embedding writes."""

    async def test_failure_clear_does_not_wipe_newer_vector(self) -> None:
        """A failing call's clear must not wipe a different, newer vector.

        Regression test: clear_property_query used to key only by id, so a
        call whose embed() failed for stale text could wipe a vector a
        different, newer call had already written for the node's current
        text.
        """
        entity_id = uuid4()
        store = _GuardedNodeStore(
            {
                str(entity_id): {
                    "name": "NewText",
                    "description": None,
                    "embedding": [0.9, 0.9],
                }
            }
        )
        stale_entity = Entity(id=entity_id, label="Person", name="OldText")

        await _embed_and_upsert_survivors(
            {entity_id: stale_entity},
            embedder=_FailingEmbedder(),
            graph_store=store,
            error_policy=ErrorPolicy.SKIP,
        )

        assert store.nodes[str(entity_id)]["embedding"] == [0.9, 0.9]

    @pytest.mark.parametrize(
        ("policy", "expectation", "expected_ids"),
        [
            pytest.param(ErrorPolicy.SKIP, nullcontext(), ["embeddings"], id="skip"),
            pytest.param(
                ErrorPolicy.RAISE,
                pytest.raises(RuntimeError, match="embed backend down"),
                [],
                id="raise",
            ),
        ],
    )
    async def test_embedding_failure_clears_stale_embedding(
        self,
        policy: ErrorPolicy,
        expectation: AbstractContextManager[Any],
        expected_ids: list[str],
    ) -> None:
        """A failed embed() removes the vector left over from the old text."""
        entity_id = uuid4()
        store = _GuardedNodeStore(
            {
                str(entity_id): {
                    "name": "Bob",
                    "description": None,
                    "embedding": [0.9, 0.9],
                }
            }
        )
        failures = []

        with expectation:
            failures = await _embed_and_upsert_survivors(
                {entity_id: Entity(id=entity_id, label="Person", name="Bob")},
                embedder=_FailingEmbedder(),
                graph_store=store,
                error_policy=policy,
            )

        assert store.nodes[str(entity_id)]["embedding"] is None
        assert [failure.item_id for failure in failures] == expected_ids


class TestEmbedAndUpsertChunks:
    """A failed chunk embed must not leave the previous text's vector behind."""

    @pytest.mark.parametrize(
        ("policy", "expectation"),
        [
            pytest.param(ErrorPolicy.SKIP, nullcontext(), id="skip"),
            pytest.param(
                ErrorPolicy.RAISE,
                pytest.raises(RuntimeError, match="embed backend down"),
                id="raise",
            ),
        ],
    )
    async def test_embedding_failure_clears_stale_embedding(
        self, policy: ErrorPolicy, expectation: AbstractContextManager[Any]
    ) -> None:
        """A failed embed() removes the chunk's vector under either policy."""
        chunk = ChunkModel(
            id=uuid4(),
            document_node_id=uuid4(),
            text="Bob",
            content_hash="a" * 64,
            provenance=TextProvenance(char_start=0, char_end=3),
        )
        store = _GuardedNodeStore(
            {str(chunk.id): {"text": "Bob", "embedding": [0.9, 0.9]}}
        )

        with expectation:
            await _embed_and_upsert_chunks(
                [chunk],
                embedder=_FailingEmbedder(),
                graph_store=store,
                error_policy=policy,
            )

        assert store.nodes[str(chunk.id)]["embedding"] is None


class TestGraphOpenHierarchyLabels:
    """Graph.open registers parent and child entity labels with the store."""

    async def test_registers_parent_and_child_labels(self) -> None:
        """A child type's own label and its parent's label both get registered."""
        indexed_labels: list[str] = []

        class IndexRecordingStore(RecordingGraphStore):
            async def ensure_vector_index(self, **kw: Any) -> None:
                indexed_labels.append(kw["label"])

        schema = GraphSchema(
            name="test",
            version="1",
            entities=[
                EntityType(label="Organization", description="test"),
                EntityType(
                    label="Vendor", description="test", parents=["Organization"]
                ),
            ],
            relations=[],
        )
        store = IndexRecordingStore()
        await Graph.open(
            schema=schema,
            graph_store=store,
            embedder=FixedVectorEmbedder(),
            extractor=RecordingExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        registered = store.register_labels_calls[0]
        assert "Organization" in registered
        assert "Vendor" in registered
        assert "Organization" in indexed_labels
        assert "Vendor" in indexed_labels


class TestResolvePaths:
    """Tests for resolve_paths."""

    def test_list_of_sources(self, tmp_path: Path) -> None:
        """List input is handled."""
        f1 = tmp_path / "a.txt"
        f2 = tmp_path / "b.txt"
        f1.write_text("a")
        f2.write_text("b")
        paths, single = resolve_paths([str(f1), str(f2)])
        assert len(paths) == 2
        assert single is False


class TestGraphAddPipeline:
    """Tests for the Graph.add pipeline."""

    async def test_loader_requires_single_file(self, tmp_path: Path) -> None:
        """Loader with directory/glob raises."""
        from agrag.loaders.prose import TextLoader  # noqa: PLC0415

        (tmp_path / "a.txt").write_text("a")
        store, embed, extractor = (
            RecordingGraphStore(),
            FixedVectorEmbedder(),
            RecordingExtractor(),
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=embed,
            extractor=extractor,
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        with pytest.raises(ValueError):
            await graph.add(str(tmp_path), loader=TextLoader())

    async def test_partial_chunk_write_still_embeds_written_chunks(self) -> None:
        """Chunks committed before a failed node write still get embeddings.

        Regression test: the embedding stage ran only when the whole chunk
        node write succeeded, so a failure in a later batch left the
        already-committed chunks without a vector, unsearchable by vector
        search until their source was ingested again.
        """

        class PartialChunkStore(_GuardedNodeStore):
            """Commits the chunk nodes it is given, then fails the write."""

            async def upsert_nodes(
                self,
                label: str,
                nodes: Sequence[NodeRecord],
                *,
                batch_size: int = 256,
                pending_job_id: UUID | None = None,
                deferred: DeferredWrites | None = None,
            ) -> UpsertResult:
                result = await super().upsert_nodes(
                    label, nodes, batch_size=batch_size, pending_job_id=pending_job_id
                )
                if label != CHUNK_LABEL:
                    return result
                for node in nodes:
                    self.nodes[str(node.id)] = {
                        "text": node.properties.get("text"),
                    }
                raise RuntimeError("chunk node write failed")

        store = PartialChunkStore({})
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=FixedVectorEmbedder(),
            extractor=RecordingExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )

        result = await graph.add(text="hello world", error_policy=ErrorPolicy.SKIP)

        assert any(f.item_id == "chunks" for f in result.storage.failures)
        embedded_ids = {
            record["id"]
            for query, parameters in store.execute_write_calls
            if "SET n.embedding" in query and "expected_text" in query
            for record in (parameters or {}).get("records", [])
        }
        assert embedded_ids == set(store.nodes)

    async def test_non_uuid_chunk_failure_id_does_not_abort_add(self) -> None:
        """Backend failure ids remain failures even when they are not UUIDs."""

        class NonUuidFailureStore(RecordingGraphStore):
            """Return a backend-specific chunk failure id."""

            async def upsert_nodes(
                self,
                label: str,
                nodes: Sequence[NodeRecord],
                *,
                batch_size: int = 256,
                pending_job_id: UUID | None = None,
                deferred: DeferredWrites | None = None,
            ) -> UpsertResult:
                result = await super().upsert_nodes(
                    label, nodes, batch_size=batch_size, pending_job_id=pending_job_id
                )
                if label == CHUNK_LABEL:
                    return UpsertResult(
                        failures=[
                            UpsertFailure(
                                id="backend-record-7",
                                error_type="BackendFailure",
                                error_message="record rejected",
                            )
                        ]
                    )
                return result

        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=NonUuidFailureStore(),
            embedder=FixedVectorEmbedder(),
            extractor=RecordingExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )

        result = await graph.add(text="hello world", error_policy=ErrorPolicy.RAISE)

        assert [failure.item_id for failure in result.storage.failures] == [
            "backend-record-7"
        ]
        assert all(failure.item_id != "chunks" for failure in result.storage.failures)

    async def test_single_chunk_add_has_no_next_chunk_edge(self) -> None:
        """A single-chunk add has no NEXT_CHUNK edge."""
        store, embed, extractor = (
            RecordingGraphStore(),
            FixedVectorEmbedder(),
            RecordingExtractor(),
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=embed,
            extractor=extractor,
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=3),
        )
        result = await graph.add(text="one two three four five six", return_chunks=True)
        next_records = [
            rec
            for batch in store.upsert_relations_calls
            for rec in batch
            if rec.type == "NEXT_CHUNK"
        ]
        chunks = sorted(result.chunks, key=lambda chunk: chunk.index)
        assert len(chunks) == 2
        assert len(next_records) == 1
        assert next_records[0].start_id == chunks[0].id
        assert next_records[0].end_id == chunks[1].id
        assert all(rec.properties == {} for rec in next_records)

    async def test_on_progress_fires_batches_plus_final(self) -> None:
        """on_progress fires per batch plus final."""
        store, embed, extractor = (
            RecordingGraphStore(),
            FixedVectorEmbedder(),
            RecordingExtractor(),
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=embed,
            extractor=extractor,
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        seen: list[AddResult] = []

        def cb(r: AddResult) -> None:
            seen.append(r)

        await graph.add(text="hi", on_progress=cb)
        assert len(seen) == 2
        # Each progress result counts the writes committed so far.
        assert seen[0].storage.nodes_written == 3
        assert seen[0].storage.relationships_written == 4
        assert seen[1].storage.nodes_written == seen[0].storage.nodes_written
        assert seen[1].storage.relationships_written == (
            seen[0].storage.relationships_written
        )

    async def test_on_progress_exception_suppressed(self) -> None:
        """Exception in on_progress does not abort add."""

        def bad_cb(_: AddResult) -> None:
            raise RuntimeError("boom")

        store, embed, extractor = (
            RecordingGraphStore(),
            FixedVectorEmbedder(),
            RecordingExtractor(),
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=embed,
            extractor=extractor,
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        result = await graph.add(text="hi", on_progress=bad_cb)
        assert result.ingestion.documents == 1

    @pytest.mark.parametrize(
        ("policy", "expectation"),
        [
            pytest.param(ErrorPolicy.SKIP, nullcontext(), id="skip"),
            pytest.param(
                ErrorPolicy.RAISE,
                pytest.raises(RuntimeError, match="embed backend down"),
                id="raise",
            ),
        ],
    )
    async def test_embedding_failure_in_add_follows_the_error_policy(
        self, policy: ErrorPolicy, expectation: AbstractContextManager[Any]
    ) -> None:
        """Add raises the backend's error, or reports the failed chunk vectors."""

        class _BatchFailingEmbedder(_FailingEmbedder):
            async def embed_one(self, text: str) -> list[float]:
                return [1.0, 2.0, 3.0]

        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=RecordingGraphStore(),
            embedder=_BatchFailingEmbedder(),
            extractor=RecordingExtractor(
                ExtractionResult(
                    entities=[
                        ExtractedEntity(
                            chunk_id=uuid4(),
                            label="Person",
                            text="Bob",
                            char_start=0,
                            char_end=3,
                        )
                    ],
                    relations=[],
                    extractor_name="fake",
                )
            ),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )

        with expectation:
            result = await graph.add(text="Bob", error_policy=policy)
            assert "chunk_embeddings" in [f.item_id for f in result.storage.failures]

    async def test_empty_chunks_writes_only_document_and_section_nodes(self) -> None:
        """No chunks writes the Document and Section nodes and no embeddings."""
        store, embed, extractor = (
            RecordingGraphStore(),
            FixedVectorEmbedder(),
            RecordingExtractor(),
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=embed,
            extractor=extractor,
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        with mock.patch(
            "agrag.ingestion._ingest.chunk_documents",
            side_effect=lambda documents, **_: [
                ChunkedDocument(chunks=[], placements=[]) for _ in documents
            ],
        ):
            result = await graph.add(text="hi", on_progress=lambda _: None)
            assert result.extraction.chunks_processed == 0
            assert result.storage.nodes_written == 2
            assert result.chunks == []

    async def test_relations_keep_their_endpoints_across_documents(self) -> None:
        """Each document's relation joins the two entities that document names."""
        found = {
            "Alice works at Acme.": (
                [("Person", "Alice"), ("Organization", "Acme")],
                "WORKS_AT",
            ),
            "Bob manages Carol.": (
                [("Person", "Bob"), ("Person", "Carol")],
                "MANAGES",
            ),
        }

        class _PairExtractor(Extractor):
            async def extract(
                self, chunk: ChunkModel, schema: GraphSchema
            ) -> ExtractionResult:
                mentions, relation = found[chunk.text]
                return ExtractionResult(
                    entities=[
                        ExtractedEntity(
                            chunk_id=chunk.id,
                            label=label,
                            text=name,
                            char_start=chunk.text.index(name),
                            char_end=chunk.text.index(name) + len(name),
                        )
                        for label, name in mentions
                    ],
                    relations=[
                        ExtractedRelation(
                            chunk_id=chunk.id,
                            label=relation,
                            source_index=0,
                            target_index=1,
                        )
                    ],
                    extractor_name="fake",
                )

        store = RecordingGraphStore()
        graph = await Graph.open(
            schema=GraphSchema(
                name="test",
                version="1",
                entities=[
                    EntityType(label="Person", description="p"),
                    EntityType(label="Organization", description="o"),
                ],
                relations=[
                    RelationType(
                        label="WORKS_AT",
                        description="w",
                        patterns=[("Person", "Organization")],
                    ),
                    RelationType(
                        label="MANAGES",
                        description="m",
                        patterns=[("Person", "Person")],
                    ),
                ],
            ),
            graph_store=store,
            embedder=FixedVectorEmbedder(),
            extractor=_PairExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )

        await graph.add(
            documents=[
                _document(f"doc-{index}", text=text) for index, text in enumerate(found)
            ]
        )

        names = {
            record["id"]: record["properties"]["name"]
            for _, parameters in store.execute_write_calls
            for record in (parameters or {}).get("records", [])
            if "name" in record.get("properties", {})
        }
        written = {
            (names[str(rel.start_id)], rel.type, names[str(rel.end_id)])
            for batch in store.upsert_relations_calls
            for rel in batch
            if rel.type in {"WORKS_AT", "MANAGES"}
        }
        assert written == {
            ("Alice", "WORKS_AT", "Acme"),
            ("Bob", "MANAGES", "Carol"),
        }

    async def test_dropped_counts_are_reported_once(self) -> None:
        """A drop from one chunk is counted once across a multi-chunk document."""
        dropped_from: list[str] = []
        chunk_texts: list[str] = []

        class _DroppingExtractor(Extractor):
            async def extract(
                self, chunk: ChunkModel, schema: GraphSchema
            ) -> ExtractionResult:
                chunk_texts.append(chunk.text)
                first = chunk.text.startswith("Second") and not dropped_from
                if first:
                    dropped_from.append(chunk.text)
                dropped = (
                    [
                        DroppedCount(
                            kind="entity",
                            label="Ghost",
                            reason="schema_validation",
                            count=1,
                            chunk_id=chunk.id,
                        )
                    ]
                    if first
                    else []
                )
                return ExtractionResult(
                    entities=[], relations=[], dropped=dropped, extractor_name="fake"
                )

        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=RecordingGraphStore(),
            embedder=FixedVectorEmbedder(),
            extractor=_DroppingExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )

        result = await graph.add(
            documents=[
                _document("a", text="first text"),
                _document("b", text="Second text goes here. " * 400),
            ]
        )

        assert len(chunk_texts) > 2
        assert result.extraction.dropped == [
            DroppedCount(
                kind="entity", label="Ghost", reason="schema_validation", count=1
            )
        ]

    async def test_consolidate_reports_candidate_read_failure(self) -> None:
        """A failed candidate read is reported and that entity is not compared."""
        e1 = Entity(id=uuid4(), label="Person", name="Alice", source_chunk_ids=[])
        e2 = Entity(id=uuid4(), label="Person", name="alice", source_chunk_ids=[])
        small_schema = GraphSchema(
            name="test",
            version="1",
            entities=[EntityType(label="Person", description="p")],
            relations=[],
        )
        graph = await Graph.open(
            schema=small_schema,
            graph_store=RecordingGraphStore(),
            embedder=FixedVectorEmbedder(),
            extractor=RecordingExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        import agrag.ingestion.resolve.candidate_source as source_module  # noqa: PLC0415

        async def candidates(_self, mention):
            raise RuntimeError("candidate read failed")

        with (
            mock.patch.object(
                maintenance_module, "all_entities_by_label", new_callable=mock.AsyncMock
            ) as mock_all,
            mock.patch.object(
                source_module.GraphCandidateSource, "global_candidates_for", candidates
            ),
        ):
            mock_all.return_value = [e1, e2]

            report = await graph.consolidate(apply=False)

        assert [failure.error_message for failure in report.failures] == [
            "candidate read failed",
            "candidate read failed",
        ]
        assert report.would_match == []
