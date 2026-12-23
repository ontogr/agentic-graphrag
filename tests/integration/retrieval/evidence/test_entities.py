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
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.entity_search import (
    EdgeKind,
    EntityKind,
    EntityResult,
    ExplorationBound,
    ExplorationNode,
    ExplorationStatus,
)
from agrag.common.data_models.evidence import (
    EvidenceSearchMode,
    EvidenceSearchStatus,
    FetchStatus,
)
from agrag.common.data_models.extraction import (
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_record import RelationRecord
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    PropertySpec,
    RelationType,
)
from agrag.cypher.entities import validate_identifier
from agrag.embedding.base import Embedder
from agrag.evidence import entity_search, explore_relationships, fetch_evidence
from agrag.graphdb.base import GraphStore
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.loaders.common import text_sections
from agrag.schema.errors import UnknownSchemaNameError
from tests.integration._backend import await_indexes, build_test_store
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
_KEYWORD_LABEL = {"aspirin": "drug", "ibuprofen": "drug"}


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
    """Return the id of the entity with a name, found through the graph."""
    result = await entity_search(
        env.store,
        _KeywordEmbedder(),
        name,
        scope=scope,
        labels=[env.drug, env.condition],
        limit=5,
        mode=EvidenceSearchMode.LEXICAL,
    )
    [hit] = [hit for hit in result.hits if hit.name == name]
    return hit.entity_id


def _names(result: EntityResult) -> list[str]:
    """Return the names of the hits, best first."""
    return [hit.name for hit in result.hits]


class TestFindEntities:
    """Entity search returns entities with their visible supporting passages."""

    async def test_result_lists_an_unmatched_scope_entry(
        self, entity_env: EntityEnv
    ) -> None:
        """A scope key that matches no document is reported on the result."""
        wrong = entity_env.key("missing")
        result = await entity_search(
            entity_env.store,
            _KeywordEmbedder(),
            "aspirin headache",
            scope=frozenset({entity_env.headache_note, wrong}),
            labels=[entity_env.drug, entity_env.condition],
            mode=EvidenceSearchMode.LEXICAL,
        )

        assert result.unmatched_scope == [wrong]

    async def test_every_hit_is_supported_by_fetchable_text_with_the_mention(
        self, entity_env: EntityEnv
    ) -> None:
        """Each supported hit cites a passage whose text holds the entity name."""
        scope = frozenset({entity_env.headache_note, entity_env.fever_note})

        result = await entity_search(
            entity_env.store,
            _KeywordEmbedder(),
            "aspirin headache ibuprofen fever",
            scope=scope,
            labels=[entity_env.drug, entity_env.condition],
            limit=10,
            mode=EvidenceSearchMode.LEXICAL,
        )

        assert result.status is EvidenceSearchStatus.OK
        assert _names(result)
        for hit in result.hits:
            assert hit.kind is EntityKind.SUPPORTED
            assert hit.support
            fetched = await fetch_evidence(
                entity_env.store,
                [support.evidence_id for support in hit.support],
                scope=scope,
            )
            for outcome in fetched.outcomes:
                assert outcome.status is FetchStatus.OK
                assert hit.name.lower() in (outcome.text or "").lower()

    @pytest.mark.parametrize(
        "mode",
        [
            EvidenceSearchMode.LEXICAL,
            EvidenceSearchMode.SEMANTIC,
            EvidenceSearchMode.HYBRID,
        ],
    )
    async def test_each_mode_finds_the_entity_by_its_name(
        self, entity_env: EntityEnv, mode: EvidenceSearchMode
    ) -> None:
        """Lexical, semantic and hybrid search all return the named entity."""
        result = await entity_search(
            entity_env.store,
            _KeywordEmbedder(),
            "aspirin",
            scope=frozenset({entity_env.headache_note}),
            labels=[entity_env.drug],
            limit=5,
            mode=mode,
        )

        assert result.status is EvidenceSearchStatus.OK
        assert _names(result)[0] == "Aspirin"

    async def test_operator_characters_in_the_query_are_plain_terms(
        self, entity_env: EntityEnv
    ) -> None:
        """Lucene operators in the query do not break the lexical search."""
        result = await entity_search(
            entity_env.store,
            _KeywordEmbedder(),
            'aspirin" OR (*) AND NOT :~ fever^',
            scope=frozenset({entity_env.headache_note, entity_env.aspirin_fever_note}),
            labels=[entity_env.drug],
            limit=5,
            mode=EvidenceSearchMode.LEXICAL,
        )

        assert result.status is EvidenceSearchStatus.OK
        assert "Aspirin" in _names(result)

    async def test_scope_removes_an_entity_supported_only_out_of_scope(
        self, entity_env: EntityEnv
    ) -> None:
        """An entity whose only passages are out of scope is not returned."""
        out_of_scope = await entity_search(
            entity_env.store,
            _KeywordEmbedder(),
            "ibuprofen",
            scope=frozenset({entity_env.headache_note}),
            labels=[entity_env.drug],
            limit=5,
            mode=EvidenceSearchMode.LEXICAL,
        )
        in_scope = await entity_search(
            entity_env.store,
            _KeywordEmbedder(),
            "ibuprofen",
            scope=frozenset({entity_env.fever_note}),
            labels=[entity_env.drug],
            limit=5,
            mode=EvidenceSearchMode.LEXICAL,
        )

        assert "Ibuprofen" not in _names(out_of_scope)
        assert "Ibuprofen" in _names(in_scope)

    async def test_entity_whose_only_passage_is_superseded_is_never_supported(
        self, entity_env: EntityEnv
    ) -> None:
        """A superseded-only entity is never returned with a supporting passage.

        Ingestion deletes an entity that loses all its evidence on update, so the
        entity is normally absent. If a hit is returned, it must be unsupported and
        carry no passage.
        """
        await entity_env.graph.update(
            entity_env.fever_note, text="Fever needs rest and fluids."
        )

        result = await entity_search(
            entity_env.store,
            _KeywordEmbedder(),
            "ibuprofen",
            scope=frozenset({entity_env.fever_note}),
            labels=[entity_env.drug],
            limit=5,
            mode=EvidenceSearchMode.LEXICAL,
        )

        for hit in result.hits:
            if hit.name == "Ibuprofen":
                assert hit.kind is EntityKind.UNSUPPORTED
                assert hit.support == []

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

        result = await entity_search(
            entity_env.store,
            _KeywordEmbedder(),
            "aspirin",
            scope=frozenset({key}),
            labels=[entity_env.drug, entity_env.condition],
            limit=5,
            mode=EvidenceSearchMode.LEXICAL,
        )

        [hit] = [hit for hit in result.hits if hit.name == "Aspirin"]
        assert hit.support
        assert hit.support[0].heading_path == [heading]

    async def test_support_is_limited_to_support_limit(
        self, entity_env: EntityEnv
    ) -> None:
        """No hit lists more supporting passages than support_limit allows."""
        result = await entity_search(
            entity_env.store,
            _KeywordEmbedder(),
            "fever",
            scope=frozenset({entity_env.fever_note, entity_env.aspirin_fever_note}),
            labels=[entity_env.condition],
            limit=5,
            mode=EvidenceSearchMode.LEXICAL,
            support_limit=1,
        )

        [fever] = [hit for hit in result.hits if hit.name == "Fever"]
        assert len(fever.support) == 1


