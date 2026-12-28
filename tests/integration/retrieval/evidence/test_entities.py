"""Integration tests for entity search and bounded entity exploration.

The fixture adds three short documents through the public Graph API with a
keyword extractor, so entities, mentions and typed relations come from the real
ingestion path. The embedder maps each keyword to one axis of a four-dimensional
vector. Every entity label, relation type and document key carries a per-run id,
so tests can share one database.
"""

from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from uuid import uuid4

import pytest

from agrag.chunking import Chunker
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.discovery import DiscoveryStatus
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.entity_search import EntityKind
from agrag.common.data_models.evidence import (
    FetchStatus,
)
from agrag.common.data_models.expansion import ConnectionKind, RecordKey, RecordKind
from agrag.common.data_models.extraction import (
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    RelationType,
)
from agrag.embedding.base import Embedder
from agrag.evidence import expand_many, fetch_evidence
from agrag.graphdb.base import GraphStore
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.loaders.common import text_sections
from tests.integration._backend import await_indexes, build_test_store
from tests.integration._reads import linked, matched_entities
from tests.integration.retrieval.evidence._corpus import (
    make_sectioned_document,
    sha256_of,
)
from tests.integration.retrieval.evidence._join import join_equal_names


_KEYWORD_AXES: dict[str, tuple[float, float, float, float]] = {
    "aspirin": (1.0, 0.0, 0.0, 0.0),
    "ibuprofen": (0.0, 1.0, 0.0, 0.0),
    "headache": (0.0, 0.0, 1.0, 0.0),
    "fever": (0.0, 0.0, 0.0, 1.0),
}
_KEYWORD_TEXT = {
    "aspirin": "Aspirin",
    "ibuprofen": "Ibuprofen",
    "headache": "Headache",
    "fever": "Fever",
}


class _KeywordEmbedder(Embedder):
    """Embedder whose vectors follow the keywords in the text."""

    model = "keyword"

    async def dimensions(self) -> int:
        """Return 4 dimensions."""
        return 4

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Sum the axis of each keyword found, plus a small constant."""
        vectors: list[list[float]] = []
        for text in texts:
            lowered = text.lower()
            vector = [0.01] * 4
            for keyword, axis in _KEYWORD_AXES.items():
                if keyword in lowered:
                    vector = [v + a for v, a in zip(vector, axis, strict=True)]
            vectors.append(vector)
        return vectors


class _KeywordExtractor(Extractor):
    """Extractor that finds the keywords, and a treats relation between them.

    A drug keyword and a condition keyword in one chunk give one relation. The
    relation label comes from the run's schema, so tests can add their own types.
    """

    def __init__(self, labels: dict[str, str], treats_label: str) -> None:
        """Map each keyword to its entity label and name the relation label."""
        self._labels = labels
        self._treats = treats_label

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return one mention per keyword and a treats relation when it applies."""
        lowered = chunk.text.lower()
        mentions: list[ExtractedEntity] = []
        positions: dict[str, int] = {}
        for keyword in _KEYWORD_AXES:
            start = lowered.find(keyword)
            if start < 0:
                continue
            positions[keyword] = len(mentions)
            mentions.append(
                ExtractedEntity(
                    chunk_id=chunk.id,
                    label=self._labels[keyword],
                    text=_KEYWORD_TEXT[keyword],
                    char_start=start,
                    char_end=start + len(keyword),
                )
            )
        relations: list[ExtractedRelation] = []
        if "aspirin" in positions and "headache" in positions:
            relations.append(
                _relation(chunk, self._treats, positions, "aspirin", "headache")
            )
        if "aspirin" in positions and "fever" in positions:
            relations.append(
                _relation(chunk, self._treats, positions, "aspirin", "fever")
            )
        if "ibuprofen" in positions and "fever" in positions:
            relations.append(
                _relation(chunk, self._treats, positions, "ibuprofen", "fever")
            )
        return ExtractionResult(
            entities=mentions, relations=relations, extractor_name="keyword"
        )


def _relation(
    chunk: Chunk,
    label: str,
    positions: dict[str, int],
    source: str,
    target: str,
) -> ExtractedRelation:
    """Build a relation between two keyword mentions of one chunk."""
    return ExtractedRelation(
        chunk_id=chunk.id,
        label=label,
        source_index=positions[source],
        target_index=positions[target],
    )


def _document(key: str, text: str) -> Document:
    """Build a prose document with an explicit key and one section."""
    return Document(
        text=text,
        title=key.rsplit("/", 1)[-1],
        uri=key,
        document_key=key,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=sha256_of(text),
        loader_name="inline",
        encoding="utf-8",
        char_count=len(text),
        line_count=1,
        sections=text_sections(text),
    )


