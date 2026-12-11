"""Integration proof for rule-derived relations and their source evidence."""

import hashlib
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import PendingWorkKind, WorkResult
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.evidence import EvidenceSearchMode
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.embedding.base import Embedder
from agrag.evidence import entity_search, explore_relationships
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import CutoverJobSettings, ExtractionSettings
from agrag.loaders.common import text_sections
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store
from tests.integration.e2e._artifact import write_artifact


class _Embedder(Embedder):
    """Return deterministic vectors for the graph integration run."""

    model = "derived-facts-integration"

    async def dimensions(self) -> int:
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * (FAKE_EMBEDDING_DIMENSIONS - 1) for _ in texts]


class _EmptyExtractor(Extractor):
    """Leave entity and relation extraction to submitted client work."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        return ExtractionResult(entities=[], relations=[], extractor_name="test")


def _document(key: str, text: str) -> Document:
    return Document(
        text=text,
        title="derived facts",
        uri=key,
        document_key=key,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        loader_name="inline",
        encoding="utf-8",
        char_count=len(text),
        line_count=1,
        sections=text_sections(text),
    )


class TestDerivedFacts:
    """Derived edges follow current source relations and expose their proof."""

    async def test_recomputes_proofs_and_excludes_derived_edges(  # noqa: PLR0915
        self, tmp_path: Path
    ) -> None:
        """Graph reads expose only derived facts whose premise proof is visible."""
        store = build_test_store()
        label = f"Entity_{uuid4().hex[:8]}"
        a_label = f"EntityA_{uuid4().hex[:8]}"
        c_label = f"EntityC_{uuid4().hex[:8]}"
        schema = GraphSchema(
            name="derived-facts",
            version="1",
            entities=[
                EntityType(label=label, description="A test entity"),
                EntityType(label=a_label, description="A source entity"),
                EntityType(label=c_label, description="A terminal entity"),
            ],
            relations=[
                RelationType(
                    label="PART_OF",
                    description="Part of another entity",
                    patterns=[(a_label, label), (label, c_label)],
                ),
                RelationType(
                    label="SUPERSEDES",
                    description="Supersedes another entity",
                    patterns=[(label, label)],
                ),
            ],
        )
        rules_path = tmp_path / "rules.yaml"
        rules_path.write_text(
            "rules:\n"
            "  - id: part_closure\n"
            "    kind: transitive\n"
            "    relation: PART_OF\n"
            "    max_hops: 4\n"
            "  - id: supersession_head\n"
            "    kind: supersession\n"
            "    relation: SUPERSEDES\n",
            encoding="utf-8",
        )
        graph: Graph | None = None
        keys = [
            f"derived://{uuid4().hex}/{name}"
            for name in ("ab", "bc", "xy", "yz", "mn", "nm")
        ]
        source_rows = [
            (
                "A PART_OF B was recorded in this test source document.",
                "A",
                "PART_OF",
                "B",
            ),
            (
                "B PART_OF C was recorded in this test source document.",
                "B",
                "PART_OF",
                "C",
            ),
            (
                "X SUPERSEDES Y was recorded in this test source document.",
                "X",
                "SUPERSEDES",
                "Y",
            ),
            (
                "Y SUPERSEDES Z was recorded in this test source document.",
                "Y",
                "SUPERSEDES",
                "Z",
            ),
            (
                "M SUPERSEDES N was recorded in this test source document.",
                "M",
                "SUPERSEDES",
                "N",
            ),
            (
                "N SUPERSEDES M was recorded in this test source document.",
                "N",
                "SUPERSEDES",
                "M",
            ),
        ]
        try:
            graph = await Graph.open(
                schema=schema,
                graph_store=store,
                embedder=_Embedder(),
                extractor=_EmptyExtractor(),
                extraction_settings=ExtractionSettings(mode="hybrid", client_work=True),
                cutover_settings=CutoverJobSettings(
                    derived_facts={"rules_file": rules_path}
                ),
            )
            await graph.add(
                documents=[
                    _document(key, row[0])
                    for key, row in zip(keys, source_rows, strict=True)
                ]
            )

            pending = await graph.list_pending_work(
                PendingWorkKind.EXTRACTION, limit=10
            )
            results = []
            for _key, (text, source, relation, target) in zip(
                keys, source_rows, strict=True
            ):
                source_label = {"A": a_label, "C": c_label}.get(source, label)
                target_label = {"A": a_label, "C": c_label}.get(target, label)
                item = next(
                    item for item in pending.items if text in str(item.input["text"])
                )
                results.append(
                    WorkResult(
                        item_id=item.item_id,
                        content_version=item.content_version,
                        output={
                            "entities": [
                                {"label": source_label, "text": source},
                                {"label": target_label, "text": target},
                            ],
                            "relations": [
                                {
                                    "label": relation,
                                    "source_text": source,
                                    "target_text": target,
                                }
                            ],
                        },
                    )
                )
            outcome = await graph.submit_work_results(
                PendingWorkKind.EXTRACTION, results
            )
            assert outcome.accepted == 6

            entities = await store.execute_read(
                "MATCH (entity) WHERE entity.name IN $names "
                "AND any(entity_label IN labels(entity) "
                "WHERE entity_label IN $entity_labels) "
                "RETURN entity.name AS name, entity.id AS id",
                {
                    "names": ["A", "B", "C", "X", "Y", "Z", "M", "N"],
                    "entity_labels": [label, a_label, c_label],
                },
            )
            entity_ids = {str(row["name"]): str(row["id"]) for row in entities}
            scope = frozenset(keys)
            exploration = await explore_relationships(
                store,
                entity_ids["A"],
                scope=scope,
                relation_types=["PART_OF"],
                depth=2,
                include_derived=True,
            )
            derived = next(
                edge
                for edge in exploration.edges
                if edge.source_id == entity_ids["A"]
                and edge.target_id == entity_ids["C"]
            )
            assert derived.derived is True
            assert derived.rule_id == "part_closure"
            assert [
                (premise.source_id, premise.relation_type, premise.target_id)
                for premise in derived.premises
            ] == [
                (entity_ids["A"], "PART_OF", entity_ids["B"]),
                (entity_ids["B"], "PART_OF", entity_ids["C"]),
            ]
            assert {passage.document_key for passage in derived.evidence} == {
                keys[0],
                keys[1],
            }

            supersession = await explore_relationships(
                store,
                entity_ids["X"],
                scope=scope,
                relation_types=["SUPERSEDED_BY"],
                depth=2,
            )
            assert {
                edge.target_id
                for edge in supersession.edges
                if edge.derived and edge.source_id == entity_ids["Z"]
            } == {entity_ids["X"]}
            assert {
                edge.source_id
                for edge in supersession.edges
                if edge.derived and edge.target_id == entity_ids["X"]
            } == {entity_ids["Y"], entity_ids["Z"]}

            entity_result = await entity_search(
                store,
                _Embedder(),
                "A",
                scope=scope,
                labels=[a_label],
                mode=EvidenceSearchMode.LEXICAL,
            )
            entity_hit = next(hit for hit in entity_result.hits if hit.name == "A")
            assert any(
                edge.derived
                and edge.source_id == entity_ids["A"]
                and edge.target_id == entity_ids["C"]
                for edge in entity_hit.derived_relationships
            )

            restricted_result = await entity_search(
                store,
                _Embedder(),
                "A",
                scope=frozenset({keys[0]}),
                labels=[a_label],
                mode=EvidenceSearchMode.LEXICAL,
            )
            restricted_hit = next(
                hit for hit in restricted_result.hits if hit.name == "A"
            )
            assert not any(
                edge.derived and edge.target_id == entity_ids["C"]
                for edge in restricted_hit.derived_relationships
            )

            excluded_result = await entity_search(
                store,
                _Embedder(),
                "A",
                scope=scope,
                labels=[a_label],
                mode=EvidenceSearchMode.LEXICAL,
                include_derived=False,
            )
            excluded_hit = next(hit for hit in excluded_result.hits if hit.name == "A")
            assert excluded_hit.derived_relationships == []

            hidden = await explore_relationships(
                store,
                entity_ids["A"],
                scope=scope,
                relation_types=["PART_OF"],
                depth=2,
                include_derived=False,
            )
            assert not any(
                edge.derived and edge.target_id == entity_ids["C"]
                for edge in hidden.edges
            )

            rule_counts = await graph.recompute_derived_facts()
            supersession_count = next(
                count for count in rule_counts if count.rule_id == "supersession_head"
            )
            assert supersession_count.cycles_skipped == 2

            cycle_edges = await store.execute_read(
                "MATCH (source)-[relation:SUPERSEDED_BY {derived: true}]->(target) "
                "WHERE source.name IN $names OR target.name IN $names "
                "RETURN count(relation) AS count",
                {"names": ["M", "N"]},
            )
            assert cycle_edges[0]["count"] == 0

            first_edge_count = await store.execute_read(
                "MATCH ()-[relation {derived: true}]->() "
                "RETURN count(relation) AS count"
            )
            repeated_counts = await graph.recompute_derived_facts()
            repeated_edge_count = await store.execute_read(
                "MATCH ()-[relation {derived: true}]->() "
                "RETURN count(relation) AS count"
            )
            assert repeated_counts == rule_counts
            assert repeated_edge_count == first_edge_count

            await graph.update(keys[3], text="Y SUPERSEDES Z removed")
            # The changed source no longer yields a Y -> Z relation.
            rows = await store.execute_read(
                "MATCH (y)-[r:SUPERSEDED_BY {derived: true}]->(z) "
                "WHERE y.name = 'Z' AND z.name = 'X' RETURN count(r) AS count"
            )
            assert rows[0]["count"] == 0
            artifact = {
                "transitive_proof_length": len(derived.premises),
                "derived_hidden_when_excluded": not any(
                    edge.derived and edge.target_id == entity_ids["C"]
                    for edge in hidden.edges
                ),
                "removed_supersession_count": rows[0]["count"],
                "cycle_entities_skipped": supersession_count.cycles_skipped,
                "derived_edges_after_repeat": repeated_edge_count[0]["count"],
            }
            assert write_artifact("derived_facts", artifact) == artifact
        finally:
            if graph is not None:
                await graph.close()
            else:
                await store.close()
