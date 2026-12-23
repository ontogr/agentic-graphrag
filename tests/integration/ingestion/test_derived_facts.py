"""Integration proof for rule-derived relations and their source evidence."""

import hashlib
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

import pytest

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import PendingWorkKind, WorkResult
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.evidence import EvidenceSearchMode
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.common.data_models.update_decision import UpdateDecision
from agrag.cypher.derived_facts import (
    derived_facts_activation_query,
    replace_derived_facts_query,
)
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


async def _answer_name_questions(graph: Graph) -> None:
    """Answer each open name question with all of its mentions in one group.

    Repeated names join only after a client answers their name question.
    """
    while True:
        batch = await graph.list_pending_work(
            PendingWorkKind.MATCH_VERIFICATION, limit=50
        )
        names = [item for item in batch.items if item.item_id.startswith("name:")]
        if not names:
            return
        for item in names:
            outcome = await graph.submit_work_results(
                PendingWorkKind.MATCH_VERIFICATION,
                [
                    WorkResult(
                        item_id=item.item_id,
                        content_version=item.content_version,
                        output={
                            "groups": [list(range(1, len(item.input["mentions"]) + 1))],
                            "uncertain": [],
                        },
                    )
                ],
            )
            assert outcome.accepted == 1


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
                    patterns=[(a_label, label), (label, c_label), (c_label, label)],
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
            for name in ("ab", "bc", "xy", "yz", "mn", "nm", "cd", "de")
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
            (
                "C PART_OF D was recorded in this test source document.",
                "C",
                "PART_OF",
                "D",
            ),
            (
                "D PART_OF E was recorded in this test source document.",
                "D",
                "PART_OF",
                "E",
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
                source_label = {"A": a_label, "C": c_label, "E": c_label}.get(
                    source, label
                )
                target_label = {"A": a_label, "C": c_label, "E": c_label}.get(
                    target, label
                )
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
            assert outcome.accepted == len(source_rows)
            await _answer_name_questions(graph)

            entities = await store.execute_read(
                "MATCH (entity) WHERE entity.name IN $names "
                "AND any(entity_label IN labels(entity) "
                "WHERE entity_label IN $entity_labels) "
                "RETURN entity.name AS name, entity.id AS id",
                {
                    "names": ["A", "B", "C", "D", "E", "X", "Y", "Z", "M", "N"],
                    "entity_labels": [label, a_label, c_label],
                },
            )
            entity_ids = {str(row["name"]): str(row["id"]) for row in entities}
            # A name can have one raw entity per document, so endpoints are compared
            # by name.
            names_of = {str(row["id"]): str(row["name"]) for row in entities}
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
                if names_of[str(edge.source_id)] == "A"
                and names_of[str(edge.target_id)] == "C"
            )
            assert derived.derived is True
            assert derived.rule_id == "part_closure"
            assert [
                (
                    names_of[str(premise.source_id)],
                    premise.relation_type,
                    names_of[str(premise.target_id)],
                )
                for premise in derived.premises
            ] == [
                ("A", "PART_OF", "B"),
                # The proof crosses from one raw B to the other through their join.
                ("B", "RESOLVED_AS", "B"),
                ("B", "PART_OF", "C"),
            ]
            assert {passage.document_key for passage in derived.evidence} == {
                keys[0],
                keys[1],
            }

            long_proof = next(
                edge
                for edge in exploration.edges
                if names_of[str(edge.source_id)] == "A"
                and names_of[str(edge.target_id)] == "E"
            )
            stated = [
                premise
                for premise in long_proof.premises
                if premise.relation_type == "PART_OF"
            ]
            assert len(stated) == 4
            assert {passage.document_key for passage in long_proof.evidence} == {
                keys[0],
                keys[1],
                keys[6],
                keys[7],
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
                if edge.derived and names_of[str(edge.source_id)] == "Z"
            } == {entity_ids["X"]}
            assert {
                names_of[str(edge.source_id)]
                for edge in supersession.edges
                if edge.derived and names_of[str(edge.target_id)] == "X"
            } == {"Y", "Z"}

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
                and names_of[str(edge.source_id)] == "A"
                and names_of[str(edge.target_id)] == "C"
                for edge in entity_hit.derived_relationships
            )

            # C is visible through the C-D document, but the B-C premise is not.
            restricted_result = await entity_search(
                store,
                _Embedder(),
                "A",
                scope=frozenset({keys[0], keys[6]}),
                labels=[a_label],
                mode=EvidenceSearchMode.LEXICAL,
            )
            restricted_hit = next(
                hit for hit in restricted_result.hits if hit.name == "A"
            )
            assert not any(
                edge.derived and names_of[str(edge.target_id)] == "C"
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
                edge.derived and names_of[str(edge.target_id)] == "C"
                for edge in hidden.edges
            )

            rule_counts = await graph.recompute_derived_facts()
            supersession_count = next(
                count for count in rule_counts if count.rule_id == "supersession_head"
            )
            assert supersession_count.cycles_skipped == 2

            for name in ("M", "N"):
                cycle = await explore_relationships(
                    store,
                    entity_ids[name],
                    scope=scope,
                    relation_types=["SUPERSEDED_BY"],
                )
                assert cycle.edges == []

            repeated_counts = await graph.recompute_derived_facts()
            repeated_exploration = await explore_relationships(
                store,
                entity_ids["X"],
                scope=scope,
                relation_types=["SUPERSEDED_BY"],
                depth=2,
            )
            assert repeated_counts == rule_counts
            assert repeated_exploration.edges == supersession.edges

            activation = await store.execute_read(
                derived_facts_activation_query(), {"activation_id": None}
            )
            rejected_rebuild = await store.execute_write(
                replace_derived_facts_query([]),
                {
                    "premise_relation_types": ["PART_OF"],
                    "expected_premises": [],
                    "entity_ids": [],
                    "expected_groups": [],
                    "activation_id": activation[0]["id"],
                    "counts": "[]",
                },
            )
            assert rejected_rebuild == []
            after_stale_rebuild = await explore_relationships(
                store, entity_ids["X"], scope=scope, relation_types=["SUPERSEDED_BY"]
            )
            assert after_stale_rebuild.edges == supersession.edges

            valid_rules = rules_path.read_text(encoding="utf-8")
            rules_path.write_text(
                valid_rules.replace("relation: SUPERSEDES", "relation: TYPO"),
                encoding="utf-8",
            )
            with pytest.raises(ValueError, match="TYPO"):
                await graph.recompute_derived_facts()
            with pytest.raises(ValueError, match="TYPO"):
                await graph.update(keys[3], text="Y SUPERSEDES Z removed")
            header_edit = _document(keys[0], source_rows[0][0]).model_copy(
                update={"metadata": {"status": "published"}}
            )
            header_update = await graph.update(keys[0], document=header_edit)
            assert header_update.decision is UpdateDecision.METADATA_ONLY
            after_invalid_edit = await explore_relationships(
                store, entity_ids["X"], scope=scope, relation_types=["SUPERSEDED_BY"]
            )
            assert after_invalid_edit.edges == supersession.edges
            rules_path.write_text(valid_rules, encoding="utf-8")

            await graph.update(keys[3], text="Y SUPERSEDES Z removed")
            remaining = await explore_relationships(
                store,
                entity_ids["X"],
                scope=scope,
                relation_types=["SUPERSEDED_BY"],
                depth=2,
            )
            assert [
                (names_of[str(edge.source_id)], names_of[str(edge.target_id)])
                for edge in remaining.edges
            ] == [("Y", "X")]
            artifact = {
                "transitive_proof_length": len(derived.premises),
                "derived_hidden_when_excluded": not any(
                    edge.derived and names_of[str(edge.target_id)] == "C"
                    for edge in hidden.edges
                ),
                "remaining_supersession_count": len(remaining.edges),
                "cycle_entities_skipped": supersession_count.cycles_skipped,
                "supersession_edges_after_repeat": len(repeated_exploration.edges),
            }
            assert write_artifact("derived_facts", artifact) == artifact
        finally:
            if graph is not None:
                await graph.close()
            else:
                await store.close()
