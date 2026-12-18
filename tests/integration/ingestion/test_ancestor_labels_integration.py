"""Check which labels a merged entity has and which lookups return it."""

import importlib.util
from uuid import uuid4

import pytest

from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.cypher.entities import fetch_all_by_label_query
from agrag.ingestion.merge import apply_merge, compute_merge
from tests.integration._backend import build_test_store


neo4j_missing = importlib.util.find_spec("neo4j") is None


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestApplyMergeAncestorLabelsIntegration:
    """A child-type survivor is stored under its parent label too."""

    @pytest.mark.parametrize("label", ["Vendor", "Ghost"])
    async def test_only_the_leaf_label_resolves_the_survivor(self, label: str) -> None:
        """A Vendor inherits Organization. An undeclared Ghost has no parent."""
        store = build_test_store()
        await store.connect()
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
        mention = ExtractedEntity(
            chunk_id=uuid4(), label=label, text="Acme", char_start=0, char_end=4
        )
        plan = await compute_merge(
            existing_entities=[], mentions=[mention], schema=schema
        )
        survivor_id = str(plan.survivor.id)
        try:
            await apply_merge(plan, graph_store=store, schema=schema)

            stored = await store.execute_read(
                "MATCH (n {id: $id}) RETURN labels(n) AS labels",
                {"id": survivor_id},
            )
            assert len(stored) == 1
            labels = stored[0]["labels"]
            assert label in labels
            assert ("Organization" in labels) == (label == "Vendor")

            for lookup in (label, "Organization"):
                rows = await store.execute_read(
                    fetch_all_by_label_query(lookup),
                    {"skip": 0, "limit": 100},
                )
                assert [row["n"]["id"] for row in rows] == (
                    [survivor_id] if lookup == label else []
                )
        finally:
            await store.execute_write(
                "MATCH (n {id: $id}) DETACH DELETE n", {"id": survivor_id}
            )
            await store.execute_write(
                "MATCH (a:_MergeAlias) WHERE a.entity_id = $id DELETE a",
                {"id": survivor_id},
            )
            await store.close()
