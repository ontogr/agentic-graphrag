"""Integration tests for non-destructive entity-match rebuild."""

import asyncio
import importlib.util
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.graph_record import RelationRecord
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.common.data_models.resolved_entity import BlockSource
from agrag.cypher.entities import validate_identifier
from agrag.cypher.match_blocks import MATCH_LOCK_LABEL
from agrag.cypher.resolution_read import fetch_decided_pairs_query
from agrag.cypher.stored_schema import STORED_SCHEMA_ID
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStoreTransaction
from agrag.ingestion._merge_stage import merge_stage
from agrag.ingestion._stage_context import StageContext
from agrag.ingestion.match_blocks import (
    acquire_match_write_lock,
    lift_keep_apart,
    write_keep_apart_blocks,
)
from agrag.ingestion.resolve.resolution import BatchResolution
from agrag.ingestion.resolve.resolver import ResolutionGroup, ResolutionResult
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    deactivate_match_and_rebuild,
    list_match_blocks,
    match_id_for,
    write_matches_and_rebuild,
)
from agrag.loaders.types import ErrorPolicy
from agrag.observability import get_tracer
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store


neo4j_missing = importlib.util.find_spec("neo4j") is None


class _FixedEmbedder(Embedder):
    """Return one stable vector so no resolved-entity embedding is needed."""

    model = "integration-fixed"

    async def dimensions(self) -> int:
        """Return the shared test vector width."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one vector per requested text."""
        return [[1.0] + [0.0] * (FAKE_EMBEDDING_DIMENSIONS - 1) for _ in texts]