class TestExplore:
    """Exploration follows typed relations with bounds and support kinds."""

    async def test_supported_relation_is_an_assertion_with_fetchable_evidence(
        self, entity_env: EntityEnv
    ) -> None:
        """A relation with chunk support is an assertion, and its support fetches."""
        scope = frozenset({entity_env.headache_note})
        aspirin = await _entity_id(entity_env, "Aspirin", scope)

        result = await explore_relationships(
            entity_env.store,
            aspirin,
            scope=scope,
            relation_types=[entity_env.treats],
        )

        assert result.status is ExplorationStatus.OK
        [edge] = result.edges
        assert edge.relation_type == entity_env.treats
        assert edge.kind is EdgeKind.ASSERTION
        assert edge.evidence
        fetched = await fetch_evidence(
            entity_env.store,
            [passage.evidence_id for passage in edge.evidence],
            scope=scope,
        )
        assert all(
            "headache" in (outcome.text or "").lower() for outcome in fetched.outcomes
        )

    async def test_relation_without_evidence_is_a_path(
        self, entity_env: EntityEnv
    ) -> None:
        """A connection with no supporting passage is labelled a path."""
        scope = frozenset({entity_env.headache_note, entity_env.fever_note})
        aspirin = await _entity_id(entity_env, "Aspirin", scope)
        ibuprofen = await _entity_id(entity_env, "Ibuprofen", scope)
        await entity_env.store.upsert_relations(
            [
                RelationRecord(
                    id=uuid4(),
                    type=entity_env.links,
                    start_id=aspirin,
                    end_id=ibuprofen,
                    properties={"source_chunk_ids": []},
                )
            ]
        )

        result = await explore_relationships(
            entity_env.store,
            aspirin,
            scope=scope,
            relation_types=[entity_env.links],
        )

        [edge] = result.edges
        assert edge.kind is EdgeKind.PATH
        assert edge.evidence == []

    async def test_depth_one_reports_the_depth_bound_when_more_lies_beyond(
        self, entity_env: EntityEnv
    ) -> None:
        """Depth one stops at the neighbors and reports that more lies beyond."""
        scope = frozenset(
            {
                entity_env.headache_note,
                entity_env.fever_note,
                entity_env.aspirin_fever_note,
            }
        )
        aspirin = await _entity_id(entity_env, "Aspirin", scope)

        result = await explore_relationships(
            entity_env.store, aspirin, scope=scope, depth=1, max_nodes=25
        )

        assert ExplorationBound.DEPTH in result.truncated_by
        assert all(node.depth == 1 for node in result.nodes)
        assert {node.name for node in result.nodes} == {"Headache", "Fever"}

    async def test_depth_two_reaches_the_second_hop(
        self, entity_env: EntityEnv
    ) -> None:
        """Depth two reaches the entity behind the neighbor."""
        scope = frozenset(
            {
                entity_env.headache_note,
                entity_env.fever_note,
                entity_env.aspirin_fever_note,
            }
        )
        aspirin = await _entity_id(entity_env, "Aspirin", scope)

        result = await explore_relationships(
            entity_env.store, aspirin, scope=scope, depth=2, max_nodes=25
        )

        assert "Ibuprofen" in {node.name for node in result.nodes}
        assert ExplorationBound.DEPTH not in result.truncated_by

    async def test_node_bound_truncates_a_hub(self, entity_env: EntityEnv) -> None:
        """A hub with more neighbors than max_nodes reports the node bound."""
        scope = frozenset({entity_env.headache_note, entity_env.aspirin_fever_note})
        aspirin = await _entity_id(entity_env, "Aspirin", scope)

        result = await explore_relationships(
            entity_env.store, aspirin, scope=scope, depth=1, max_nodes=1
        )

        assert len(result.nodes) == 1
        assert result.truncated is True
        assert ExplorationBound.NODES in result.truncated_by

    async def test_edge_bound_truncates_the_result(self, entity_env: EntityEnv) -> None:
        """More edges than max_edges report the edge bound and stop there."""
        scope = frozenset({entity_env.headache_note, entity_env.aspirin_fever_note})
        aspirin = await _entity_id(entity_env, "Aspirin", scope)

        result = await explore_relationships(
            entity_env.store, aspirin, scope=scope, depth=1, max_edges=1
        )

        assert len(result.edges) == 1
        assert ExplorationBound.EDGES in result.truncated_by

    async def test_relation_types_filter_excludes_other_types(
        self, entity_env: EntityEnv
    ) -> None:
        """A relation type that does not match returns no edges."""
        scope = frozenset({entity_env.headache_note})
        aspirin = await _entity_id(entity_env, "Aspirin", scope)

        result = await explore_relationships(
            entity_env.store,
            aspirin,
            scope=scope,
            relation_types=[entity_env.links],
        )

        assert result.status is ExplorationStatus.OK
        assert result.edges == []

    async def test_start_entity_without_visible_support_is_unavailable(
        self, entity_env: EntityEnv
    ) -> None:
        """A start entity with no passage in scope gives unavailable."""
        aspirin = await _entity_id(
            entity_env,
            "Aspirin",
            frozenset({entity_env.headache_note}),
        )

        result = await explore_relationships(
            entity_env.store,
            aspirin,
            scope=frozenset({entity_env.fever_note}),
        )

        assert result.status is ExplorationStatus.UNAVAILABLE
        assert result.nodes == []

    @pytest.mark.parametrize("depth", [0, 3])
    async def test_rejects_a_depth_outside_one_to_two(
        self, entity_env: EntityEnv, depth: int
    ) -> None:
        """A depth below one or above two raises ValueError."""
        with pytest.raises(ValueError):
            await explore_relationships(
                entity_env.store,
                str(uuid4()),
                scope=frozenset({entity_env.headache_note}),
                depth=depth,
            )


