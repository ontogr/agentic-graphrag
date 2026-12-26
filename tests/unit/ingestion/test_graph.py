"""Tests for the public Graph ingestion API (agrag.ingestion.Graph).

Graph.open and Graph.add are exercised against fake GraphStore, Embedder, and
Extractor implementations, so no real database or LLM calls are made. Covers
adding from a directory, raw text, and prebuilt documents; the mutually
exclusive input validation; progress callbacks; and that Graph.open closes the
store when connecting fails.
"""

import hashlib
import logging
import sys
import unicodedata
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from math import ceil
from pathlib import Path
from typing import Any, Literal
from unittest import mock
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

import agrag.ingestion._ingest as ingest_module
import agrag.ingestion._job_cleanup as job_cleanup_module
import agrag.ingestion.extract as extract_module
from agrag.chunking import Chunker
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.community import (
    COMMUNITY_LABEL,
)
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.document import (
    DOCUMENT_LABEL,
    Document,
    DocumentFamily,
    SourceFormat,
    SourceName,
)
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import (
    ExtractedEntity,
    ExtractionResult,
)
from agrag.common.data_models.graph_record import (
    DeferredWrites,
    NodeRecord,
    RelationRecord,
    UpsertResult,
)
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    PropertySpec,
)
from agrag.common.data_models.normalization import Normalization
from agrag.common.data_models.presets import OPERATIONS
from agrag.common.data_models.resolved_entity import (
    RESOLVED_ENTITY_LABEL,
)
from agrag.common.data_models.structure import version_id
from agrag.common.data_models.vector_record import Distance, VectorHit
from agrag.common.schema_fingerprint import RunRecord, run_record
from agrag.cypher.stored_schema import read_stored_fingerprint_query
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion import Graph
from agrag.ingestion._escalation import format_escalation
from agrag.ingestion.extract import (
    BAMLExtractor,
    ExtractionLLMSettings,
    Extractor,
    ExtractorMissingExtraError,
    GlinerExtractor,
    LLMExtractor,
)
from agrag.ingestion.resolved_entities import PruningResult
from agrag.ingestion.settings import (
    EXTRACTION_PROMPT_ID,
    ExtractionSettings,
)
from agrag.llm.client_config import LLMClientConfig
from agrag.loaders.common import build_prose_document, text_sections
from agrag.loaders.prose import TextLoader
from agrag.loaders.types import ErrorPolicy, LoadStats, ReadOptions, SourceRef
from agrag.schema import SchemaLoadError, load_schema
from agrag.schema.loader import SchemaSource
from tests.unit.ingestion._index_fake import NoIndexesMixin
from tests.unit.ingestion._lease_fake import CutoverJobLeaseFake


_FIXTURES = Path(__file__).parents[1] / "loaders" / "fixtures"


