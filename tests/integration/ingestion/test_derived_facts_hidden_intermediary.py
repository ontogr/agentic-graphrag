"""Scoped reads hide derived facts whose proof uses an out-of-scope entity."""

import hashlib
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import (
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.embedding.base import Embedder
from agrag.evidence import explore_relationships
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.resolved_entities import MatchDecision, write_matches_and_rebuild
from agrag.ingestion.settings import CutoverJobSettings, ExtractionSettings
from agrag.loaders.common import text_sections
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store


class _Embedder(Embedder):
    """Return deterministic vectors for the integration graph."""

    model = "derived-facts-hidden-intermediary-integration"

    async def dimensions(self) -> int:
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * (FAKE_EMBEDDING_DIMENSIONS - 1) for _ in texts]


class _SourceExtractor(Extractor):
    """Extract the fixed entities and relations used by the test."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        names = ["Xray", "Alpha", "Bridge", "Charlie", "Yankee"]
        entities = []
        indices = {}
        for name in names:
            match = re.search(rf"\b{name}\b", chunk.text)
            if match:
                indices[name] = len(entities)
                entities.append(
                    ExtractedEntity(
                        chunk_id=chunk.id,
                        label=schema.entities[0].label,
                        text=name,
                        char_start=match.start(),
                        char_end=match.end(),
                    )
                )
        relations = []
        if "Xray" in indices and "Alpha" in indices:
            relations.append(
                ExtractedRelation(
                    chunk_id=chunk.id,
                    label="PART_OF",
                    source_index=indices["Xray"],
                    target_index=indices["Alpha"],
                )
            )
        if "Charlie" in indices and "Yankee" in indices:
            relations.append(
                ExtractedRelation(
                    chunk_id=chunk.id,
                    label="PART_OF",
                    source_index=indices["Charlie"],
                    target_index=indices["Yankee"],
                )
            )
        return ExtractionResult(
            entities=entities, relations=relations, extractor_name="test"
        )


def _document(key: str, text: str) -> Document:
    return Document(
        text=text,
        title="hidden intermediary",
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


class TestDerivedFactsHiddenIntermediary:
    """Out-of-scope proof steps do not expose derived conclusions."""

    async def test_hidden_intermediary_is_absent_from_scoped_proof(
        self, tmp_path: Path
    ) -> None:
        """The proof joins visible members without returning the hidden member."""
        store = build_test_store()
        label = f"Entity_{uuid4().hex[:8]}"
        schema = GraphSchema(
            name="derived-facts-hidden-intermediary",
            version="1",
            entities=[EntityType(label=label, description="A test entity")],
            relations=[
                RelationType(
                    label="PART_OF",
                    description="Part of another entity",
                    patterns=[(label, label)],
                )
            ],
        )
        rules_path = tmp_path / "rules.yaml"
        rules_path.write_text(
            "rules:\n"
            "  - id: part_closure\n"
            "    kind: transitive\n"
            "    relation: PART_OF\n"
            "    max_hops: 3\n",
            encoding="utf-8",
        )
        source_rows = [
            ("Xray PART_OF Alpha inside the requested scope.", "Xray", "Alpha"),
            ("Charlie PART_OF Yankee inside the requested scope.", "Charlie", "Yankee"),
            ("Bridge is named only outside the requested scope.", "Bridge", None),
        ]
        keys = [f"hidden-bridge://{uuid4().hex}/{index}" for index in range(3)]
        graph: Graph | None = None
        try:
            graph = await Graph.open(
                schema=schema,
                graph_store=store,
                embedder=_Embedder(),
                extractor=_SourceExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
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
            entities = await store.execute_read(
                "MATCH (entity) WHERE entity.name IN $names "
                "AND $label IN labels(entity) "
                "RETURN entity.name AS name, entity.id AS id",
                {
                    "names": ["Xray", "Alpha", "Bridge", "Charlie", "Yankee"],
                    "label": label,
                },
            )
            entity_ids = {str(row["name"]): str(row["id"]) for row in entities}
            await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=UUID(entity_ids[left]),
                        entity_b_id=UUID(entity_ids[right]),
                        comparator="test",
                        decided_at=datetime.now(UTC),
                    )
                    for left, right in (("Alpha", "Bridge"), ("Bridge", "Charlie"))
                ],
                graph_store=store,
                schema=schema,
                members=[
                    Entity(id=UUID(entity_ids[name]), label=label, name=name)
                    for name in ("Alpha", "Bridge", "Charlie")
                ],
            )
            await graph.recompute_derived_facts()
            scoped = await explore_relationships(
                store,
                entity_ids["Xray"],
                scope=frozenset(keys[:2]),
                relation_types=["PART_OF"],
                depth=2,
            )

            derived = next(
                edge
                for edge in scoped.edges
                if edge.derived
                and edge.source_id == entity_ids["Xray"]
                and edge.target_id == entity_ids["Yankee"]
            )
            proof_ids = {
                entity_id
                for premise in derived.premises
                for entity_id in (premise.source_id, premise.target_id)
            }
            assert entity_ids["Bridge"] not in proof_ids
            assert entity_ids["Bridge"] not in {node.entity_id for node in scoped.nodes}
            assert [premise.relation_type for premise in derived.premises] == [
                "PART_OF",
                "RESOLVED_AS",
                "PART_OF",
            ]
        finally:
            if graph is not None:
                await graph.close()
            else:
                await store.close()