@dataclass
class EntityEnv:
    """A graph loaded with the keyword documents, under one run id.

    Attributes:
        run: The per-test id that labels and document keys carry.
        store: The connected graph store.
        graph: The graph that wrote the documents.
        drug: The drug entity label of this run.
        condition: The condition entity label of this run.
        treats: The treats relation type of this run.
        links: A relation type with no evidence, written directly in tests.
    """

    run: str
    store: GraphStore
    graph: Graph
    drug: str
    condition: str
    treats: str
    links: str

    def key(self, name: str) -> str:
        """Return the document key for a short name."""
        return f"entities://{self.run}/{name}"

    @property
    def headache_note(self) -> str:
        """Return the key of the note that mentions aspirin and headache."""
        return self.key("headache")

    @property
    def fever_note(self) -> str:
        """Return the key of the note that mentions ibuprofen and fever."""
        return self.key("fever")

    @property
    def aspirin_fever_note(self) -> str:
        """Return the key of the note that mentions aspirin and fever."""
        return self.key("aspirin_fever")


async def _cleanup(env: EntityEnv) -> None:
    """Delete the nodes this run wrote, leaving the shared database as it was."""
    await env.store.execute_write(
        "MATCH (d:Document) WHERE d.document_key STARTS WITH $prefix "
        "MATCH (d)-[:HAS_PART]->(c:Chunk) DETACH DELETE c",
        {"prefix": env.key("")},
    )
    await env.store.execute_write(
        "MATCH (d:Document) WHERE d.document_key STARTS WITH $prefix DETACH DELETE d",
        {"prefix": env.key("")},
    )
    await env.store.execute_write(
        "MATCH (member)-[:RESOLVED_AS]->(n) "
        "WHERE any(label IN labels(member) WHERE label ENDS WITH $run) "
        "DETACH DELETE n",
        {"run": env.run},
    )
    await env.store.execute_write(
        "MATCH (n) WHERE any(label IN labels(n) WHERE label ENDS WITH $run) "
        "DETACH DELETE n",
        {"run": env.run},
    )


@pytest.fixture
async def entity_env() -> AsyncGenerator[EntityEnv, None]:
    """Open a graph with the run's schema and add the keyword documents."""
    run = uuid4().hex[:8]
    drug = f"Drug{run}"
    condition = f"Condition{run}"
    treats = f"TREATS{run}"
    links = f"LINKS{run}"
    schema = GraphSchema(
        name="entities",
        version="1",
        entities=[
            EntityType(label=drug, description="A medicine."),
            EntityType(label=condition, description="A health problem."),
        ],
        relations=[
            RelationType(
                label=treats,
                description="A medicine treats a condition.",
                patterns=[(drug, condition)],
            ),
            RelationType(
                label=links,
                description="A link written without evidence.",
                patterns=[(drug, drug)],
            ),
        ],
    )
    store = build_test_store()
    labels = {
        "aspirin": drug,
        "ibuprofen": drug,
        "headache": condition,
        "fever": condition,
    }
    graph = await Graph.open(
        schema=schema,
        graph_store=store,
        embedder=_KeywordEmbedder(),
        extractor=_KeywordExtractor(labels, treats),
        extraction_settings=ExtractionSettings(mode="gliner"),
        chunker=Chunker(size=200),
    )
    env = EntityEnv(
        run=run,
        store=store,
        graph=graph,
        drug=drug,
        condition=condition,
        treats=treats,
        links=links,
    )
    try:
        await await_indexes(store)
        await graph.add(
            documents=[
                _document(env.headache_note, "Aspirin relieves headache in adults."),
                _document(env.fever_note, "Ibuprofen reduces fever after surgery."),
                _document(env.aspirin_fever_note, "Aspirin also helps with fever."),
            ]
        )
        await join_equal_names(store, schema, [drug, condition])
        yield env
    finally:
        try:
            await _cleanup(env)
        finally:
            await store.close()


async def _entity_id(env: EntityEnv, name: str, scope: frozenset[str]) -> str:
    """Return the id of the matched entity with a name, found through the graph."""
    entities = await matched_entities(
        env.store,
        _KeywordEmbedder(),
        name,
        scope=scope,
        labels=[env.drug, env.condition],
        limit=5,
    )
    [entity] = [entity for entity in entities if entity.name == name]
    return entity.entity_id