@dataclass
class GroundingEnv:
    """A graph whose schema has a parent, a child and restricted relation pairs.

    Attributes:
        run: The per-test id carried by labels, types and document keys.
        store: The connected graph store.
        drug: The parent entity label.
        painkiller: The child entity label, declared after its parent.
        condition: The condition entity label.
        treats: The declared drug-to-condition relation.
        also: A declared condition-to-condition relation.
    """

    run: str
    store: GraphStore
    drug: str
    painkiller: str
    condition: str
    treats: str
    also: str

    def key(self, name: str) -> str:
        """Return the document key for a short name."""
        return f"grounding://{self.run}/{name}"

    @property
    def scope(self) -> frozenset[str]:
        """Return the scope holding the seeded note."""
        return frozenset({self.key("note")})


def _grounding_schema(env: GroundingEnv, *, with_child: bool = True) -> GraphSchema:
    """Return the grounding schema, with or without the child type."""
    strength = PropertySpec(type="string", description="How strong it is.")
    entities = [
        EntityType(
            label=env.drug, description="A drug.", properties={"strength": strength}
        )
    ]
    if with_child:
        entities.append(
            EntityType(
                label=env.painkiller,
                description="A painkiller.",
                parents=[env.drug],
                properties={"strength": strength},
            )
        )
    entities.append(EntityType(label=env.condition, description="A condition."))
    return GraphSchema(
        name="grounding",
        version="1",
        entities=entities,
        relations=[
            RelationType(
                label=env.treats,
                description="A drug treats a condition.",
                patterns=[(env.drug, env.condition)],
            ),
            RelationType(
                label=env.also,
                description="One condition relates to another.",
                patterns=[(env.condition, env.condition)],
            ),
        ],
    )


