"""Integration tests for entity search and exploration over matched entities.

"Aspirin" and "ASA" are two entities of one type. Each name is mentioned in
its own documents, and a match written through the resolution API joins them
into one group. Every entity label, relation type and document key carries a
per-run id, so tests can share one database.
"""

from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from agrag.chunking import Chunker
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.entity_search import (
    EdgeKind,
    EntityKind,
    ExplorationBound,
    ExplorationStatus,
)
from agrag.common.data_models.evidence import EvidenceSearchMode, EvidenceSearchStatus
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
from agrag.evidence import entity_search, explore_relationships
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    deactivate_match_and_rebuild,
    match_id_for,
    write_matches_and_rebuild,
)
from agrag.ingestion.settings import ExtractionSettings
from agrag.loaders.common import text_sections
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import await_indexes, build_test_store
from tests.integration.retrieval.evidence._corpus import sha256_of


_DRUG_NAMES = ("Aspirin", "ASA")
_CONDITION_NAMES = ("Headache", "Fever")
_BRAND_NAMES = ("Ecotrin", "Bufferin")
# Longer than the other names, so a word search ranks it below them.
_OTHER_DRUG = "Ibuprofen slow release tablet"


class _FixedEmbedder(Embedder):
    """Return one stable vector, since these tests search by name only."""

    model = "matched-fixed"

    async def dimensions(self) -> int:
        """Return the shared test vector width."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one vector per requested text."""
        return [[1.0] + [0.0] * (FAKE_EMBEDDING_DIMENSIONS - 1) for _ in texts]