class TestFindEntities:
    """Name search returns entities with their visible supporting passages."""

    async def test_every_hit_is_supported_by_fetchable_text_with_the_mention(
        self, entity_env: EntityEnv
    ) -> None:
        """Each supported entity cites a passage whose text holds the entity name."""
        scope = frozenset({entity_env.headache_note, entity_env.fever_note})

        entities = await matched_entities(
            entity_env.store,
            _KeywordEmbedder(),
            "aspirin headache ibuprofen fever",
            scope=scope,
            labels=[entity_env.drug, entity_env.condition],
            limit=10,
        )

        assert entities
        for entity in entities:
            assert entity.kind is EntityKind.SUPPORTED
            assert entity.support
            fetched = await fetch_evidence(
                entity_env.store,
                [support.evidence_id for support in entity.support],
                scope=scope,
            )
            for outcome in fetched.outcomes:
                assert outcome.status is FetchStatus.OK
                assert entity.name.lower() in (outcome.text or "").lower()

    async def test_a_name_finds_the_entity_it_names(
        self, entity_env: EntityEnv
    ) -> None:
        """A plain word finds the entity with that name."""
        entities = await matched_entities(
            entity_env.store,
            _KeywordEmbedder(),
            "aspirin",
            scope=frozenset({entity_env.headache_note}),
            labels=[entity_env.drug],
            limit=5,
        )

        assert entities[0].name == "Aspirin"

    async def test_operator_characters_in_the_query_are_plain_terms(
        self, entity_env: EntityEnv
    ) -> None:
        """Lucene operators in the query do not break the name search."""
        entities = await matched_entities(
            entity_env.store,
            _KeywordEmbedder(),
            'aspirin" OR (*) AND NOT :~ fever^',
            scope=frozenset({entity_env.headache_note, entity_env.aspirin_fever_note}),
            labels=[entity_env.drug],
            limit=5,
        )

        assert "Aspirin" in [entity.name for entity in entities]

    async def test_scope_removes_an_entity_supported_only_out_of_scope(
        self, entity_env: EntityEnv
    ) -> None:
        """An entity whose only passages are out of scope is not returned."""
        out_of_scope = await matched_entities(
            entity_env.store,
            _KeywordEmbedder(),
            "ibuprofen",
            scope=frozenset({entity_env.headache_note}),
            labels=[entity_env.drug],
            limit=5,
        )
        in_scope = await matched_entities(
            entity_env.store,
            _KeywordEmbedder(),
            "ibuprofen",
            scope=frozenset({entity_env.fever_note}),
            labels=[entity_env.drug],
            limit=5,
        )

        assert "Ibuprofen" not in [entity.name for entity in out_of_scope]
        assert "Ibuprofen" in [entity.name for entity in in_scope]

    async def test_entity_whose_only_passage_is_superseded_is_never_supported(
        self, entity_env: EntityEnv
    ) -> None:
        """An update that drops the mention leaves no supported entity."""

        async def supported() -> list[str]:
            entities = await matched_entities(
                entity_env.store,
                _KeywordEmbedder(),
                "ibuprofen",
                scope=frozenset({entity_env.fever_note}),
                labels=[entity_env.drug],
                limit=5,
            )
            return [entity.name for entity in entities if entity.support]

        before = await supported()
        await entity_env.graph.update(
            entity_env.fever_note, text="Fever needs rest and fluids."
        )

        assert "Ibuprofen" in before
        assert "Ibuprofen" not in await supported()

    async def test_support_carries_the_heading_path(
        self, entity_env: EntityEnv
    ) -> None:
        """A supporting passage reports the heading above its chunk."""
        heading = "Golf Notes"
        key = entity_env.key("headed")
        await entity_env.graph.add(
            documents=[
                make_sectioned_document(
                    key, [(heading, ["Aspirin relieves headache."])]
                )
            ]
        )

        entities = await matched_entities(
            entity_env.store,
            _KeywordEmbedder(),
            "aspirin",
            scope=frozenset({key}),
            labels=[entity_env.drug, entity_env.condition],
            limit=5,
        )

        [aspirin] = [entity for entity in entities if entity.name == "Aspirin"]
        assert aspirin.support
        assert aspirin.support[0].heading_path == [heading]


class TestLinks:
    """Links of an entity are read from the passages that state them."""

    async def test_supported_relation_is_an_assertion_with_fetchable_evidence(
        self, entity_env: EntityEnv
    ) -> None:
        """A relation with chunk support is an assertion, and its support fetches."""
        scope = frozenset({entity_env.headache_note})
        aspirin = await _entity_id(entity_env, "Aspirin", scope)

        links = await linked(
            entity_env.store,
            RecordKey(kind=RecordKind.ENTITY, id=aspirin),
            scope=scope,
            kind=ConnectionKind.ASSERTION,
        )

        [link] = [link for link in links if link.stored_edge == entity_env.treats]
        assert link.sources
        fetched = await fetch_evidence(
            entity_env.store,
            [source.evidence_id for source in link.sources],
            scope=scope,
        )
        assert all(
            "headache" in (outcome.text or "").lower() for outcome in fetched.outcomes
        )

    async def test_start_entity_without_visible_support_is_unavailable(
        self, entity_env: EntityEnv
    ) -> None:
        """A start entity with no passage in scope gives unavailable."""
        aspirin = await _entity_id(
            entity_env,
            "Aspirin",
            frozenset({entity_env.headache_note}),
        )

        [expansion] = await expand_many(
            entity_env.store,
            [RecordKey(kind=RecordKind.ENTITY, id=aspirin)],
            scope=frozenset({entity_env.fever_note}),
        )

        assert expansion.status is DiscoveryStatus.UNAVAILABLE
