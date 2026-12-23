"""Relate integration coverage for deletion of a matched bridge entity."""

import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from agrag.common.data_models.derived_facts import DerivedFactsSettings
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_record import NodeRecord, RelationRecord
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.common.data_models.structure import DOCUMENT_ACTIVATION_LABEL
from agrag.cypher.entities import NODE_IDENTITY_LABEL
from agrag.ingestion._derived_facts import recompute_derived_facts
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    prune_orphaned_entities,
    rebuild_resolved_entities,
    write_matches_and_rebuild,
)
from agrag.schema.stored import NO_SCHEMA_FINGERPRINT, write_stored_schema
from tests.integration._backend import build_test_store, selected_backend


relate_missing = importlib.util.find_spec("relate") is None


@pytest.mark.skipif(relate_missing, reason="relate package is not installed")
async def test_deleting_bridge_rebuilds_only_still_connected_components(
    tmp_path: Path,
) -> None:
    """Deleting B separates A and C and removes the former combined entity."""
    if selected_backend() != "relate":
        pytest.skip("requires the Relate backend")

    store = build_test_store()
    await store.connect()
    label = f"Person_{uuid4().hex[:8]}"
    entities = {
        name: Entity(id=uuid4(), label=label, name=name)
        for name in ("A", "B", "C", "X", "Y")
    }
    schema = GraphSchema(
        name="test",
        version="1",
        entities=[EntityType(label=label, description="test")],
        relations=[
            RelationType(
                label="SUPERSEDES",
                description="Supersedes another item",
                patterns=[(label, label)],
            )
        ],
    )
    chunks = {name: uuid4() for name in ("A", "C")}
    document_ids = {name: uuid4() for name in chunks}
    try:
        await store.upsert_nodes(
            label, [entity.to_node_record() for entity in entities.values()]
        )
        await store.upsert_nodes(
            "Chunk",
            [
                NodeRecord(
                    id=chunk_id,
                    labels=[NODE_IDENTITY_LABEL, "Chunk"],
                    properties={},
                )
                for chunk_id in chunks.values()
            ],
        )
        await store.upsert_nodes(
            "Document",
            [
                NodeRecord(
                    id=document_id,
                    labels=[NODE_IDENTITY_LABEL, "Document"],
                    properties={},
                )
                for document_id in document_ids.values()
            ],
        )
        await write_stored_schema(
            store, schema, expected_fingerprint=NO_SCHEMA_FINGERPRINT
        )
        activation_id = uuid4()
        await store.upsert_nodes(
            DOCUMENT_ACTIVATION_LABEL,
            [
                NodeRecord(
                    id=activation_id,
                    labels=[NODE_IDENTITY_LABEL, DOCUMENT_ACTIVATION_LABEL],
                    properties={"activated_at": datetime.now(UTC).isoformat()},
                )
            ],
        )
        await store.execute_write(
            "UNWIND $records AS row "
            "MATCH (document:Document {id: row.document_id}), "
            "(chunk:Chunk {id: row.chunk_id}), "
            "(entity {id: row.entity_id}) "
            "CREATE (document)-[:HAS_PART]->(chunk) "
            "CREATE (chunk)-[:MENTIONED_IN]->(entity)",
            {
                "records": [
                    {
                        "document_id": str(document_ids[name]),
                        "chunk_id": str(chunks[name]),
                        "entity_id": str(entities[name].id),
                    }
                    for name in chunks
                ]
            },
        )
        decisions = [
            MatchDecision(
                entity_a_id=entities[left].id,
                entity_b_id=entities[right].id,
                comparator="test",
                decided_at=datetime.now(UTC),
            )
            for left, right in (("A", "B"), ("B", "C"))
        ]
        initial = await write_matches_and_rebuild(
            decisions,
            graph_store=store,
            schema=schema,
            members=list(entities.values()),
        )
        assert len(initial.resolved_entities) == 1
        former_resolved_id = initial.resolved_entities[0].id
        rules_path = tmp_path / "rules.yaml"
        rules_path.write_text(
            "rules:\n  - id: supersession_head\n    kind: supersession\n"
            "    relation: SUPERSEDES\n",
            encoding="utf-8",
        )
        await store.register_relation_types(["SUPERSEDES"])
        await store.upsert_relations(
            [
                RelationRecord(
                    id=uuid4(),
                    type="SUPERSEDES",
                    start_id=entities[source].id,
                    end_id=entities[target].id,
                    properties={"source_chunk_ids": [str(chunks[chunk_name])]},
                )
                for source, target, chunk_name in (("X", "A", "A"), ("C", "Y", "C"))
            ]
        )
        settings = DerivedFactsSettings(rules_file=rules_path)
        await recompute_derived_facts(store, settings, activation_id=str(activation_id))
        false_successor = await store.execute_read(
            "MATCH (source:_Node {id: $source_id})-"
            "[edge:SUPERSEDED_BY {derived: true}]->"
            "(target:_Node {id: $target_id}) RETURN edge.id AS id",
            {
                "source_id": str(entities["Y"].id),
                "target_id": str(entities["X"].id),
            },
        )
        assert len(false_successor) == 1

        result = await prune_orphaned_entities([entities["B"].id], graph_store=store)
        rebuilt = await rebuild_resolved_entities(
            result.seed_ids, graph_store=store, schema=schema
        )
        await recompute_derived_facts(store, settings, activation_id=str(activation_id))

        assert result.removed_entity_ids == [entities["B"].id]
        assert not any(item.resolved_entities for item in rebuilt)
        match_rows = await store.execute_read(
            "MATCH (a)-[match:MATCHES {active: true}]->(b) "
            "WHERE a.id IN $ids AND b.id IN $ids "
            "RETURN a.id AS source_id, b.id AS target_id",
            {"ids": [str(entities["A"].id), str(entities["C"].id)]},
        )
        assert match_rows == []
        derived_rows = await store.execute_read(
            "MATCH (entity)-[:RESOLVED_AS]->(resolved:ResolvedEntity) "
            "WHERE entity.id IN $ids RETURN entity.id AS entity_id, "
            "resolved.id AS resolved_id",
            {"ids": [str(entities["A"].id), str(entities["C"].id)]},
        )
        assert derived_rows == []
        stale_rows = await store.execute_read(
            "MATCH (resolved:ResolvedEntity {id: $id}) RETURN resolved.id AS id",
            {"id": str(former_resolved_id)},
        )
        assert stale_rows == []
        remaining_successor = await store.execute_read(
            "MATCH (source:_Node {id: $source_id})-"
            "[edge:SUPERSEDED_BY {derived: true}]->"
            "(target:_Node {id: $target_id}) RETURN edge.id AS id",
            {
                "source_id": str(entities["Y"].id),
                "target_id": str(entities["X"].id),
            },
        )
        assert remaining_successor == []
    finally:
        await store.close()