class _NameExtractor(Extractor):
    """Extractor that finds the fixed drug and condition names in a chunk.

    Each drug named in a chunk treats each condition named in it, which gives
    one treats relation per pair.
    """

    def __init__(self, labels: dict[str, str], treats_label: str) -> None:
        """Map each name to its run label and name the relation label."""
        self._labels = labels
        self._treats = treats_label

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return one mention per name in the chunk and the treats relations."""
        mentions: list[ExtractedEntity] = []
        drug_indexes: list[int] = []
        condition_indexes: list[int] = []
        names = (*_DRUG_NAMES, *_BRAND_NAMES, _OTHER_DRUG, *_CONDITION_NAMES)
        for name in names:
            start = chunk.text.find(name)
            if start < 0:
                continue
            index = len(mentions)
            mentions.append(
                ExtractedEntity(
                    chunk_id=chunk.id,
                    label=self._labels[name],
                    text=name,
                    char_start=start,
                    char_end=start + len(name),
                )
            )
            if name not in _CONDITION_NAMES:
                drug_indexes.append(index)
            else:
                condition_indexes.append(index)
        relations = [
            ExtractedRelation(
                chunk_id=chunk.id,
                label=self._treats,
                source_index=drug,
                target_index=condition,
            )
            for drug in drug_indexes
            for condition in condition_indexes
        ]
        return ExtractionResult(
            entities=mentions, relations=relations, extractor_name="names"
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
class MatchedEnv:
    """A graph with the Aspirin and ASA entities matched into one group.

    Attributes:
        run: The per-test id that labels and document keys carry.
        store: The connected graph store.
        schema: The schema the graph was written with.
        drug: The drug entity label of this run.
        condition: The condition entity label of this run.
        treats: The treats relation type of this run.
        links: A relation type between two drugs, written directly in tests.
        aspirin_id: The id of the Aspirin entity.
        asa_id: The id of the ASA entity.
        headache_id: The id of the Headache entity.
        fever_id: The id of the Fever entity.
        resolved_id: The id of the resolved entity that joins Aspirin and ASA.
        graph: The graph that wrote the notes.
    """

    run: str
    store: GraphStore
    graph: Graph
    schema: GraphSchema
    drug: str
    condition: str
    treats: str
    links: str
    aspirin_id: str
    asa_id: str
    headache_id: str
    fever_id: str
    resolved_id: str

    def key(self, name: str) -> str:
        """Return the document key for a short name."""
        return f"matched://{self.run}/{name}"

    @property
    def aspirin_note(self) -> str:
        """Return the key of the note that says Aspirin treats Headache."""
        return self.key("aspirin")

    @property
    def asa_note(self) -> str:
        """Return the key of the note that says ASA treats Headache."""
        return self.key("asa")

    @property
    def asa_fever_note(self) -> str:
        """Return the key of the note that says ASA treats Fever."""
        return self.key("asa_fever")

    @property
    def scope(self) -> frozenset[str]:
        """Return the scope that holds all three notes."""
        return frozenset({self.aspirin_note, self.asa_note, self.asa_fever_note})


async def _entity_id(store: GraphStore, label: str, name: str) -> str:
    """Return the id of the committed entity with a label and a name."""
    rows = await store.execute_read(
        f"MATCH (node:{validate_identifier(label)} {{name: $name}}) "
        "RETURN node.id AS id",
        {"name": name},
    )
    [row] = rows
    return str(row["id"])


async def _cleanup(env: MatchedEnv) -> None:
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
        "MATCH (n:ResolvedEntity {id: $id}) DETACH DELETE n",
        {"id": env.resolved_id},
    )
    await env.store.execute_write(
        "MATCH (n) WHERE any(label IN labels(n) WHERE label ENDS WITH $run) "
        "DETACH DELETE n",
        {"run": env.run},
    )


@pytest.fixture
async def matched_env() -> AsyncGenerator[MatchedEnv, None]:
    """Open a graph, add the three notes, and match Aspirin with ASA."""
    run = uuid4().hex[:8]
    drug = f"Drug{run}"
    condition = f"Condition{run}"
    treats = f"TREATS{run}"
    links = f"LINKS{run}"
    schema = GraphSchema(
        name="matched",
        version="1",
        entities=[
            EntityType(
                label=drug,
                description="A medicine.",
                properties={"member_ids": PropertySpec(type="string")},
            ),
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
        **dict.fromkeys((*_DRUG_NAMES, *_BRAND_NAMES, _OTHER_DRUG), drug),
        **dict.fromkeys(_CONDITION_NAMES, condition),
    }
    graph = await Graph.open(
        schema=schema,
        graph_store=store,
        embedder=_FixedEmbedder(),
        extractor=_NameExtractor(labels, treats),
        extraction_settings=ExtractionSettings(mode="gliner"),
        chunker=Chunker(size=200),
    )
    env = MatchedEnv(
        run=run,
        store=store,
        graph=graph,
        schema=schema,
        drug=drug,
        condition=condition,
        treats=treats,
        links=links,
        aspirin_id="",
        asa_id="",
        headache_id="",
        fever_id="",
        resolved_id="",
    )
    try:
        await await_indexes(store)
        await graph.add(
            documents=[
                _document(env.aspirin_note, "Aspirin treats Headache."),
                _document(env.asa_note, "ASA treats Headache."),
                _document(env.asa_fever_note, "ASA treats Fever."),
            ]
        )
        aspirin_id = await _entity_id(store, drug, "Aspirin")
        asa_id = await _entity_id(store, drug, "ASA")
        members = await load_entities(store, [UUID(aspirin_id), UUID(asa_id)])
        rebuild = await write_matches_and_rebuild(
            [
                MatchDecision(
                    entity_a_id=UUID(aspirin_id),
                    entity_b_id=UUID(asa_id),
                    comparator="FuzzyMatch",
                    decided_at=datetime.now(UTC),
                )
            ],
            graph_store=store,
            schema=schema,
            members=list(members.values()),
        )
        [resolved] = rebuild.resolved_entities
        env.aspirin_id = aspirin_id
        env.asa_id = asa_id
        env.headache_id = await _entity_id(store, condition, "Headache")
        env.fever_id = await _entity_id(store, condition, "Fever")
        env.resolved_id = str(resolved.id)
        yield env
    finally:
        try:
            await _cleanup(env)
        finally:
            await store.close()


async def _graph_size(store: GraphStore) -> tuple[int, int]:
    """Return the number of nodes and relations in the graph."""
    [nodes] = await store.execute_read("MATCH (n) RETURN count(n) AS count", {})
    [relations] = await store.execute_read(
        "MATCH ()-[r]->() RETURN count(r) AS count", {}
    )
    return nodes["count"], relations["count"]


class TestMatchedEntitySearch:
    """Entity search returns one hit per matched group."""

    async def test_passage_shared_by_two_members_is_listed_once(
        self, matched_env: MatchedEnv
    ) -> None:
        """A passage that mentions both members is one support of the hit."""
        await matched_env.store.execute_write(
            "MATCH (chunk)-[:MENTIONED_IN]->(:_Node {id: $asa}) "
            "WITH chunk ORDER BY chunk.id LIMIT 1 "
            "MATCH (entity:_Node {id: $aspirin}) "
            "CREATE (chunk)-[:MENTIONED_IN {id: $id}]->(entity)",
            {
                "asa": matched_env.asa_id,
                "aspirin": matched_env.aspirin_id,
                "id": str(uuid4()),
            },
        )

        result = await entity_search(
            matched_env.store,
            _FixedEmbedder(),
            "Aspirin",
            scope=matched_env.scope,
            labels=[matched_env.drug],
            mode=EvidenceSearchMode.LEXICAL,
            support_limit=10,
        )

        [hit] = result.hits
        evidence_ids = [passage.evidence_id for passage in hit.support]
        assert len(evidence_ids) == len(set(evidence_ids))

    async def test_group_is_one_hit_shown_by_its_member_with_most_passages(
        self, matched_env: MatchedEnv
    ) -> None:
        """A limit of one returns the group once, shown by ASA, with its passages."""
        result = await entity_search(
            matched_env.store,
            _FixedEmbedder(),
            "Aspirin ASA",
            scope=matched_env.scope,
            labels=[matched_env.drug, matched_env.condition],
            limit=1,
            mode=EvidenceSearchMode.LEXICAL,
        )

        assert result.status is EvidenceSearchStatus.OK
        [hit] = result.hits
        assert hit.entity_id == matched_env.asa_id
        assert hit.name == "ASA"
        assert hit.other_names == ["Aspirin"]
        assert hit.kind is EntityKind.SUPPORTED
        assert {passage.document_key for passage in hit.support} == {
            matched_env.aspirin_note,
            matched_env.asa_note,
            matched_env.asa_fever_note,
        }

    async def test_search_for_one_member_name_finds_the_group(
        self, matched_env: MatchedEnv
    ) -> None:
        """A search for Aspirin returns the group that holds it, shown by ASA."""
        result = await entity_search(
            matched_env.store,
            _FixedEmbedder(),
            "Aspirin",
            scope=matched_env.scope,
            labels=[matched_env.drug],
            mode=EvidenceSearchMode.LEXICAL,
        )

        [hit] = result.hits
        assert hit.entity_id == matched_env.asa_id
        assert hit.name == "ASA"

    async def test_member_without_passage_in_scope_adds_no_name(
        self, matched_env: MatchedEnv
    ) -> None:
        """ASA has no passage in scope, so the hit does not name it."""
        result = await entity_search(
            matched_env.store,
            _FixedEmbedder(),
            "Aspirin ASA",
            scope=frozenset({matched_env.aspirin_note}),
            labels=[matched_env.drug],
            mode=EvidenceSearchMode.LEXICAL,
        )

        [hit] = result.hits
        assert hit.entity_id == matched_env.aspirin_id
        assert hit.name == "Aspirin"
        assert hit.other_names == []
        assert {passage.document_key for passage in hit.support} == {
            matched_env.aspirin_note
        }

    async def test_out_of_scope_alias_cannot_return_its_visible_group(
        self, matched_env: MatchedEnv
    ) -> None:
        """An alias without scoped support cannot rank its group's search hit."""
        result = await entity_search(
            matched_env.store,
            _FixedEmbedder(),
            "ASA",
            scope=frozenset({matched_env.aspirin_note}),
            labels=[matched_env.drug],
            mode=EvidenceSearchMode.LEXICAL,
        )

        assert result.hits == []

    async def test_properties_come_from_every_member_in_scope(
        self, matched_env: MatchedEnv
    ) -> None:
        """Each member's description shows only while its passages are in scope."""
        for entity_id, description in (
            (matched_env.aspirin_id, "A tablet."),
            (matched_env.asa_id, "A salicylate."),
        ):
            await matched_env.store.execute_write(
                "MATCH (entity:_Node {id: $id}) SET entity.description = $text",
                {"id": entity_id, "text": description},
            )

        both = await entity_search(
            matched_env.store,
            _FixedEmbedder(),
            "Aspirin",
            scope=matched_env.scope,
            labels=[matched_env.drug],
            mode=EvidenceSearchMode.LEXICAL,
        )
        one = await explore_relationships(
            matched_env.store,
            matched_env.aspirin_id,
            scope=frozenset({matched_env.aspirin_note}),
        )

        [hit] = both.hits
        assert hit.properties["description"] == "A salicylate. | A tablet."
        assert one.root is not None
        assert one.root.properties["description"] == "A tablet."

    async def test_members_of_one_group_do_not_crowd_out_another_entity(
        self, matched_env: MatchedEnv
    ) -> None:
        """Four names of one drug leave room for a second drug in two hits."""
        brands = [matched_env.key(name) for name in _BRAND_NAMES]
        other = matched_env.key("other")
        await matched_env.graph.add(
            documents=[
                *(
                    _document(key, f"{name} treats Headache.")
                    for key, name in zip(brands, _BRAND_NAMES, strict=True)
                ),
                _document(other, f"{_OTHER_DRUG} treats Fever."),
            ]
        )
        brand_ids = [
            UUID(await _entity_id(matched_env.store, matched_env.drug, name))
            for name in _BRAND_NAMES
        ]
        aspirin_id = UUID(matched_env.aspirin_id)
        members = await load_entities(matched_env.store, [aspirin_id, *brand_ids])
        rebuild = await write_matches_and_rebuild(
            [
                MatchDecision(
                    entity_a_id=aspirin_id,
                    entity_b_id=brand_id,
                    comparator="FuzzyMatch",
                    decided_at=datetime.now(UTC),
                )
                for brand_id in brand_ids
            ],
            graph_store=matched_env.store,
            schema=matched_env.schema,
            members=list(members.values()),
        )
        [resolved] = rebuild.resolved_entities
        # The new group replaces the fixture's, and cleanup deletes it by this id.
        matched_env.resolved_id = str(resolved.id)

        result = await entity_search(
            matched_env.store,
            _FixedEmbedder(),
            " ".join((*_DRUG_NAMES, *_BRAND_NAMES, "Ibuprofen")),
            scope=matched_env.scope | {*brands, other},
            labels=[matched_env.drug],
            mode=EvidenceSearchMode.LEXICAL,
            limit=2,
        )

        assert [hit.name for hit in result.hits] == ["ASA", _OTHER_DRUG]