class _NoOpGraphStore(NoIndexesMixin, CutoverJobLeaseFake, GraphStore):
    """A no-op GraphStore for ingestion-only unit tests."""

    def __init__(self) -> None:
        """Create the store, tracking close() calls for cleanup assertions."""
        self.close_calls = 0
        self.stored_schema_json: str | None = None
        self.stored_fingerprint: str | None = None

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        self.close_calls += 1

    def session(self) -> AbstractAsyncContextManager[Any]:
        class _NoOpSession:
            async def __aenter__(self) -> Any:
                return self

            async def __aexit__(self, *exc: object) -> None:
                return None

            async def execute_read(self, *a: Any, **kw: Any) -> list[dict[str, Any]]:
                return []

            async def execute_write(self, *a: Any, **kw: Any) -> list[dict[str, Any]]:
                return []

        return _NoOpSession()  # type: ignore[return-value]

    async def execute_read(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        handled = self.handle_cutover_query(query, parameters)
        if handled is not None:
            return handled
        if query == read_stored_fingerprint_query():
            if self.stored_fingerprint is None:
                return []
            return [{"fingerprint": self.stored_fingerprint}]
        if "StoredSchema" in query and self.stored_schema_json is not None:
            return [{"schema_json": self.stored_schema_json}]
        return []

    async def execute_write(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        handled = self.handle_cutover_query(query, parameters)
        if handled is not None:
            return handled
        if "MERGE (node:StoredSchema" in query and parameters is not None:
            self.stored_schema_json = str(parameters["schema_json"])
            self.stored_fingerprint = str(parameters["fingerprint"])
            return [{"fingerprint": parameters["fingerprint"]}]
        return []

    async def setup_constraints(self) -> None:
        return None

    async def setup_indexes(self) -> None:
        return None

    async def upsert_nodes(
        self,
        label: str,
        nodes: Sequence[NodeRecord],
        *,
        batch_size: int = 256,
        pending_job_id: UUID | None = None,
        deferred: DeferredWrites | None = None,
    ) -> UpsertResult:
        return UpsertResult(written=len(nodes))

    async def upsert_relations(
        self,
        relations: Sequence[RelationRecord],
        *,
        batch_size: int = 256,
        pending_job_id: UUID | None = None,
        deferred: DeferredWrites | None = None,
    ) -> UpsertResult:
        return UpsertResult(written=len(relations))

    async def ensure_vector_index(
        self, *, label: str, vector_property: str, dimensions: int, distance: Distance
    ) -> None:
        return None

    async def ensure_fulltext_index(
        self, *, label: str, properties: Sequence[str]
    ) -> None:
        return None

    async def vector_search(
        self,
        *,
        label: str,
        vector_property: str,
        query_vector: Sequence[float],
        limit: int = 10,
        filters: dict[str, Any] | None = None,
    ) -> list[VectorHit]:
        return []

    async def register_labels(self, labels: Sequence[str]) -> None:
        return None

    async def register_relation_types(self, types: Sequence[str]) -> None:
        return None


class _ZeroVectorEmbedder(Embedder):
    """A fake embedder returning zero vectors."""

    model = "fake"

    async def dimensions(self) -> int:
        return 4

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [[0.0, 0.0, 0.0, 0.0] for _ in texts]


class _EmptyExtractor(Extractor):
    """A fake extractor returning no entities."""

    async def extract(self, chunk: Chunk, schema) -> ExtractionResult:  # type: ignore[no-untyped-def]
        return ExtractionResult(entities=[], relations=[], extractor_name="fake")


class _SchemaRecordingExtractor(Extractor):
    """Records the schema of every extraction and extracts nothing."""

    def __init__(self) -> None:
        """Create the extractor with no recorded schemas."""
        self.received_schemas: list[GraphSchema] = []

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        self.received_schemas.append(schema)
        return ExtractionResult(entities=[], relations=[], extractor_name="fake")


def _write_schema_file(directory: Path) -> Path:
    """Write a one-type YAML schema file and return its path."""
    schema_file = directory / "schema.yaml"
    schema_file.write_text("entities:\n  Gadget: A gadget.\n", encoding="utf-8")
    return schema_file


async def _schema_seen_by_extractor(source: SchemaSource) -> GraphSchema:
    """Open a graph with source, add one note, and return the schema used."""
    extractor = _SchemaRecordingExtractor()
    graph = await Graph.open(
        schema=source,
        graph_store=_NoOpGraphStore(),
        embedder=_ZeroVectorEmbedder(),
        extractor=extractor,
        extraction_settings=ExtractionSettings(mode="gliner"),
    )
    await graph.add(text="A short note.")
    return extractor.received_schemas[0]


async def _open_graph(store: _NoOpGraphStore | None = None) -> Graph:
    """Open a graph with fake dependencies for ingestion-only tests."""
    return await Graph.open(
        schema=DEFAULT_SCHEMA,
        graph_store=store if store is not None else _NoOpGraphStore(),
        embedder=_ZeroVectorEmbedder(),
        extractor=_EmptyExtractor(),
        extraction_settings=ExtractionSettings(mode="gliner"),
    )


def _graph_record(graph: Graph) -> RunRecord:
    """Return the run record the graph stamps on the documents it writes.

    Every graph in these tests opens with DEFAULT_SCHEMA.
    """
    return run_record(
        DEFAULT_SCHEMA,
        graph.extraction_settings,
        effective_mode=graph.effective_mode,
        llm_model=graph.llm_identity,
        prompt_id=EXTRACTION_PROMPT_ID,
    )


def _stored_version_id(graph: Graph, text: str) -> str:
    """Return the version id that an update with ``text`` writes under this graph."""
    normalized = unicodedata.normalize("NFKC", text)
    document = build_prose_document(
        source=SourceRef(uri="memory://doc", extension=".txt"),
        text=normalized,
        encoding="utf-8",
        source_format=SourceFormat.TXT,
        loader_name="inline",
        read_options=ReadOptions(),
        title="inline",
        sections=text_sections(normalized),
    )
    return version_id(_graph_record(graph).stamp(document))


def _matching_chunk_row(graph: Graph, text: str) -> dict[str, str | None]:
    """Return the stamps of an open chunk that an update with ``text`` wrote."""
    record = _graph_record(graph)
    return {
        "version_id": _stored_version_id(graph, text),
        "chunker_hash": graph.chunker.fingerprint,
        "schema_fingerprint": record.schema_fingerprint,
        "extraction_fingerprint": record.extraction_fingerprint,
    }


def _stored_version_reader(
    store: _NoOpGraphStore,
    node_row: dict[str, str],
    chunk_rows: list[dict[str, str | None]],
) -> AsyncMock:
    """Return an execute_read fake that answers the two update lookups.

    Cutover Job and document run queries go to the store's in-memory tables, so
    the update's run record works as it does against a real store.
    """

    async def _read(
        query: str, parameters: Mapping[str, Any] | None = None, **_: object
    ) -> list[dict]:
        handled = store.handle_cutover_query(query, parameters)
        if handled is not None:
            return handled
        if "chunker_hash" in query:
            return chunk_rows
        if "current_content_hash" in query:
            return [node_row]
        return []

    return AsyncMock(side_effect=_read)


class _RecordingOpenStore(_NoOpGraphStore):
    """Records the labels that Graph.open registers and indexes."""

    def __init__(self) -> None:
        """Create the store with no recorded labels."""
        super().__init__()
        self.registered_labels: set[str] = set()
        self.vector_index_labels: set[str] = set()

    async def register_labels(self, labels: Sequence[str]) -> None:
        self.registered_labels.update(labels)

    async def ensure_vector_index(
        self, *, label: str, vector_property: str, dimensions: int, distance: Distance
    ) -> None:
        self.vector_index_labels.add(label)


class TestGraphOpenRegistration:
    """Graph.open provisions storage for every label it writes."""

    async def test_open_provisions_schema_and_derived_labels(self) -> None:
        """Parent, child and derived labels all get a vector index."""
        store = _RecordingOpenStore()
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

        await Graph.open(
            schema=schema,
            graph_store=store,
            embedder=_ZeroVectorEmbedder(),
            extractor=_EmptyExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )

        assert {"Organization", "Vendor"} <= store.registered_labels
        assert {
            "Organization",
            "Vendor",
            RESOLVED_ENTITY_LABEL,
            COMMUNITY_LABEL,
        } <= store.vector_index_labels


class _EmptyLLMExtractor(LLMExtractor):
    """An LLM slot fake for graph configuration tests."""

    async def extract(
        self,
        chunk: Chunk,
        schema: GraphSchema,
        candidates: Sequence[ExtractedEntity] | None = None,
        *,
        source_name: SourceName | None = None,
    ) -> ExtractionResult:
        return ExtractionResult(entities=[], relations=[], extractor_name="llm-fake")


@pytest.fixture(autouse=True)
def local_extraction_for_graph_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the local test extractor unless a test selects another mode."""
    monkeypatch.setenv("EXTRACTION_MODE", "gliner")


def _clear_llm_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Hide LLM settings from the environment and any working-directory .env."""
    for name in (
        "EXTRACTION_LLM_CLIENTS",
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL_NAME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(extract_module, "load_dotenv", lambda *a, **k: False)


_PERSON_WITH_PROPERTIES = GraphSchema(
    name="people",
    version="1",
    entities=[
        EntityType(
            label="Person",
            description="A person named in the text.",
            properties={"role": PropertySpec(type="string")},
        )
    ],
    relations=[],
)


def _properties_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return the captured log records whose message mentions properties."""
    return [record for record in caplog.records if "properties" in record.getMessage()]


class TestGraphExtractionSettings:
    """Graph exposes and resolves its extraction configuration."""

    @pytest.mark.parametrize("from_extractor", [False, True])
    async def test_exposes_the_settings_it_runs_with(
        self, from_extractor: bool
    ) -> None:
        """Passed settings are used, else those of the local GLiNER slot."""
        settings = ExtractionSettings(mode="gliner", entity_threshold=0.6)

        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=_NoOpGraphStore(),
            embedder=_ZeroVectorEmbedder(),
            extractor=(
                GlinerExtractor(settings=settings, model=object())
                if from_extractor
                else _EmptyExtractor()
            ),
            extraction_settings=None if from_extractor else settings,
        )

        assert graph.extraction_settings.entity_threshold == 0.6

    async def test_rejects_settings_different_from_gliner_settings(self) -> None:
        """A graph cannot record settings that differ from its GLiNER slot."""
        extractor = GlinerExtractor(
            settings=ExtractionSettings(mode="gliner", entity_threshold=0.6),
            model=object(),
        )

        with pytest.raises(ValueError, match="same ExtractionSettings"):
            await Graph.open(
                schema=DEFAULT_SCHEMA,
                graph_store=_NoOpGraphStore(),
                embedder=_ZeroVectorEmbedder(),
                extractor=extractor,
                extraction_settings=ExtractionSettings(
                    mode="gliner", entity_threshold=0.9
                ),
            )

    @pytest.mark.parametrize(
        ("mode", "extractor"),
        [("hybrid", _EmptyExtractor()), ("llm", None)],
    )
    async def test_modes_that_need_an_llm_raise_without_one(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        mode: Literal["hybrid", "llm"],
        extractor: Extractor | None,
    ) -> None:
        """Hybrid and LLM extraction name the settings that configure a model."""
        _clear_llm_env(monkeypatch, tmp_path)
        with pytest.raises(ValueError, match="EXTRACTION_LLM_CLIENTS"):
            await Graph.open(
                schema=DEFAULT_SCHEMA,
                graph_store=_NoOpGraphStore(),
                embedder=_ZeroVectorEmbedder(),
                extractor=extractor,
                extraction_settings=ExtractionSettings(mode=mode),
            )

    @pytest.mark.parametrize(
        ("schema", "mode", "warnings"),
        [
            pytest.param(_PERSON_WITH_PROPERTIES, "gliner", 1, id="left-empty"),
            pytest.param(DEFAULT_SCHEMA, "gliner", 0, id="no-properties"),
            pytest.param(_PERSON_WITH_PROPERTIES, "hybrid", 0, id="llm-can-fill"),
        ],
    )
    async def test_warns_when_declared_properties_stay_empty(
        self,
        caplog: pytest.LogCaptureFixture,
        schema: GraphSchema,
        mode: Literal["gliner", "hybrid"],
        warnings: int,
    ) -> None:
        """Only GLiNER alone warns, naming the types whose properties stay empty."""
        with caplog.at_level(logging.WARNING):
            graph = await Graph.open(
                schema=schema,
                graph_store=_NoOpGraphStore(),
                embedder=_ZeroVectorEmbedder(),
                extractor=GlinerExtractor(
                    settings=ExtractionSettings(mode=mode), model=object()
                ),
                llm_extractor=_EmptyLLMExtractor() if mode == "hybrid" else None,
            )

        assert graph.effective_mode == mode
        records = _properties_records(caplog)
        assert [r.levelno for r in records] == [logging.WARNING] * warnings
        assert all("Person" in r.getMessage() for r in records)

    async def test_gliner_mode_without_extra_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A missing GLiNER extra fails while opening a GLiNER graph."""
        monkeypatch.setitem(sys.modules, "gliner2", None)

        with pytest.raises(ExtractorMissingExtraError, match="extract.*extra"):
            await Graph.open(
                schema=DEFAULT_SCHEMA,
                graph_store=_NoOpGraphStore(),
                embedder=_ZeroVectorEmbedder(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )

    async def test_invalid_extraction_client_does_not_use_shared_endpoint(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """An invalid explicit client fails instead of selecting another model."""
        _clear_llm_env(monkeypatch, tmp_path)
        monkeypatch.setenv("LLM_BASE_URL", "http://localhost:8000/v1")
        monkeypatch.setenv("LLM_MODEL_NAME", "shared-model")
        monkeypatch.setenv(
            "EXTRACTION_LLM_CLIENTS",
            '[{"name":"extraction","provider":"openai-generic"}]',
        )

        with pytest.raises(ValidationError):
            await Graph.open(
                schema=DEFAULT_SCHEMA,
                graph_store=_NoOpGraphStore(),
                embedder=_ZeroVectorEmbedder(),
                extraction_settings=ExtractionSettings(mode="llm"),
            )

    async def test_explicit_llm_keeps_hybrid_without_environment_client(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """An LLM passed as llm_extractor is used without environment settings."""
        _clear_llm_env(monkeypatch, tmp_path)

        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=_NoOpGraphStore(),
            embedder=_ZeroVectorEmbedder(),
            extractor=_EmptyExtractor(),
            extraction_settings=ExtractionSettings(mode="hybrid"),
            llm_extractor=_EmptyLLMExtractor(),
        )

        assert graph.effective_mode == "hybrid"
        assert graph.llm_identity == "_EmptyLLMExtractor"

    @pytest.mark.parametrize(
        ("mode", "slots", "match"),
        [
            pytest.param(
                "llm",
                lambda _: {
                    "extractor": _EmptyExtractor(),
                    "llm_extractor": _EmptyLLMExtractor(),
                },
                'extraction mode "llm"',
                id="local-slot-in-llm-mode",
            ),
            pytest.param(
                "hybrid",
                lambda _: {"extractor": _EmptyLLMExtractor()},
                "Pass an LLMExtractor",
                id="llm-extractor-in-local-slot",
            ),
            pytest.param(
                "hybrid",
                lambda _: {
                    "extractor": _EmptyExtractor(),
                    "llm_extractor": _EmptyExtractor(),
                },
                "Pass a local Extractor",
                id="local-extractor-in-llm-slot",
            ),
            pytest.param(
                "gliner",
                lambda settings: {
                    "extractor": GlinerExtractor(settings=settings, model=object()),
                    "llm_extractor": _EmptyLLMExtractor(),
                },
                'extraction mode "gliner"',
                id="llm-slot-in-gliner-mode",
            ),
        ],
    )
    async def test_rejects_extractor_that_does_not_fit_the_mode_or_slot(
        self,
        mode: str,
        slots: Callable[[ExtractionSettings], dict[str, Any]],
        match: str,
    ) -> None:
        """Each slot takes only the kind of extractor that the mode runs."""
        settings = ExtractionSettings(mode=mode)

        with pytest.raises(ValueError, match=match):
            await Graph.open(
                schema=DEFAULT_SCHEMA,
                graph_store=_NoOpGraphStore(),
                embedder=_ZeroVectorEmbedder(),
                extraction_settings=settings,
                **slots(settings),
            )

    async def test_hybrid_builds_default_llm_slot_from_environment(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Configured LLM environment settings create the BAML slot."""
        _clear_llm_env(monkeypatch, tmp_path)
        monkeypatch.setenv("LLM_BASE_URL", "http://localhost:8000/v1")
        monkeypatch.setenv("LLM_MODEL_NAME", "test-model")

        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=_NoOpGraphStore(),
            embedder=_ZeroVectorEmbedder(),
            extractor=_EmptyExtractor(),
            extraction_settings=ExtractionSettings(mode="hybrid"),
        )

        assert graph.effective_mode == "hybrid"
        assert isinstance(graph.llm_extractor, BAMLExtractor)

    async def test_llm_mode_builds_only_default_llm_slot(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """LLM mode opens from environment settings without the GLiNER extra."""
        _clear_llm_env(monkeypatch, tmp_path)
        monkeypatch.setenv("LLM_BASE_URL", "http://localhost:8000/v1")
        monkeypatch.setenv("LLM_MODEL_NAME", "test-model")
        monkeypatch.setitem(sys.modules, "gliner2", None)

        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=_NoOpGraphStore(),
            embedder=_ZeroVectorEmbedder(),
            extraction_settings=ExtractionSettings(mode="llm"),
        )

        assert graph.effective_mode == "llm"
        assert isinstance(graph.llm_extractor, BAMLExtractor)

    async def test_model_name_is_none_without_llm_slot(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A graph without an LLM slot reports no model name."""
        _clear_llm_env(monkeypatch, tmp_path)
        settings = ExtractionSettings(mode="gliner")
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=_NoOpGraphStore(),
            embedder=_ZeroVectorEmbedder(),
            extractor=GlinerExtractor(settings=settings, model=object()),
            extraction_settings=settings,
        )

        assert graph.llm_identity is None

    async def test_model_name_joins_baml_client_models(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A BAML slot reports its configured client model names."""
        _clear_llm_env(monkeypatch, tmp_path)
        settings = ExtractionLLMSettings(
            clients=[
                LLMClientConfig(
                    name="a", provider="openai-generic", model="m1", base_url="http://x"
                ),
                LLMClientConfig(
                    name="b", provider="openai-generic", model="m2", base_url="http://x"
                ),
            ]
        )
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=_NoOpGraphStore(),
            embedder=_ZeroVectorEmbedder(),
            llm_extractor=BAMLExtractor(settings=settings),
            extraction_settings=ExtractionSettings(mode="llm"),
        )

        assert graph.llm_identity == "m1,m2"

    async def test_custom_llm_extractor_uses_its_class_name_for_model(self) -> None:
        """A custom LLM slot reports its class name as the model name."""
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=_NoOpGraphStore(),
            embedder=_ZeroVectorEmbedder(),
            llm_extractor=_EmptyLLMExtractor(),
            extraction_settings=ExtractionSettings(mode="llm"),
        )

        assert graph.llm_identity == "_EmptyLLMExtractor"

    async def test_llm_only_graph_can_add_content(self) -> None:
        """LLM-only graphs still run through the existing ingestion pipeline."""
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=_NoOpGraphStore(),
            embedder=_ZeroVectorEmbedder(),
            llm_extractor=_EmptyLLMExtractor(),
            extraction_settings=ExtractionSettings(mode="llm"),
        )

        result = await graph.add(text="A short note.")

        assert result.extraction.chunks_processed == 1
        assert result.extraction.entities_extracted == 0


class TestGraphAdd:
    """The Graph accepts sources, text, and documents."""

    @pytest.mark.parametrize(
        ("inputs", "match"),
        [
            pytest.param({}, "exactly one", id="no-input"),
            pytest.param({"text": "x", "documents": []}, "exactly one", id="two"),
            pytest.param(
                {"text": "x", "loader": TextLoader()},
                "loader override requires",
                id="loader-with-text",
            ),
            pytest.param(
                {"sources": _FIXTURES, "loader": TextLoader()},
                "single-file source",
                id="loader-with-directory",
            ),
        ],
    )
    async def test_add_rejects_invalid_inputs(
        self, inputs: dict[str, Any], match: str
    ) -> None:
        """Add takes one input, and a loader override takes one file."""
        graph = await _open_graph()

        with pytest.raises(ValueError, match=match):
            await graph.add(**inputs)

    async def test_add_rejects_duplicate_document_keys(self) -> None:
        """An add call cannot join chunks from separate document versions."""
        graph = await _open_graph()
        first = Document(
            text="first",
            title="first",
            uri="memory://first",
            document_key="shared",
            source_format=SourceFormat.TXT,
            family=DocumentFamily.PROSE,
            content_hash=hashlib.sha256(b"first").hexdigest(),
            loader_name="inline",
            char_count=5,
            line_count=1,
        )
        second = first.model_copy(
            update={
                "text": "second",
                "content_hash": hashlib.sha256(b"second").hexdigest(),
            }
        )

        with pytest.raises(ValueError, match="distinct document keys"):
            await graph.add(documents=[first, second])

    def test_chunks_use_distinct_ids_for_each_content_version(self) -> None:
        """Same-index chunks retain their separate version histories."""
        first = Document(
            text="first",
            title="first",
            uri="memory://doc",
            document_key="memory://doc",
            source_format=SourceFormat.TXT,
            family=DocumentFamily.PROSE,
            content_hash=hashlib.sha256(b"first").hexdigest(),
            loader_name="text",
            char_count=5,
            line_count=1,
        )
        second = first.model_copy(
            update={
                "text": "second",
                "content_hash": hashlib.sha256(b"second").hexdigest(),
            }
        )
        chunker = Chunker()

        first_chunk = chunker.chunk(first).chunks[0]
        second_chunk = chunker.chunk(second).chunks[0]

        assert first_chunk.document_node_id == second_chunk.document_node_id
        assert first_chunk.id != second_chunk.id

    @pytest.mark.parametrize(
        "make_sources",
        [
            pytest.param(lambda root: str(root / "*"), id="glob-with-a-directory"),
            pytest.param(lambda root: [root / "a.txt", root / "b.txt"], id="list"),
        ],
    )
    async def test_reads_each_file_the_sources_name(
        self, tmp_path: Path, make_sources: Callable[[Path], Any]
    ) -> None:
        """A glob skips directories and a list reads every file in it."""
        (tmp_path / "sub").mkdir()
        (tmp_path / "a.txt").write_text("hello")
        (tmp_path / "b.txt").write_text("world")
        graph = await _open_graph()

        result = await graph.add(make_sources(tmp_path))

        assert result.ingestion.documents == 2
        assert result.ingestion.sources == 2


class _DocumentRecordingStore(_NoOpGraphStore):
    """Records the keys of the Document nodes it is given."""

    def __init__(self) -> None:
        """Create the store with no recorded documents."""
        super().__init__()
        self.document_keys: set[str] = set()

    async def upsert_nodes(
        self,
        label: str,
        nodes: Sequence[NodeRecord],
        *,
        batch_size: int = 256,
        pending_job_id: UUID | None = None,
        deferred: DeferredWrites | None = None,
    ) -> UpsertResult:
        if label == DOCUMENT_LABEL:
            self.document_keys.update(n.properties["document_key"] for n in nodes)
        return UpsertResult(written=len(nodes))


class _FailingOnExtractor(Extractor):
    """Fails on chunks whose first word is fail_on."""

    def __init__(self, fail_on: str) -> None:
        """Create the extractor with the word that fails."""
        self.fail_on = fail_on

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        if chunk.text.split()[0] == self.fail_on:
            raise RuntimeError("extractor down")
        return ExtractionResult(entities=[], relations=[], extractor_name="rec")


def _named_documents(*names: str) -> list[Document]:
    """Return one short prose document per name, each starting with the name."""
    documents: list[Document] = []
    for name in names:
        text = f"{name} wrote some notes."
        documents.append(
            Document(
                text=text,
                title=name,
                uri=f"memory://{name}",
                document_key=f"memory://{name}",
                source_format=SourceFormat.TXT,
                family=DocumentFamily.PROSE,
                content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                loader_name="text",
                char_count=len(text),
                line_count=1,
            )
        )
    return documents


class TestGraphAddWritesEachBatch:
    """Graph.add writes each walk batch before it extracts the next batch."""

    async def test_large_list_writes_first_batch_before_later_failure(self) -> None:
        """A failure in a later batch leaves the earlier batches written."""
        store = _DocumentRecordingStore()
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_ZeroVectorEmbedder(),
            extractor=_FailingOnExtractor("doc100"),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        docs = _named_documents(*(f"doc{index:03d}" for index in range(101)))

        with pytest.raises(RuntimeError, match="extractor down"):
            await graph.add(documents=docs)

        assert {"memory://doc000", "memory://doc099"} <= store.document_keys
        assert "memory://doc100" not in store.document_keys

    async def test_progress_counts_writes_from_batches_already_committed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Progress runs after each batch and at the end with the totals so far."""
        graph = await _open_graph()
        docs = _named_documents("alpha", "beta")
        monkeypatch.setattr(
            ingest_module, "iter_document_batches", _one_document_per_batch(docs)
        )
        progress: list[Any] = []

        await graph.add(documents=docs, on_progress=progress.append)

        assert [
            (p.storage.nodes_written, p.storage.relationships_written) for p in progress
        ] == [(2, 2), (4, 4), (4, 4)]


class TestGraphUpdate:
    """An update replaces one document version or deletes the document."""

    async def test_update_normalizes_text_before_comparing_content_hash(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An NFKC-equivalent update does not replace the current version."""
        store = _NoOpGraphStore()
        graph = await _open_graph(store)
        node_row = {
            "id": str(uuid4()),
            "current_content_hash": hashlib.sha256(b"K").hexdigest(),
        }
        monkeypatch.setattr(
            store,
            "execute_read",
            _stored_version_reader(store, node_row, [_matching_chunk_row(graph, "Ｋ")]),
        )
        writes = AsyncMock(return_value=[])
        monkeypatch.setattr(store, "execute_write", writes)

        result = await graph.update("memory://doc", text="Ｋ")

        assert result.no_op is True
        writes.assert_not_awaited()

    async def test_update_rejects_multiple_inputs(self) -> None:
        """Update requires exactly one replacement source."""
        graph = await _open_graph()

        with pytest.raises(ValueError, match="exactly one"):
            await graph.update("memory://doc", text="new", sources="other.txt")

    async def test_update_rejects_a_prebuilt_document_with_another_key(self) -> None:
        """A prebuilt document must carry the key that the update names."""
        graph = await _open_graph()
        other = "memory://other"
        note = "A short note."
        document = Document(
            text=note,
            title="note",
            uri=other,
            document_key=other,
            source_format=SourceFormat.TXT,
            family=DocumentFamily.PROSE,
            content_hash=hashlib.sha256(note.encode("utf-8")).hexdigest(),
            loader_name="inline",
            char_count=len(note),
            line_count=1,
        )

        with pytest.raises(ValueError, match="does not match the update key"):
            await graph.update("memory://doc", document=document)

    async def test_update_rejects_source_with_multiple_documents(self) -> None:
        """Update rejects sources that do not resolve to exactly one document."""
        graph = await _open_graph()

        with pytest.raises(ValueError, match="exactly one document"):
            await graph.update("memory://doc", sources=_FIXTURES / "sample.csv")

    async def test_delete_missing_document_is_a_no_op(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Deleting an unknown document does not write graph state."""
        store = _NoOpGraphStore()
        graph = await _open_graph(store)
        monkeypatch.setattr(store, "execute_read", AsyncMock(return_value=[]))
        writes = AsyncMock(return_value=[{"closed": 1}])
        monkeypatch.setattr(store, "execute_write", writes)

        result = await graph.delete_document("memory://missing")

        assert result.no_op is True
        writes.assert_not_awaited()


class TestGraphFailurePolicies:
    """Skipped failures are counted in the result instead of stopping the call."""

    @pytest.mark.parametrize("verb", ["add", "update"])
    async def test_reports_rebuild_failures_in_storage_stats(
        self, monkeypatch: pytest.MonkeyPatch, verb: str
    ) -> None:
        """A skipped rebuild failure appears in the result storage stats."""
        store = _NoOpGraphStore()
        graph = await _open_graph(store)
        member = Entity(
            id=uuid4(), label="Person", name="Alice", properties={}, source_chunk_ids=[]
        )
        # Only the first cleanup of the call finds a group to rebuild.
        seeds = iter([[member.id]])

        async def _prune(*args: object, **kwargs: object) -> PruningResult:
            return PruningResult(
                removed_entity_ids=[],
                removed_resolved_entity_ids=[],
                seed_ids=next(seeds, []),
            )

        monkeypatch.setattr(job_cleanup_module, "prune_orphaned_entities", _prune)
        monkeypatch.setattr(
            job_cleanup_module,
            "rebuild_resolved_entities",
            AsyncMock(side_effect=RuntimeError("database unavailable")),
        )

        if verb == "add":
            result = await graph.add(text="a short note", error_policy=ErrorPolicy.SKIP)
        else:
            update = await graph.update(
                "memory://doc", text="brand new", error_policy=ErrorPolicy.SKIP
            )
            assert update.add_result is not None
            result = update.add_result

        assert result.storage.failures_total == 1
        assert result.storage.failures[0].item_id == str(member.id)
        assert result.storage.failures[0].error_message == "database unavailable"


class TestGraphOpen:
    """Graph.open provisioning failure handling."""

    async def test_connect_failure_closes_store(self) -> None:
        """A failure inside connect() itself still closes the store.

        Regression test: connect() can build and cache a driver before
        connectivity verification fails, so a failure here must still reach
        close() instead of leaking that driver's connection pool.
        """

        class _FailingStore(_NoOpGraphStore):
            async def connect(self) -> None:
                raise RuntimeError("boom")

        store = _FailingStore()
        with pytest.raises(RuntimeError, match="boom"):
            await Graph.open(
                schema=DEFAULT_SCHEMA,
                graph_store=store,
                embedder=_ZeroVectorEmbedder(),
                extractor=_EmptyExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )
        assert store.close_calls == 1


class TestGraphSchemaSources:
    """Graph accepts any source load_schema accepts and converts it once."""

    @staticmethod
    @pytest.mark.parametrize(
        ("make_source", "expected_labels"),
        [
            pytest.param(
                lambda _: ["Person", "Machine"], ["Person", "Machine"], id="labels"
            ),
            pytest.param(
                lambda _: load_schema(["Ticket"]), ["Ticket"], id="graph-schema"
            ),
        ],
    )
    async def test_source_gives_exactly_its_entity_labels(
        make_source: Callable[[Path], SchemaSource],
        expected_labels: list[str],
        tmp_path: Path,
    ) -> None:
        """A label list or a built schema adds no default types."""
        received = await _schema_seen_by_extractor(make_source(tmp_path))

        assert [entity.label for entity in received.entities] == expected_labels

    @staticmethod
    @pytest.mark.parametrize(
        ("make_source", "declared"),
        [
            pytest.param(_write_schema_file, {"Gadget"}, id="yaml-path"),
            pytest.param(
                lambda _: "operations", {"Person", "Facility"}, id="shipped-name"
            ),
            pytest.param(lambda _: OPERATIONS, {"Person", "Facility"}, id="preset"),
        ],
    )
    async def test_source_reaches_the_extractor(
        make_source: Callable[[Path], SchemaSource],
        declared: set[str],
        tmp_path: Path,
    ) -> None:
        """The types that a file, name or preset declares reach extraction."""
        received = await _schema_seen_by_extractor(make_source(tmp_path))

        assert declared <= {entity.label for entity in received.entities}

    async def test_open_rejects_invalid_dict_before_connecting(self) -> None:
        """An invalid dict raises SchemaLoadError and the store never connects."""

        class _ConnectTrackingStore(_NoOpGraphStore):
            def __init__(self) -> None:
                super().__init__()
                self.connect_calls = 0

            async def connect(self) -> None:
                self.connect_calls += 1

        store = _ConnectTrackingStore()
        with pytest.raises(SchemaLoadError):
            await Graph.open(
                schema={"entites": {"Person": "A person."}},
                graph_store=store,
                embedder=_ZeroVectorEmbedder(),
                extractor=_EmptyExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )
        assert store.connect_calls == 0

    @staticmethod
    def test_constructor_rejects_invalid_dict() -> None:
        """Graph(...) raises SchemaLoadError for an invalid dict schema."""
        with pytest.raises(SchemaLoadError):
            Graph(
                schema={"entites": {"Person": "A person."}},
                graph_store=_NoOpGraphStore(),
                embedder=_ZeroVectorEmbedder(),
                extractor=_EmptyExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )


class TestGraphChunking:
    """Graph chunks every document with its one chunker."""

    _TEXT = "The quick brown fox jumps over the lazy dog. " * 20

    async def _open(
        self, chunker: Chunker | None = None
    ) -> tuple[Graph, _NoOpGraphStore]:
        kwargs = {} if chunker is None else {"chunker": chunker}
        store = _NoOpGraphStore()
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=_ZeroVectorEmbedder(),
            extractor=_EmptyExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
            **kwargs,
        )
        return graph, store

    async def test_default_chunker_is_recorded_on_every_chunk(self) -> None:
        """Without a chunker argument, chunks carry the default settings hash."""
        graph, _ = await self._open()

        result = await graph.add(text=self._TEXT, return_chunks=True)

        assert result.chunks
        assert {c.chunker for c in result.chunks} == {"section"}
        assert {c.chunker_hash for c in result.chunks} == {Chunker().fingerprint}
        assert result.chunking.chunks == len(result.chunks)
        assert result.chunking.sections == 1

    async def test_the_chunker_argument_sets_the_chunk_size(self) -> None:
        """A smaller size gives more chunks and a different hash."""
        chunker = Chunker(size=40)
        graph, _ = await self._open(chunker)

        result = await graph.add(text=self._TEXT, return_chunks=True)
        default_graph, _ = await self._open()
        default = await default_graph.add(text=self._TEXT, return_chunks=True)

        assert len(result.chunks) > len(default.chunks)
        assert {c.chunker_hash for c in result.chunks} == {chunker.fingerprint}

    async def test_add_and_update_pass_read_options_to_the_loaders(self) -> None:
        """A none Unicode form keeps a ligature in the chunk text on both paths."""
        graph, _ = await self._open()
        options = ReadOptions(normalization=Normalization(unicode_form="none"))

        added = await graph.add(
            text="\ufb01 rst line", read_options=options, return_chunks=True
        )
        updated = await graph.update(
            "memory://doc", text="\ufb01 rst line", read_options=options
        )

        assert added.chunks[0].text == "\ufb01 rst line"
        assert (
            updated.new_content_hash
            == hashlib.sha256("\ufb01 rst line".encode()).hexdigest()
        )

    async def _update(
        self,
        graph: Graph,
        store: _NoOpGraphStore,
        *,
        chunk_rows: list[dict[str, str | None]],
    ) -> bool:
        node_row = {
            "id": str(uuid4()),
            "current_content_hash": hashlib.sha256(self._TEXT.encode()).hexdigest(),
        }
        reader = _stored_version_reader(store, node_row, chunk_rows)
        with mock.patch.object(store, "execute_read", new=reader):
            result = await graph.update("memory://doc", text=self._TEXT)
        return result.no_op

    @pytest.mark.parametrize(
        "stamp_overrides",
        [
            pytest.param({"chunker_hash": "0123456789abcdef"}, id="chunker"),
            pytest.param(
                {"extraction_fingerprint": "0123456789abcdef"}, id="extraction"
            ),
            pytest.param(None, id="no-open-chunk"),
        ],
    )
    async def test_update_is_not_a_no_op_when_the_stored_stamps_differ(
        self, stamp_overrides: dict[str, str] | None
    ) -> None:
        """A changed stamp, or no open chunk at all, means the update runs."""
        graph, store = await self._open()
        chunk_rows = (
            []
            if stamp_overrides is None
            else [{**_matching_chunk_row(graph, self._TEXT), **stamp_overrides}]
        )

        assert await self._update(graph, store, chunk_rows=chunk_rows) is False


class _ScoreByChunk(Extractor):
    """First extractor: every chunk gets one weak entity (score 0.4)."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        return ExtractionResult(
            entities=[
                ExtractedEntity(
                    chunk_id=chunk.id,
                    label="Person",
                    text=f"p{chunk.index}",
                    char_start=0,
                    char_end=2,
                    confidence=0.4,
                )
            ],
            relations=[],
            extractor_name="first",
        )


class _CountingLlm(LLMExtractor):
    """Escalation extractor that counts its calls."""

    def __init__(self) -> None:
        """Create the extractor with an empty call count."""
        self.calls = 0

    async def extract(
        self,
        chunk: Chunk,
        schema: GraphSchema,
        candidates: Sequence[ExtractedEntity] | None = None,
        *,
        source_name: SourceName | None = None,
    ) -> ExtractionResult:
        self.calls += 1
        return ExtractionResult(entities=[], relations=[], extractor_name="llm")


_MANY_PARAGRAPHS = "\n\n".join(f"Paragraph {i} " + "word " * 30 for i in range(12))
_SHORT_TEXT = "Ada Lovelace wrote notes."


async def _open_escalating_graph(
    llm: LLMExtractor | None,
    *,
    budget: float | str = 0.25,
    mode: Literal["gliner", "hybrid"] = "hybrid",
) -> Graph:
    """Open a graph with a weak first extractor and small chunks.

    The first extractor's 0.4 entities sit below the default entity threshold,
    so the threshold is lowered to keep them as spans that can be ranked.
    """
    return await Graph.open(
        schema=DEFAULT_SCHEMA,
        graph_store=_NoOpGraphStore(),
        embedder=_ZeroVectorEmbedder(),
        extractor=_ScoreByChunk(),
        llm_extractor=llm,
        extraction_settings=ExtractionSettings(
            mode=mode, escalation_budget=budget, entity_threshold=0.3
        ),
        chunker=Chunker(size=40, min_size=10),
    )


def _one_document_per_batch(
    docs: list[Document],
) -> Callable[..., AsyncIterator[tuple[list[Document], LoadStats]]]:
    """Return a stand-in for iter_document_batches that yields one batch each."""

    async def _batches(**_: object) -> AsyncIterator[tuple[list[Document], LoadStats]]:
        stats = LoadStats()
        for document in docs:
            stats.documents += 1
            stats.sources += 1
            yield [document], stats

    return _batches


class TestGraphEscalation:
    """Graph.add and Graph.update apply the budget and report it."""

    async def test_add_returns_the_escalation_report(self) -> None:
        """AddResult.escalation counts the chunks of the whole call."""
        llm = _CountingLlm()
        graph = await _open_escalating_graph(llm)

        result = await graph.add(text=_MANY_PARAGRAPHS)

        report = result.escalation
        assert report.total == result.extraction.chunks_processed > 4
        assert report.eligible == report.total
        assert report.escalated == ceil(report.total * 0.25) == llm.calls
        assert report.left_for_gliner == report.eligible - report.escalated
        assert report.lowest_score_left == 0.4
        assert report.budget_needed == 1.0

    async def test_add_logs_the_report_lines(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Graph.add logs the escalation report of the call."""
        graph = await _open_escalating_graph(_CountingLlm())

        with caplog.at_level(logging.INFO, logger="agrag.ingestion.graph"):
            result = await graph.add(text=_MANY_PARAGRAPHS)

        lines = format_escalation(result.escalation, graph.extraction_settings)
        assert lines
        assert set(lines) <= {r.getMessage() for r in caplog.records}

    async def test_add_logs_no_report_without_an_llm_extractor(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A graph with one extractor does not log escalation lines."""
        graph = await _open_escalating_graph(None, mode="gliner")

        with caplog.at_level(logging.INFO, logger="agrag.ingestion.graph"):
            result = await graph.add(text=_MANY_PARAGRAPHS)

        lines = format_escalation(result.escalation, graph.extraction_settings)
        assert lines
        assert not set(lines) & {r.getMessage() for r in caplog.records}
        assert result.escalation.escalated == 0

    async def test_update_applies_the_budget_to_its_one_document(self) -> None:
        """update() ranks and caps the chunks of the one document it extracts."""
        llm = _CountingLlm()
        graph = await _open_escalating_graph(llm)

        result = await graph.update("memory://doc", text=_MANY_PARAGRAPHS)

        assert result.add_result is not None
        report = result.add_result.escalation
        assert report.total == result.add_result.extraction.chunks_processed
        assert report.escalated == ceil(report.total * 0.25) == llm.calls

    async def test_each_walk_batch_gets_its_own_budget(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two one-chunk batches escalate one chunk each, not a pooled share.

        At 20% a pooled budget of two chunks rounds up to one call. A budget
        per batch rounds each batch up, so both chunks escalate.
        """
        llm = _CountingLlm()
        graph = await _open_escalating_graph(llm, budget=0.2)
        docs = [
            Document(
                text=_SHORT_TEXT,
                title="t",
                uri=f"memory://{name}",
                document_key=f"memory://{name}",
                source_format=SourceFormat.TXT,
                family=DocumentFamily.PROSE,
                content_hash=hashlib.sha256(_SHORT_TEXT.encode("utf-8")).hexdigest(),
                loader_name="text",
                char_count=len(_SHORT_TEXT),
                line_count=1,
            )
            for name in ("a", "b")
        ]
        monkeypatch.setattr(
            ingest_module, "iter_document_batches", _one_document_per_batch(docs)
        )

        result = await graph.add(documents=docs)

        assert llm.calls == 2
        assert (result.escalation.total, result.escalation.escalated) == (2, 2)
        assert result.escalation.budget_needed == 1.0