def _grounding_labels(env: GroundingEnv, *, with_child: bool = True) -> dict[str, str]:
    """Map each keyword to the label the fake extractor emits for it."""
    child = env.painkiller if with_child else env.drug
    return {
        "aspirin": env.drug,
        "ibuprofen": child,
        "headache": env.condition,
        "fever": env.condition,
    }


async def _seed_grounding_rows(env: GroundingEnv) -> None:
    """Write the reserved and disallowed edges and the property values."""
    await env.store.execute_write(
        "MATCH (a:_Node), (b:_Node) "
        "WHERE a.merge_key STARTS WITH $a AND b.merge_key STARTS WITH $b "
        "MERGE (a)-[relation:MATCHES {id: $id}]->(b)",
        {
            "a": f"{env.drug}:aspirin",
            "b": f"{env.painkiller}:ibuprofen",
            "id": str(uuid4()),
        },
    )
    await env.store.execute_write(
        "MATCH (a:_Node), (b:_Node) "
        "WHERE a.merge_key STARTS WITH $a AND b.merge_key STARTS WITH $b "
        f"MERGE (a)-[relation:{env.also} {{id: $id}}]->(b)",
        {
            "a": f"{env.drug}:aspirin",
            "b": f"{env.condition}:headache",
            "id": str(uuid4()),
        },
    )
    for label in (env.drug, env.painkiller, env.condition):
        await env.store.execute_write(
            "MATCH (node:_Node) WHERE node.merge_key STARTS WITH $prefix "
            "SET node.strength = $value",
            {"prefix": f"{label}:", "value": "high"},
        )


async def _cleanup_grounding(env: GroundingEnv) -> None:
    """Delete the document, entities and schema this fixture wrote."""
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
        "MATCH (node:_Node) "
        "WHERE any(label IN labels(node) WHERE label ENDS WITH $run) "
        "DETACH DELETE node",
        {"run": env.run},
    )
    await env.store.execute_write("MATCH (schema:StoredSchema) DETACH DELETE schema")


@pytest.fixture
async def grounding_env() -> AsyncGenerator[GroundingEnv, None]:
    """Open a graph with a declared parent and write edges outside its rules."""
    run = uuid4().hex[:8]
    env = GroundingEnv(
        run=run,
        store=build_test_store(),
        drug=validate_identifier(f"Drug{run}"),
        painkiller=validate_identifier(f"Painkiller{run}"),
        condition=validate_identifier(f"Condition{run}"),
        treats=validate_identifier(f"TREATS{run}"),
        also=validate_identifier(f"ALSO{run}"),
    )
    try:
        graph = await Graph.open(
            schema=_grounding_schema(env),
            graph_store=env.store,
            embedder=_KeywordEmbedder(),
            extractor=_KeywordExtractor(_grounding_labels(env), env.treats),
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=200),
        )
        await await_indexes(env.store)
        await graph.add(
            documents=[
                _document(
                    env.key("note"),
                    "Aspirin relieves headache. Ibuprofen reduces fever.",
                )
            ]
        )
        await _seed_grounding_rows(env)
        yield env
    finally:
        try:
            await _cleanup_grounding(env)
        finally:
            await env.store.close()


