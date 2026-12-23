"""Integration tests for merge mechanics against a real Neo4j instance.

Run against the Docker Compose Neo4j instance from
``docker/docker-compose.ci.yml`` (``make dev-services-up``). The ``skipif``
only guards the missing extra; with the extra installed the tests expect a
reachable Neo4j at the default ``NEO4J_URI``.
"""

import importlib.util
from uuid import uuid4

import pytest

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_record import RelationRecord
from agrag.cypher.cutover_job_write import fold_pending_relations_query
from agrag.cypher.entities import validate_identifier
from tests.integration._backend import build_test_store


neo4j_missing = importlib.util.find_spec("neo4j") is None


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestRelationProvenanceIntegration:
    """Relation confidence and extractors are kept across repeated upserts."""

    @staticmethod
    async def test_keeps_the_largest_confidence_and_unions_extractors() -> None:
        """Repeated writes keep the highest confidence and both extractor names."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Thing_{uuid4().hex[:8]}")
        rel_type = validate_identifier(f"LINKS_{uuid4().hex[:8]}")
        alpha = Entity(id=uuid4(), label=label, name="Alpha")
        beta = Entity(id=uuid4(), label=label, name="Beta")
        relation_id = uuid4()

        def _record(properties: dict[str, object]) -> RelationRecord:
            return RelationRecord(
                id=relation_id,
                type=rel_type,
                start_id=alpha.id,
                end_id=beta.id,
                properties=properties,
            )

        async def _read_edge() -> dict[str, object]:
            [row] = await store.execute_read(
                f"MATCH ()-[r:{rel_type} {{id: $id}}]->() "
                "RETURN r.confidence AS confidence, r.extractors AS extractors",
                {"id": str(relation_id)},
            )
            return row

        try:
            await store.upsert_nodes(
                label, [alpha.to_node_record(), beta.to_node_record()]
            )
            await store.upsert_relations(
                [_record({"confidence": 0.6, "extractors": ["gliner"]})]
            )
            await store.upsert_relations(
                [_record({"confidence": 0.4, "extractors": ["llm"]})]
            )

            edge = await _read_edge()
            assert edge["confidence"] == 0.6
            assert edge["extractors"] == ["gliner", "llm"]

            await store.upsert_relations([_record({"extractors": ["gliner"]})])

            edge = await _read_edge()
            assert edge["confidence"] == 0.6
            assert sorted(edge["extractors"]) == ["gliner", "llm"]
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    @staticmethod
    async def test_folding_a_pending_edge_keeps_the_best_provenance() -> None:
        """A job's new edge folds into the committed one without losing either side."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Thing_{uuid4().hex[:8]}")
        rel_type = validate_identifier(f"LINKS_{uuid4().hex[:8]}")
        committed_id, pending_id, job_id = str(uuid4()), str(uuid4()), str(uuid4())
        chunk_a, chunk_b = str(uuid4()), str(uuid4())
        old_a = f"{chunk_a} Mara Voss signed the lease in March."
        kept_b = f"{chunk_b} Tomas Reyes kept the spare key."
        new_a = f"{chunk_a} Mara Voss renewed the lease in June."

        async def _stored_values() -> list[object]:
            nodes = await store.execute_read(
                f"MATCH (n:{label}) RETURN properties(n) AS properties"
            )
            edges = await store.execute_read(
                f"MATCH ()-[r:{rel_type}]->() RETURN properties(r) AS properties"
            )
            return [
                value
                for row in [*nodes, *edges]
                for value in row["properties"].values()
            ]

        def _holds(values: list[object], needle: str) -> bool:
            return any(
                isinstance(item, str) and needle in item
                for value in values
                for item in (value if isinstance(value, list) else [value])
            )

        try:
            await store.execute_write(
                f"CREATE (a:_Node:{label} {{id: $a}}), (b:_Node:{label} {{id: $b}}), "
                f"(a)-[:{rel_type} {{id: $committed, confidence: 0.4, "
                "extractors: ['gliner'], quotes: $committed_quotes}]->(b), "
                f"(a)-[:{rel_type} {{id: $pending, _pending_job_id: $job, "
                "_canonical_id: $committed, confidence: 0.7, "
                "extractors: ['llm'], quotes: $pending_quotes}]->(b)",
                {
                    "a": str(uuid4()),
                    "b": str(uuid4()),
                    "committed": committed_id,
                    "pending": pending_id,
                    "job": job_id,
                    "committed_quotes": [old_a, kept_b],
                    "pending_quotes": [new_a],
                },
            )
            # The old wording must be stored before the fold, or the check is vacuous.
            assert _holds(await _stored_values(), "signed the lease in March")

            await store.execute_write(
                fold_pending_relations_query(rel_type), {"job_id": job_id}
            )

            rows = await store.execute_read(
                f"MATCH ()-[r:{rel_type}]->() "
                "RETURN r.id AS id, r.confidence AS confidence, "
                "r.extractors AS extractors, r.quotes AS quotes"
            )
            assert [row["id"] for row in rows] == [committed_id]
            assert rows[0]["confidence"] == 0.7
            assert sorted(rows[0]["extractors"]) == ["gliner", "llm"]
            assert sorted(rows[0]["quotes"]) == sorted([new_a, kept_b])
            assert not _holds(await _stored_values(), "signed the lease in March")
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()