class TestMatchedExploration:
    """Exploration treats a matched group as one entity."""

    async def test_member_and_resolved_ids_give_the_same_result(
        self, matched_env: MatchedEnv
    ) -> None:
        """Starting from either member or the resolved entity gives equal results."""
        from_aspirin = await explore_relationships(
            matched_env.store,
            matched_env.aspirin_id,
            scope=matched_env.scope,
        )
        from_asa = await explore_relationships(
            matched_env.store, matched_env.asa_id, scope=matched_env.scope
        )
        from_resolved = await explore_relationships(
            matched_env.store, matched_env.resolved_id, scope=matched_env.scope
        )

        assert from_aspirin.status is ExplorationStatus.OK
        assert from_aspirin == from_asa == from_resolved

    async def test_unrelated_node_ids_are_unavailable(
        self, matched_env: MatchedEnv
    ) -> None:
        """Documents and communities are not interpreted as matched entities."""
        [document] = await matched_env.store.execute_read(
            "MATCH (node:Document {document_key: $key}) RETURN node.id AS id",
            {"key": matched_env.aspirin_note},
        )
        community_id = str(uuid4())
        await matched_env.store.execute_write(
            "CREATE (node:_Node:Community {id: $id, member_ids: $members})",
            {
                "id": community_id,
                "members": [matched_env.aspirin_id, matched_env.asa_id],
            },
        )
        try:
            document_result = await explore_relationships(
                matched_env.store, str(document["id"]), scope=matched_env.scope
            )
            community_result = await explore_relationships(
                matched_env.store, community_id, scope=matched_env.scope
            )
        finally:
            await matched_env.store.execute_write(
                "MATCH (node:_Node {id: $id}) DETACH DELETE node",
                {"id": community_id},
            )

        assert document_result.status is ExplorationStatus.UNAVAILABLE
        assert community_result.status is ExplorationStatus.UNAVAILABLE

    async def test_string_member_ids_entity_property_is_not_group_membership(
        self, matched_env: MatchedEnv
    ) -> None:
        """A declared string property named member_ids stays an entity property."""
        await matched_env.store.execute_write(
            "MATCH (entity:_Node {id: $id}) SET entity.member_ids = 'ordinary text'",
            {"id": matched_env.aspirin_id},
        )

        result = await explore_relationships(
            matched_env.store,
            matched_env.aspirin_id,
            scope=frozenset({matched_env.aspirin_note}),
        )

        assert result.status is ExplorationStatus.OK
        assert {node.name for node in result.nodes} == {"Headache"}

    async def test_relations_of_every_member_are_shown_from_one_member(
        self, matched_env: MatchedEnv
    ) -> None:
        """Fever, a relation of ASA alone, is reached from Aspirin."""
        result = await explore_relationships(
            matched_env.store,
            matched_env.aspirin_id,
            scope=matched_env.scope,
        )

        assert {node.name for node in result.nodes} == {"Headache", "Fever"}
        edges_by_target = {edge.target_id: edge for edge in result.edges}
        assert edges_by_target[matched_env.fever_id].source_id == matched_env.asa_id

    async def test_relation_held_by_both_members_is_one_edge_with_both_passages(
        self, matched_env: MatchedEnv
    ) -> None:
        """Two treats relations to Headache show once, with both passages.

        The edge limit is one, so the merged edge must be counted once and
        must not raise the edge bound. Each name has one passage in this scope,
        so the longer name, Aspirin, shows the group.
        """
        scope = frozenset({matched_env.aspirin_note, matched_env.asa_note})
        result = await explore_relationships(
            matched_env.store,
            matched_env.aspirin_id,
            scope=scope,
            max_edges=1,
        )

        [edge] = result.edges
        assert edge.source_id == matched_env.aspirin_id
        assert edge.target_id == matched_env.headache_id
        assert edge.kind is EdgeKind.ASSERTION
        assert {passage.document_key for passage in edge.evidence} == {
            matched_env.aspirin_note,
            matched_env.asa_note,
        }
        assert ExplorationBound.EDGES not in result.truncated_by

    async def test_neighbour_group_is_one_node_with_other_names(
        self, matched_env: MatchedEnv
    ) -> None:
        """Headache reaches the drug group as one node, not as two members."""
        result = await explore_relationships(
            matched_env.store,
            matched_env.headache_id,
            scope=matched_env.scope,
            max_nodes=1,
        )

        [node] = result.nodes
        assert node.entity_id == matched_env.asa_id
        assert node.name == "ASA"
        assert node.other_names == ["Aspirin"]
        assert ExplorationBound.NODES not in result.truncated_by

    async def test_relation_between_members_is_left_out(
        self, matched_env: MatchedEnv
    ) -> None:
        """A relation between two members of one group is not an edge."""
        await matched_env.store.upsert_relations(
            [
                RelationRecord(
                    id=uuid4(),
                    type=matched_env.links,
                    start_id=matched_env.aspirin_id,
                    end_id=matched_env.asa_id,
                    properties={"source_chunk_ids": []},
                )
            ]
        )

        result = await explore_relationships(
            matched_env.store,
            matched_env.aspirin_id,
            scope=matched_env.scope,
            relation_types=[matched_env.links],
        )

        assert result.status is ExplorationStatus.OK
        assert result.nodes == []
        assert result.edges == []

    async def test_out_of_scope_member_adds_no_name_and_no_edge(
        self, matched_env: MatchedEnv
    ) -> None:
        """With only Aspirin's note in scope, ASA and its relations are absent."""
        result = await explore_relationships(
            matched_env.store,
            matched_env.aspirin_id,
            scope=frozenset({matched_env.aspirin_note}),
        )

        [node] = result.nodes
        assert node.name == "Headache"
        assert node.other_names == []
        [edge] = result.edges
        assert edge.source_id == matched_env.aspirin_id
        assert {passage.document_key for passage in edge.evidence} == {
            matched_env.aspirin_note
        }

    async def test_hidden_member_id_does_not_reveal_its_group(
        self, matched_env: MatchedEnv
    ) -> None:
        """An id whose own passages are out of scope is unavailable."""
        result = await explore_relationships(
            matched_env.store,
            matched_env.asa_id,
            scope=frozenset({matched_env.aspirin_note}),
        )

        assert result.status is ExplorationStatus.UNAVAILABLE

    async def test_undoing_the_match_restores_separate_entities(
        self, matched_env: MatchedEnv
    ) -> None:
        """After the match is deactivated, each drug explores on its own."""
        await deactivate_match_and_rebuild(
            match_id_for(UUID(matched_env.aspirin_id), UUID(matched_env.asa_id)),
            graph_store=matched_env.store,
            schema=matched_env.schema,
        )

        from_aspirin = await explore_relationships(
            matched_env.store, matched_env.aspirin_id, scope=matched_env.scope
        )
        from_asa = await explore_relationships(
            matched_env.store, matched_env.asa_id, scope=matched_env.scope
        )
        from_resolved = await explore_relationships(
            matched_env.store, matched_env.resolved_id, scope=matched_env.scope
        )

        assert {node.name for node in from_aspirin.nodes} == {"Headache"}
        assert {node.name for node in from_asa.nodes} == {"Headache", "Fever"}
        assert from_aspirin.nodes[0].other_names == []
        assert from_resolved.status is ExplorationStatus.UNAVAILABLE

    async def test_reads_write_nothing(self, matched_env: MatchedEnv) -> None:
        """Searching and exploring leave the node and relation counts unchanged."""
        before = await _graph_size(matched_env.store)

        await entity_search(
            matched_env.store,
            _FixedEmbedder(),
            "Aspirin ASA",
            scope=matched_env.scope,
            labels=[matched_env.drug, matched_env.condition],
            limit=1,
            mode=EvidenceSearchMode.LEXICAL,
        )
        await explore_relationships(
            matched_env.store, matched_env.resolved_id, scope=matched_env.scope
        )

        assert await _graph_size(matched_env.store) == before

    async def test_root_identifies_the_matched_start_entity(
        self, matched_env: MatchedEnv
    ) -> None:
        """Exploring from either member returns the same canonical root."""
        from_aspirin = await explore_relationships(
            matched_env.store,
            matched_env.aspirin_id,
            scope=matched_env.scope,
        )
        from_asa = await explore_relationships(
            matched_env.store,
            matched_env.asa_id,
            scope=matched_env.scope,
        )

        assert from_aspirin.status is ExplorationStatus.OK
        assert from_aspirin == from_asa
        assert from_aspirin.root is not None
        assert from_aspirin.root.entity_id in {
            matched_env.aspirin_id,
            matched_env.asa_id,
        }
        assert from_aspirin.root.name in {"Aspirin", "ASA"}
        assert from_aspirin.root.depth == 0
        assert all(
            edge.source_id == from_aspirin.root.entity_id
            for edge in from_aspirin.edges
            if edge.source_id in {matched_env.aspirin_id, matched_env.asa_id}
        )