class TestSchemaGrounding:
    """Reads resolve types and allowed pairs through the stored schema."""

    async def test_child_entity_shows_its_own_type(
        self, grounding_env: GroundingEnv
    ) -> None:
        """A child sortable after its parent is reported as the child type."""
        result = await entity_search(
            grounding_env.store,
            _KeywordEmbedder(),
            "Ibuprofen",
            scope=grounding_env.scope,
            labels=[
                grounding_env.drug,
                grounding_env.painkiller,
                grounding_env.condition,
            ],
            mode=EvidenceSearchMode.LEXICAL,
        )

        [hit] = [hit for hit in result.hits if hit.name == "Ibuprofen"]
        assert hit.label == grounding_env.painkiller

    async def test_unknown_entity_label_is_an_argument_error(
        self, grounding_env: GroundingEnv
    ) -> None:
        """An undeclared label is refused with the declared labels listed."""
        with pytest.raises(UnknownSchemaNameError) as caught:
            await entity_search(
                grounding_env.store,
                _KeywordEmbedder(),
                "Aspirin",
                scope=grounding_env.scope,
                labels=[grounding_env.drug, "Company"],
                mode=EvidenceSearchMode.LEXICAL,
            )

        assert "Company" in str(caught.value)
        assert grounding_env.drug in str(caught.value)

    async def test_removed_entity_label_is_refused(
        self, grounding_env: GroundingEnv
    ) -> None:
        """A label removed by replacement is no longer accepted as an argument."""
        await Graph.open(
            schema=_grounding_schema(grounding_env, with_child=False),
            graph_store=grounding_env.store,
            embedder=_KeywordEmbedder(),
            extractor=_KeywordExtractor(
                _grounding_labels(grounding_env, with_child=False),
                grounding_env.treats,
            ),
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=200),
            replace_schema=True,
        )

        with pytest.raises(UnknownSchemaNameError, match=grounding_env.painkiller):
            await entity_search(
                grounding_env.store,
                _KeywordEmbedder(),
                "Ibuprofen",
                scope=grounding_env.scope,
                labels=[grounding_env.painkiller],
                mode=EvidenceSearchMode.LEXICAL,
            )

    async def test_parent_label_skips_entities_unlinked_from_that_parent(
        self, grounding_env: GroundingEnv
    ) -> None:
        """A removed parent link stops a parent search from finding the child."""
        schema = _grounding_schema(grounding_env)
        unlinked = schema.model_copy(
            update={
                "entities": [
                    entity.model_copy(update={"parents": []})
                    for entity in schema.entities
                ]
            }
        )
        await Graph.open(
            schema=unlinked,
            graph_store=grounding_env.store,
            embedder=_KeywordEmbedder(),
            extractor=_KeywordExtractor(
                _grounding_labels(grounding_env), grounding_env.treats
            ),
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=200),
            replace_schema=True,
        )

        result = await entity_search(
            grounding_env.store,
            _KeywordEmbedder(),
            "Ibuprofen",
            scope=grounding_env.scope,
            labels=[grounding_env.drug],
            mode=EvidenceSearchMode.LEXICAL,
        )

        assert [hit.name for hit in result.hits if hit.name == "Ibuprofen"] == []

    async def test_relation_type_matches_is_refused(
        self, grounding_env: GroundingEnv
    ) -> None:
        """A graph-owned relation name is refused even though an edge exists."""
        aspirin = await _entity_id(grounding_env, "Aspirin", grounding_env.scope)

        with pytest.raises(UnknownSchemaNameError, match="MATCHES"):
            await explore_relationships(
                grounding_env.store,
                aspirin,
                scope=grounding_env.scope,
                relation_types=["MATCHES"],
            )

    async def test_walk_hides_a_relation_whose_pair_is_not_allowed(
        self, grounding_env: GroundingEnv
    ) -> None:
        """An edge whose end types are not an allowed pair is not returned."""
        aspirin = await _entity_id(grounding_env, "Aspirin", grounding_env.scope)
        stored = await grounding_env.store.execute_read(
            f"MATCH ()-[relation:{grounding_env.also}]->() "
            "RETURN count(relation) AS total"
        )
        assert stored[0]["total"] == 1

        result = await explore_relationships(
            grounding_env.store,
            aspirin,
            scope=grounding_env.scope,
            depth=1,
        )

        assert [
            edge for edge in result.edges if edge.relation_type == grounding_env.also
        ] == []

    async def test_exploration_nodes_carry_declared_properties(
        self, grounding_env: GroundingEnv
    ) -> None:
        """Every exploration node carries the stored non-internal properties."""
        aspirin = await _entity_id(grounding_env, "Aspirin", grounding_env.scope)

        result = await explore_relationships(
            grounding_env.store,
            aspirin,
            scope=grounding_env.scope,
            depth=2,
        )

        assert result.nodes
        assert all(isinstance(node, ExplorationNode) for node in result.nodes)
        assert all(node.properties == {"strength": "high"} for node in result.nodes)
