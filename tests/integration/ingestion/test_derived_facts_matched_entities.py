"""Integration proof that derived facts follow matched entities."""

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import PendingWorkKind, WorkResult
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.evidence import EvidenceSearchMode
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.embedding.base import Embedder
from agrag.evidence import entity_search, explore_relationships
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    match_id_for,
    write_matches_and_rebuild,
)
from agrag.ingestion.settings import CutoverJobSettings, ExtractionSettings
from agrag.loaders.common import text_sections
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store
from tests.integration.e2e._artifact import write_artifact


class _Embedder(Embedder):
    """Return one vector for every text so names resolve as similar."""

    model = "derived-facts-matched-entities-integration"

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
        title="derived facts matched entities",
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


class TestDerivedFactsMatchedEntities:
    """Supersession facts join the members of a matched group."""

    async def test_matched_members_join_supersession_chain(
        self, tmp_path: Path
    ) -> None:
        """A match between two members links their chain steps in the proof."""
        store = build_test_store()
        label = f"Item_{uuid4().hex[:8]}"
        schema = GraphSchema(
            name="derived-facts-matched-entities",
            version="1",
            entities=[EntityType(label=label, description="A test item")],
            relations=[
                RelationType(
                    label="SUPERSEDES",
                    description="Supersedes another item",
                    patterns=[(label, label)],
                ),
            ],
        )
        rules_path = tmp_path / "rules.yaml"
        rules_path.write_text(
            "rules:\n"
            "  - id: supersession_head\n"
            "    kind: supersession\n"
            "    relation: SUPERSEDES\n",
            encoding="utf-8",
        )
        keys = [f"derived://{uuid4().hex}/{name}" for name in ("ab", "bc")]
        source_rows = [
            (
                "Alpha SUPERSEDES Beta was recorded in this test source document.",
                "Alpha",
                "Beta",
            ),
            (
                "Beta Two SUPERSEDES Gamma was recorded in this test source document.",
                "Beta Two",
                "Gamma",
            ),
        ]
        graph: Graph | None = None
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
            for text, source, target in source_rows:
                item = next(
                    item for item in pending.items if text in str(item.input["text"])
                )
                results.append(
                    WorkResult(
                        item_id=item.item_id,
                        content_version=item.content_version,
                        output={
                            "entities": [
                                {"label": label, "text": source},
                                {"label": label, "text": target},
                            ],
                            "relations": [
                                {
                                    "label": "SUPERSEDES",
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

            names = ["Alpha", "Beta", "Beta Two", "Gamma"]
            rows = await store.execute_read(
                "MATCH (entity) WHERE entity.name IN $names "
                "AND $label IN labels(entity) "
                "RETURN entity.name AS name, entity.id AS id",
                {"names": names, "label": label},
            )
            ids = {str(row["name"]): str(row["id"]) for row in rows}
            scope = frozenset(keys)

            chain_before = await explore_relationships(
                store,
                ids["Gamma"],
                scope=scope,
                relation_types=["SUPERSEDED_BY"],
                depth=2,
            )
            assert not any(
                edge.derived and edge.target_id == ids["Alpha"]
                for edge in chain_before.edges
            )

            beta_match = match_id_for(UUID(ids["Beta"]), UUID(ids["Beta Two"]))
            await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=UUID(ids["Beta"]),
                        entity_b_id=UUID(ids["Beta Two"]),
                        comparator="test",
                        decided_at=datetime.now(UTC),
                    )
                ],
                graph_store=store,
                schema=schema,
                members=[
                    Entity(id=UUID(ids["Beta"]), label=label, name="Beta"),
                    Entity(id=UUID(ids["Beta Two"]), label=label, name="Beta Two"),
                ],
            )
            await graph.reevaluate([UUID(ids["Beta"]), UUID(ids["Beta Two"])])

            matched = await explore_relationships(
                store,
                ids["Gamma"],
                scope=scope,
                relation_types=["SUPERSEDED_BY"],
                depth=2,
            )
            derived = next(
                edge
                for edge in matched.edges
                if edge.derived
                and edge.source_id == ids["Gamma"]
                and edge.target_id == ids["Alpha"]
            )
            assert derived.rule_id == "supersession_head"
            assert [
                (premise.source_id, premise.relation_type, premise.target_id)
                for premise in derived.premises
            ] == [
                (ids["Alpha"], "SUPERSEDES", ids["Beta"]),
                (ids["Beta"], "RESOLVED_AS", ids["Beta Two"]),
                (ids["Beta Two"], "SUPERSEDES", ids["Gamma"]),
            ]
            assert {passage.document_key for passage in derived.evidence} == set(keys)

            found = await entity_search(
                store,
                _Embedder(),
                "Beta",
                scope=scope,
                labels=[label],
                mode=EvidenceSearchMode.LEXICAL,
            )
            hit = next(hit for hit in found.hits if hit.name == "Beta Two")
            assert [
                (edge.source_id, edge.target_id) for edge in hit.derived_relationships
            ] == [(ids["Beta Two"], ids["Alpha"])]

            # A cutover leaves the old group beside the new one until its cleanup.
            await store.execute_write(
                "MATCH (entity:_Node {id: $id}) "
                "CREATE (entity)-[:RESOLVED_AS {id: $edge_id}]->"
                "(:_Node:ResolvedEntity {id: $group_id})",
                {
                    "id": ids["Beta"],
                    "edge_id": str(uuid4()),
                    "group_id": str(uuid4()),
                },
            )
            await graph.recompute_derived_facts()

            await graph.deactivate_match(beta_match)
            separated = await explore_relationships(
                store,
                ids["Gamma"],
                scope=scope,
                relation_types=["SUPERSEDED_BY"],
                depth=2,
            )
            assert not any(
                edge.derived and edge.target_id == ids["Alpha"]
                for edge in separated.edges
            )
            artifact = {
                "proof_steps": len(derived.premises),
                "evidence_documents": len(derived.evidence),
                "derived_after_deactivate": any(
                    edge.derived and edge.target_id == ids["Alpha"]
                    for edge in separated.edges
                ),
            }
            assert write_artifact("derived_facts_matched_entities", artifact) == (
                artifact
            )
        finally:
            if graph is not None:
                await graph.close()
            else:
                await store.close()
