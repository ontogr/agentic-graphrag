"""Check that pagination preserves parallel edges and their evidence weights."""

import importlib.util
from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest

from agrag.common.data_models.graph_record import NodeRecord, RelationRecord
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.cypher.entities import validate_identifier
from agrag.ingestion.community import fetch_relation_edges
from tests.integration._backend import build_test_store


neo4j_missing = importlib.util.find_spec("neo4j") is None


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestFetchRelationEdgesPaginationIntegration:
    """``fetch_relation_edges`` paginates correctly."""

    @pytest.fixture(autouse=True)
    async def setup_store(self) -> AsyncGenerator[None, None]:
        """Set up a fresh store with a unique entity label."""
        self.store = build_test_store()
        await self.store.connect()
        self.entity_label = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        self.schema = GraphSchema(
            name="test",
            version="1",
            entities=[EntityType(label=self.entity_label, description="test entity")],
            relations=[
                RelationType(
                    label="KNOWS",
                    description="test relation",
                    patterns=[(self.entity_label, self.entity_label)],
                ),
                RelationType(
                    label="WORKS_WITH",
                    description="test relation",
                    patterns=[(self.entity_label, self.entity_label)],
                ),
            ],
        )
        yield
        await self.store.execute_write(f"MATCH (n:{self.entity_label}) DETACH DELETE n")
        await self.store.close()

    async def test_paginates_parallel_edges_across_type_and_id_boundaries(self) -> None:
        """Return every parallel edge exactly once across one-edge pages."""
        source_id, target_id = uuid4(), uuid4()
        relations = [
            RelationRecord(
                id=uuid4(),
                type=kind,
                start_id=source_id,
                end_id=target_id,
                properties={"source_chunk_ids": [str(uuid4()) for _ in range(count)]},
            )
            for kind, count in (("KNOWS", 0), ("KNOWS", 2), ("WORKS_WITH", 1))
        ]
        await self.store.upsert_nodes(
            self.entity_label,
            [
                NodeRecord(id=node_id, labels=[self.entity_label], properties={})
                for node_id in (source_id, target_id)
            ],
        )
        await self.store.upsert_relations(relations)

        edges = await fetch_relation_edges(self.store, schema=self.schema, page_size=1)

        assert sorted(edges) == [
            (str(source_id), str(target_id), 0.0, "KNOWS"),
            (str(source_id), str(target_id), 1.0, "WORKS_WITH"),
            (str(source_id), str(target_id), 2.0, "KNOWS"),
        ]