def _schema(label: str) -> GraphSchema:
    """Build the schema used by one isolated Neo4j test graph."""
    return GraphSchema(
        name="test",
        version="1",
        entities=[EntityType(label=label, description="test")],
        relations=[
            RelationType(
                label="KNOWS",
                description="test relation",
                patterns=[(label, label)],
            )
        ],
    )


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestMatchRebuildIntegration:
    """Rebuild preserves raw graph records in a real transaction."""

    async def test_preserves_raw_nodes_and_domain_relationships(self) -> None:
        """A fuzzy match creates derived state without replacing raw graph state."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada", properties={"rank": 1})
        second = Entity(
            id=uuid4(), label=label, name="Ada Lovelace", properties={"rank": 2}
        )
        schema = _schema(label)
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await store.upsert_relations(
                [
                    RelationRecord(
                        id=uuid4(),
                        type="KNOWS",
                        start_id=first.id,
                        end_id=second.id,
                        properties={"source": "test"},
                    )
                ]
            )

            rebuild = await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=first.id,
                        entity_b_id=second.id,
                        comparator="FuzzyMatch",
                        score=0.98,
                        decided_at=datetime.now(UTC),
                    )
                ],
                graph_store=store,
                schema=schema,
                members=[first, second],
            )

            rows = await store.execute_read(
                "MATCH (a)-[match:MATCHES]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "MATCH (a)-[:RESOLVED_AS]->(resolved:ResolvedEntity) "
                "MATCH (b)-[:RESOLVED_AS]->(resolved) "
                "OPTIONAL MATCH (a)-[domain:KNOWS]-(b) "
                "RETURN a.id AS first_id, b.id AS second_id, "
                "resolved.id AS resolved_id, "
                "count(domain) AS domain_count",
                {"ids": [str(first.id), str(second.id)]},
            )

            assert len(rows) == 1
            assert {rows[0]["first_id"], rows[0]["second_id"]} == {
                str(first.id),
                str(second.id),
            }
            assert rows[0]["resolved_id"] == str(rebuild.resolved_entities[0].id)
            assert rows[0]["domain_count"] == 1
            raw_rows = await store.execute_read(
                f"MATCH (entity:{label}) WHERE entity.id IN $ids "
                "RETURN entity.id AS id, entity.rank AS rank",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert {(row["id"], row["rank"]) for row in raw_rows} == {
                (str(first.id), 1),
                (str(second.id), 2),
            }
        finally:
            await store.execute_write(
                f"MATCH (node:{label}) DETACH DELETE node",
            )
            await store.execute_write(
                "MATCH (node:ResolvedEntity) "
                "WHERE any(member_id IN node.member_ids "
                "WHERE member_id IN $ids) DETACH DELETE node",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.close()

    async def test_persists_match_provenance_and_clears_unset_values(self) -> None:
        """Match similarity and batch id persist or clear with each decision."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        schema = _schema(label)
        batch_id = uuid4()
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=first.id,
                        entity_b_id=second.id,
                        comparator="FuzzyMatch",
                        similarity=0.91,
                        batch_id=batch_id,
                        decided_at=datetime.now(UTC),
                    )
                ],
                graph_store=store,
                schema=schema,
                members=[first, second],
            )

            rows = await store.execute_read(
                "MATCH ()-[match:MATCHES {id: $match_id}]->() "
                "RETURN match.similarity AS similarity, match.batch_id AS batch_id",
                {"match_id": str(match_id_for(first.id, second.id))},
            )
            assert rows == [{"similarity": 0.91, "batch_id": str(batch_id)}]

            decided = await store.execute_read(
                fetch_decided_pairs_query(),
                {"pairs": [[str(first.id), str(second.id)]], "job_id": None},
            )
            assert {(row["entity_a_id"], row["entity_b_id"]) for row in decided} == {
                (str(first.id), str(second.id)),
            }

            await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=first.id,
                        entity_b_id=second.id,
                        comparator="FuzzyMatch",
                        decided_at=datetime.now(UTC),
                    )
                ],
                graph_store=store,
                schema=schema,
                members=[first, second],
            )
            unset_rows = await store.execute_read(
                "MATCH ()-[match:MATCHES {id: $match_id}]->() "
                "RETURN match.similarity AS similarity, match.batch_id AS batch_id",
                {"match_id": str(match_id_for(first.id, second.id))},
            )
            assert unset_rows == [{"similarity": None, "batch_id": None}]
        finally:
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write(
                "MATCH (node:ResolvedEntity) "
                "WHERE any(member_id IN node.member_ids WHERE member_id IN $ids) "
                "DETACH DELETE node",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.close()

    async def test_reverse_match_writes_are_idempotent(self) -> None:
        """Repeating a match in reverse leaves one canonical edge and cluster."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first, second = sorted(
            (
                Entity(id=uuid4(), label=label, name="Ada"),
                Entity(id=uuid4(), label=label, name="Ada Lovelace"),
            ),
            key=lambda entity: str(entity.id),
        )
        schema = _schema(label)
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            for entity_a_id, entity_b_id in (
                (first.id, second.id),
                (second.id, first.id),
            ):
                await write_matches_and_rebuild(
                    [
                        MatchDecision(
                            entity_a_id=entity_a_id,
                            entity_b_id=entity_b_id,
                            comparator="FuzzyMatch",
                            decided_at=datetime.now(UTC),
                        )
                    ],
                    graph_store=store,
                    schema=schema,
                    members=[first, second],
                )

            rows = await store.execute_read(
                "MATCH (a)-[match:MATCHES]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "RETURN a.id AS first_id, b.id AS second_id, count(match) AS count",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert rows == [
                {
                    "first_id": str(first.id),
                    "second_id": str(second.id),
                    "count": 1,
                }
            ]
        finally:
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write(
                "MATCH (node:ResolvedEntity) "
                "WHERE any(member_id IN node.member_ids "
                "WHERE member_id IN $ids) DETACH DELETE node",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.close()

    async def test_deactivation_splits_a_component_without_deleting_raw_nodes(
        self,
    ) -> None:
        """A correction deactivates one edge and leaves singleton raw nodes intact."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first, second, third = (
            Entity(id=uuid4(), label=label, name="Ada"),
            Entity(id=uuid4(), label=label, name="Ada Lovelace"),
            Entity(id=uuid4(), label=label, name="Lady Lovelace"),
        )
        schema = _schema(label)
        try:
            await store.upsert_nodes(
                label,
                [
                    first.to_node_record(),
                    second.to_node_record(),
                    third.to_node_record(),
                ],
            )
            now = datetime.now(UTC)
            await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=first.id,
                        entity_b_id=second.id,
                        comparator="FuzzyMatch",
                        decided_at=now,
                    ),
                    MatchDecision(
                        entity_a_id=second.id,
                        entity_b_id=third.id,
                        comparator="FuzzyMatch",
                        decided_at=now,
                    ),
                ],
                graph_store=store,
                schema=schema,
                members=[first, second, third],
            )

            result = await deactivate_match_and_rebuild(
                match_id_for(second.id, third.id), graph_store=store, schema=schema
            )

            assert len(result.resolved_entities) == 1
            assert result.resolved_entities[0].member_ids == sorted(
                [first.id, second.id], key=str
            )
            memberships = await store.execute_read(
                "MATCH (third) WHERE third.id = $third_id "
                "OPTIONAL MATCH (third)-[membership:RESOLVED_AS]->() "
                "RETURN count(membership) AS memberships",
                {"third_id": str(third.id)},
            )
            edges = await store.execute_read(
                "MATCH ()-[edge:MATCHES {id: $match_id}]->() "
                "RETURN edge.active AS active",
                {"match_id": str(match_id_for(second.id, third.id))},
            )
            assert memberships == [{"memberships": 0}]
            assert edges == [{"active": False}]
            raw_rows = await store.execute_read(
                f"MATCH (entity:{label}) WHERE entity.id IN $ids "
                "RETURN count(entity) AS count",
                {"ids": [str(first.id), str(second.id), str(third.id)]},
            )
            assert raw_rows == [{"count": 3}]
        finally:
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write(
                "MATCH (node:ResolvedEntity) "
                "WHERE any(member_id IN node.member_ids WHERE member_id IN $ids) "
                "DETACH DELETE node",
                {"ids": [str(first.id), str(second.id), str(third.id)]},
            )
            await store.close()

    async def test_undone_match_stays_undone_when_the_pair_is_decided_again(
        self,
    ) -> None:
        """A user block stops a later decision from restoring the match."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        schema = _schema(label)
        decision = MatchDecision(
            entity_a_id=first.id,
            entity_b_id=second.id,
            comparator="FuzzyMatch",
            decided_at=datetime.now(UTC),
        )
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await write_matches_and_rebuild(
                [decision], graph_store=store, schema=schema, members=[first, second]
            )
            await deactivate_match_and_rebuild(
                match_id_for(first.id, second.id),
                graph_store=store,
                schema=schema,
                block_source=BlockSource.USER,
            )

            rebuild = await write_matches_and_rebuild(
                [decision], graph_store=store, schema=schema, members=[first, second]
            )

            assert len(rebuild.refused_decisions) == 1
            edges = await store.execute_read(
                "MATCH (a)-[edge:MATCHES]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids RETURN edge.active AS active",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert edges == [{"active": False}]
            blocks = await store.execute_read(
                "MATCH (a)-[block:KEEP_APART]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids RETURN block.source AS source",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert blocks == [{"source": "user"}]
        finally:
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write(
                "MATCH (a)-[block:KEEP_APART]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids DELETE block",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.execute_write(
                "MATCH (node:ResolvedEntity) "
                "WHERE any(member_id IN node.member_ids WHERE member_id IN $ids) "
                "DETACH DELETE node",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.close()

    async def test_allow_match_waits_for_an_in_flight_match_write(self) -> None:
        """Lifting a block waits until a match write holding the lock commits."""
        store = build_test_store()
        await store.connect()
        await store.register_labels([MATCH_LOCK_LABEL])
        await store.setup_constraints()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        locked = asyncio.Event()
        release = asyncio.Event()

        async def hold_match_lock(transaction: GraphStoreTransaction) -> None:
            await acquire_match_write_lock(transaction)
            locked.set()
            await release.wait()

        async def block(transaction: GraphStoreTransaction) -> None:
            await write_keep_apart_blocks(
                transaction,
                [(first.id, second.id)],
                block_source=BlockSource.USER,
                pending_job_id=None,
            )

        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await store.run_in_transaction(block)
            holder = asyncio.create_task(store.run_in_transaction(hold_match_lock))
            await locked.wait()
            lift = asyncio.create_task(lift_keep_apart(store, first.id, second.id))

            done, _ = await asyncio.wait({lift}, timeout=1.0)
            assert done == set()

            release.set()
            assert await lift is True
            await holder
        finally:
            release.set()
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write(
                "MATCH (a)-[block:KEEP_APART]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids DELETE block",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.close()

    async def test_allow_match_lifts_the_block_for_later_matches(self) -> None:
        """Removing the block lets a later decision restore the match."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        schema = _schema(label)
        decision = MatchDecision(
            entity_a_id=first.id,
            entity_b_id=second.id,
            comparator="FuzzyMatch",
            decided_at=datetime.now(UTC),
        )
        try:
            await store.upsert_nodes(
                label, [first.to_node_record(), second.to_node_record()]
            )
            await write_matches_and_rebuild(
                [decision], graph_store=store, schema=schema, members=[first, second]
            )
            await deactivate_match_and_rebuild(
                match_id_for(first.id, second.id),
                graph_store=store,
                schema=schema,
                block_source=BlockSource.USER,
            )
            assert await lift_keep_apart(store, first.id, second.id) is True

            rebuild = await write_matches_and_rebuild(
                [decision], graph_store=store, schema=schema, members=[first, second]
            )

            assert rebuild.refused_decisions == []
            edges = await store.execute_read(
                "MATCH (a)-[edge:MATCHES]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids RETURN edge.active AS active",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert edges == [{"active": True}]
        finally:
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write(
                "MATCH (a)-[block:KEEP_APART]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids DELETE block",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.execute_write(
                "MATCH (node:ResolvedEntity) "
                "WHERE any(member_id IN node.member_ids WHERE member_id IN $ids) "
                "DETACH DELETE node",
                {"ids": [str(first.id), str(second.id)]},
            )
            await store.close()

    async def test_concurrent_decisions_never_join_a_blocked_pair(self) -> None:
        """Two decisions that are admissible alone cannot join a blocked pair.

        Each round blocks X from Y, then races X to Z against Z to Y. Either one
        alone keeps X and Y apart, but both together would join them. Only one
        may be written, whichever transaction runs first.
        """
        store = build_test_store()
        await store.connect()
        await store.register_labels([MATCH_LOCK_LABEL])
        await store.setup_constraints()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        all_ids: list[str] = []
        try:
            await store.execute_write(
                "MERGE (node:StoredSchema {id: $id})",
                {"id": str(STORED_SCHEMA_ID)},
            )
            for _ in range(5):
                suffix = "".join(char for char in uuid4().hex if char.isalpha())
                first_entity = Entity(id=uuid4(), label=label, name=f"Race X {suffix}")
                second_entity = Entity(id=uuid4(), label=label, name=f"Race Y {suffix}")
                third_entity = Entity(id=uuid4(), label=label, name=f"Race Z {suffix}")
                ids = [
                    str(first_entity.id),
                    str(second_entity.id),
                    str(third_entity.id),
                ]
                all_ids.extend(ids)
                await store.upsert_nodes(
                    label,
                    [
                        first_entity.to_node_record(),
                        second_entity.to_node_record(),
                        third_entity.to_node_record(),
                    ],
                )

                async def block(txn, x_id=first_entity.id, y_id=second_entity.id):  # noqa: ANN001
                    await write_keep_apart_blocks(
                        txn,
                        [(x_id, y_id)],
                        block_source=BlockSource.USER,
                        pending_job_id=None,
                    )

                await store.run_in_transaction(block)
                now = datetime.now(UTC)
                await asyncio.gather(
                    write_matches_and_rebuild(
                        [
                            MatchDecision(
                                entity_a_id=first_entity.id,
                                entity_b_id=third_entity.id,
                                comparator="FuzzyMatch",
                                decided_at=now,
                            )
                        ],
                        graph_store=store,
                        schema=schema,
                        members=[first_entity, third_entity],
                    ),
                    write_matches_and_rebuild(
                        [
                            MatchDecision(
                                entity_a_id=third_entity.id,
                                entity_b_id=second_entity.id,
                                comparator="FuzzyMatch",
                                decided_at=now,
                            )
                        ],
                        graph_store=store,
                        schema=schema,
                        members=[third_entity, second_entity],
                    ),
                )

                rows = await store.execute_read(
                    "MATCH (a)-[edge:MATCHES]->(b) "
                    "WHERE a.id IN $ids AND b.id IN $ids AND edge.active "
                    "RETURN count(edge) AS active",
                    {"ids": ids},
                )
                assert rows == [{"active": 1}]
        finally:
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write(
                "MATCH (node:ResolvedEntity) "
                "WHERE any(member_id IN node.member_ids WHERE member_id IN $ids) "
                "DETACH DELETE node",
                {"ids": all_ids},
            )
            await store.close()

    async def test_decision_that_joins_a_blocked_pair_is_refused_in_the_same_call(
        self,
    ) -> None:
        """A chain cannot join two entities that a block keeps apart."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        first = Entity(id=uuid4(), label=label, name="Ada")
        second = Entity(id=uuid4(), label=label, name="Ada Lovelace")
        third = Entity(id=uuid4(), label=label, name="Lady Lovelace")
        schema = _schema(label)
        now = datetime.now(UTC)
        try:
            await store.upsert_nodes(
                label,
                [
                    first.to_node_record(),
                    second.to_node_record(),
                    third.to_node_record(),
                ],
            )

            async def block(txn):  # noqa: ANN001
                await write_keep_apart_blocks(
                    txn,
                    [(first.id, third.id)],
                    block_source=BlockSource.USER,
                    pending_job_id=None,
                )

            await store.run_in_transaction(block)
            rebuild = await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=first.id,
                        entity_b_id=second.id,
                        comparator="FuzzyMatch",
                        decided_at=now,
                    ),
                    MatchDecision(
                        entity_a_id=second.id,
                        entity_b_id=third.id,
                        comparator="FuzzyMatch",
                        decided_at=now,
                    ),
                ],
                graph_store=store,
                schema=schema,
                members=[first, second, third],
            )

            assert len(rebuild.refused_decisions) == 1
            assert rebuild.refused_decisions[0].entity_b_id == third.id
            rows = await store.execute_read(
                "MATCH (a)-[edge:MATCHES]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids RETURN edge.active AS active",
                {
                    "ids": [
                        str(first.id),
                        str(second.id),
                        str(third.id),
                    ]
                },
            )
            assert rows == [{"active": True}]
        finally:
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write(
                "MATCH (a)-[block:KEEP_APART]->(b) "
                "WHERE a.id IN $ids AND b.id IN $ids DELETE block",
                {
                    "ids": [
                        str(first.id),
                        str(second.id),
                        str(third.id),
                    ]
                },
            )
            await store.execute_write(
                "MATCH (node:ResolvedEntity) "
                "WHERE any(member_id IN node.member_ids WHERE member_id IN $ids) "
                "DETACH DELETE node",
                {
                    "ids": [
                        str(first.id),
                        str(second.id),
                        str(third.id),
                    ]
                },
            )
            await store.close()


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestMergeStageRejections:
    """The merge stage stores rejections even without an accepted match."""

    async def test_rejection_is_blocked_when_no_match_is_accepted(
        self, tmp_path: Path
    ) -> None:
        """Only rejections in a batch still leave a model keep apart block."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        mentions = [
            ExtractedEntity(
                chunk_id=uuid4(),
                label=label,
                text="Zephyr Alpha",
                char_start=0,
                char_end=12,
            ),
            ExtractedEntity(
                chunk_id=uuid4(),
                label=label,
                text="Zephyr Beta",
                char_start=0,
                char_end=11,
            ),
        ]
        groups = [
            ResolutionGroup(entity_indices=[0]),
            ResolutionGroup(entity_indices=[1]),
        ]
        batch = BatchResolution(
            exact_matches={},
            groups=groups,
            result=ResolutionResult(groups=groups, matches=[], no_match_pairs=[(0, 1)]),
        )
        stage_context = StageContext(
            graph_store=store,
            embedder=_FixedEmbedder(),
            error_policy=ErrorPolicy.RAISE,
            tracer=get_tracer(None),
            job_id=None,
            deferred=None,
        )
        try:
            outcome = await merge_stage(
                mentions,
                [],
                batch,
                stage_context,
                graph_schema=schema,
                rebuilt_components=None,
            )
            blocks = await list_match_blocks(store)
            expected = frozenset(
                (outcome.mention_to_entity[0], outcome.mention_to_entity[1])
            )
            pairs = {
                frozenset((block.entity_a_id, block.entity_b_id)) for block in blocks
            }
            assert expected in pairs
            assert {block.source for block in blocks} == {BlockSource.MODEL}
            record = {
                "block_count": len(blocks),
                "model_block_found": expected in pairs,
            }
            (tmp_path / "merge-rejections.json").write_text(json.dumps(record))
        finally:
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write("MATCH (block:KEEP_APART) DELETE block")
            await store.execute_write("MATCH (node:ResolvedEntity) DETACH DELETE node")
            await store.close()
