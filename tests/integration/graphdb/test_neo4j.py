"""Integration tests for the Neo4j graph-store backend.

Each case runs against a throwaway Neo4j Community container with fresh data.
The ``skipif`` only guards the missing extra; with the extra installed the tests
expect Docker to be available to start that container.
"""

import asyncio
import contextlib
import importlib.util
import time
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr

from agrag.common.data_models.graph_record import (
    DeferredWrites,
    NodeRecord,
    RelationRecord,
)
from agrag.common.data_models.vector_record import Distance
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import (
    MERGE_ALIAS_LABEL,
    NODE_IDENTITY_LABEL,
    validate_identifier,
)
from agrag.cypher.schema import (
    node_id_constraint_name,
    node_id_constraint_query,
    vector_index_name,
    vector_index_query,
)
from agrag.embedding.errors import EmbeddingDimensionMismatchError
from agrag.graphdb.base import GraphStoreTransaction
from agrag.graphdb.errors import GraphStoreConstraintViolationError
from agrag.graphdb.neo4j import Neo4jGraphStore
from tests.integration._backend import build_test_store
from tests.integration._cutover_job import create_live_job
from tests.integration._isolation import require_neo4j_settings
from tests.integration._schema_cleanup import drop_schema_for
from tests.integration._vector_hit import assert_is_usable_vector_hit


pytestmark = pytest.mark.neo4j_only


neo4j_missing = importlib.util.find_spec("neo4j") is None

DIM = 4


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestNeo4jGraphStoreIntegration:
    """End-to-end behavior against a real Neo4j instance."""

    async def test_opposite_order_updates_retry_and_preserve_both_increments(
        self,
    ) -> None:
        """Managed retries preserve both writes after opposite-order locking."""
        store = build_test_store()
        await store.connect()
        tag, first_id, second_id = uuid4().hex, str(uuid4()), str(uuid4())
        first_write_count = 0
        both_first_writes_done = asyncio.Event()
        try:
            await store.execute_write(
                f"CREATE (:{NODE_IDENTITY_LABEL} {{id: $first, probe: $tag, n: 0}}), "
                f"(:{NODE_IDENTITY_LABEL} {{id: $second, probe: $tag, n: 0}})",
                {"first": first_id, "second": second_id, "tag": tag},
            )

            def make_work(first: str, second: str) -> Any:
                attempts = 0

                async def work(txn: GraphStoreTransaction) -> str:
                    nonlocal attempts, first_write_count
                    attempts += 1
                    for index, node_id in enumerate((first, second)):
                        await txn.execute_write(
                            f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: $id}}) "
                            "SET n.n = n.n + 1",
                            {"id": node_id},
                        )
                        if attempts == 1 and index == 0:
                            first_write_count += 1
                            if first_write_count == 2:
                                both_first_writes_done.set()
                            await both_first_writes_done.wait()
                    return first

                return work

            results = await asyncio.wait_for(
                asyncio.gather(
                    store.run_in_transaction(make_work(first_id, second_id)),
                    store.run_in_transaction(make_work(second_id, first_id)),
                ),
                timeout=20,
            )
            assert sorted(results) == sorted([first_id, second_id])
            rows = await store.execute_read(
                f"MATCH (n:{NODE_IDENTITY_LABEL} {{probe: $tag}}) RETURN n.n AS n",
                {"tag": tag},
            )
            assert sorted(row["n"] for row in rows) == [2, 2]
        finally:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    store.execute_write(
                        f"MATCH (n:{NODE_IDENTITY_LABEL} {{probe: $tag}}) "
                        "DETACH DELETE n",
                        {"tag": tag},
                    ),
                    timeout=5,
                )
            await store.close()

    async def test_run_in_transaction_returns_result_and_rolls_back_on_error(
        self,
    ) -> None:
        """Managed work returns its value and rolls back when it raises."""
        store = build_test_store()
        await store.connect()
        tag, node_id = uuid4().hex, str(uuid4())
        try:
            await store.execute_write(
                f"CREATE (:{NODE_IDENTITY_LABEL} {{id: $id, probe: $tag, n: 0}})",
                {"id": node_id, "tag": tag},
            )

            async def read_value(txn: GraphStoreTransaction) -> int:
                rows = await txn.execute_read(
                    f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: $id}}) RETURN n.n AS n",
                    {"id": node_id},
                )
                return rows[0]["n"]

            assert await store.run_in_transaction(read_value) == 0

            async def fail_after_write(txn: GraphStoreTransaction) -> None:
                await txn.execute_write(
                    f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: $id}}) SET n.n = 1",
                    {"id": node_id},
                )
                raise RuntimeError("abort transaction")

            with pytest.raises(RuntimeError, match="abort transaction"):
                await store.run_in_transaction(fail_after_write)

            rows = await store.execute_read(
                f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: $id}}) RETURN n.n AS n",
                {"id": node_id},
            )
            assert rows == [{"n": 0}]
        finally:
            try:
                await store.execute_write(
                    f"MATCH (n:{NODE_IDENTITY_LABEL} {{probe: $tag}}) DETACH DELETE n",
                    {"tag": tag},
                )
            finally:
                await store.close()

    @pytest.mark.xdist_group(name="neo4j_schema")
    async def test_node_upsert_and_vector_search_round_trip(self) -> None:
        """Writes nodes, indexes them, and dense-searches them back."""
        store = build_test_store()
        await store.connect()
        # A unique label per run keeps this test isolated from other runs
        # sharing the same long-lived local Neo4j instance.
        label = validate_identifier(f"Chunk_{uuid4().hex[:8]}")
        try:
            first_id = uuid4()
            await store.upsert_nodes(
                label,
                [
                    NodeRecord(
                        id=first_id,
                        labels=[label],
                        properties={
                            "text": "sepsis protocol",
                            "embedding": [1.0, 0, 0, 0],
                        },
                    ),
                    NodeRecord(
                        id=uuid4(),
                        labels=[label],
                        properties={"text": "flu guide", "embedding": [0, 1.0, 0, 0]},
                    ),
                ],
            )
            await store.setup_constraints()
            await store.ensure_vector_index(
                label=label,
                vector_property="embedding",
                dimensions=DIM,
                distance=Distance.COSINE,
            )
            hits = await self._search_with_retry(store, label, [1.0, 0, 0, 0])
            assert len(hits) >= 1
            assert_is_usable_vector_hit(
                hits[0], expected_id=first_id, expected_text="sepsis protocol"
            )
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_concurrent_vector_index_provisioning_is_idempotent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A provisioner succeeds when another transaction creates the same index."""
        from neo4j.exceptions import ClientError  # noqa: PLC0415

        label = validate_identifier(f"VectorRace_{uuid4().hex[:8]}")
        index_name = vector_index_name(label, "embedding")
        query = vector_index_query(label, "embedding", DIM, Distance.COSINE)
        first = build_test_store()
        second = build_test_store()
        original_execute_write = second.execute_write
        equivalent_errors: list[ClientError] = []
        query_started = asyncio.Event()

        async def execute_write(
            query: str, parameters: Mapping[str, Any] | None = None
        ) -> list[dict[str, Any]]:
            query_started.set()
            try:
                return await original_execute_write(query, parameters)
            except ClientError as exc:
                equivalent_errors.append(exc)
                raise

        monkeypatch.setattr(second, "execute_write", execute_write)
        committed = False
        try:
            await asyncio.gather(first.connect(), second.connect())
            async with first.session() as session:
                transaction = await session.begin_transaction()
                try:
                    result = await transaction.run(query)
                    await result.consume()
                    provision = asyncio.create_task(
                        second.ensure_vector_index(
                            label=label,
                            vector_property="embedding",
                            dimensions=DIM,
                            distance=Distance.COSINE,
                        )
                    )
                    await asyncio.wait_for(query_started.wait(), timeout=0.5)
                    with pytest.raises(TimeoutError):
                        await asyncio.wait_for(asyncio.shield(provision), timeout=0.5)
                    await transaction.commit()
                    committed = True
                    await provision
                    assert [exc.code for exc in equivalent_errors] == [
                        "Neo.ClientError.Schema.EquivalentSchemaRuleAlreadyExists"
                    ]
                except BaseException:
                    if not committed:
                        with contextlib.suppress(Exception):
                            await transaction.rollback()
                    raise
            rows = await first.execute_read(
                "SHOW INDEXES YIELD name WHERE name = $name RETURN name",
                {"name": index_name},
            )
            assert rows == [{"name": index_name}]
        finally:
            try:
                await first.execute_write(f"DROP INDEX {index_name} IF EXISTS")
            finally:
                await asyncio.gather(first.close(), second.close())

    async def test_vector_index_with_other_dimension_raises(self) -> None:
        """An index kept at another dimension raises instead of passing silently."""
        label = validate_identifier(f"VectorDim_{uuid4().hex[:8]}")
        store = build_test_store()
        await store.connect()
        try:
            await store.ensure_vector_index(
                label=label,
                vector_property="embedding",
                dimensions=DIM,
                distance=Distance.COSINE,
            )

            with pytest.raises(EmbeddingDimensionMismatchError) as exc_info:
                await store.ensure_vector_index(
                    label=label,
                    vector_property="embedding",
                    dimensions=DIM + 1,
                    distance=Distance.COSINE,
                )

            assert (exc_info.value.expected, exc_info.value.actual) == (DIM, DIM + 1)
        finally:
            try:
                await drop_schema_for(store, label)
            finally:
                await store.close()

    @pytest.mark.xdist_group(name="neo4j_schema")
    async def test_schema_cleanup_ignores_constraint_backing_indexes(self) -> None:
        """Schema cleanup preserves the constraint-owned index drop path."""
        label = validate_identifier(f"Cleanup_{uuid4().hex[:8]}")
        constraint_name = f"{label}_unique"
        index_name = vector_index_name(label, "embedding")
        store = build_test_store()
        await store.connect()
        try:
            # Other workers recreate standard id constraints during schema setup.
            await store.execute_write(
                f"CREATE CONSTRAINT {constraint_name} FOR (n:{label}) "
                "REQUIRE n.cleanup_key IS UNIQUE"
            )
            await store.execute_write(
                vector_index_query(label, "embedding", DIM, Distance.COSINE)
            )

            await drop_schema_for(store, label)

            constraints = await store.execute_read(
                "SHOW CONSTRAINTS YIELD name WHERE name = $name RETURN name",
                {"name": constraint_name},
            )
            indexes = await store.execute_read(
                "SHOW INDEXES YIELD name WHERE name = $name RETURN name",
                {"name": index_name},
            )
            assert constraints == []
            assert indexes == []
        finally:
            await store.execute_write(f"DROP CONSTRAINT {constraint_name} IF EXISTS")
            await store.execute_write(f"DROP INDEX {index_name} IF EXISTS")
            await store.close()

    async def test_schema_cleanup_skips_unsafe_schema_object_names(self) -> None:
        """Schema cleanup skips object names that cannot be interpolated safely."""
        label = validate_identifier(f"Cleanup_{uuid4().hex[:8]}")
        index_name = f"unsafe-index-{uuid4().hex[:8]}"
        store = build_test_store()
        await store.connect()
        try:
            await store.execute_write(
                f"CREATE INDEX `{index_name}` IF NOT EXISTS FOR (n:{label}) ON (n.name)"
            )

            await drop_schema_for(store, label)

            indexes = await store.execute_read(
                "SHOW INDEXES YIELD name WHERE name = $name RETURN name",
                {"name": index_name},
            )
            assert indexes == [{"name": index_name}]
        finally:
            await store.execute_write(f"DROP INDEX `{index_name}` IF EXISTS")
            await store.close()

    @pytest.mark.xdist_group(name="neo4j_schema")
    async def test_setup_constraints_is_idempotent(self) -> None:
        """Running setup_constraints twice does not error the second time."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Doc_{uuid4().hex[:8]}")
        try:
            await store.upsert_nodes(
                label,
                [NodeRecord(id=uuid4(), labels=[label], properties={"text": "x"})],
            )
            await store.setup_constraints()
            await store.setup_constraints()
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    @pytest.mark.xdist_group(name="neo4j_schema")
    async def test_internal_labels_store_nodes_and_enforce_uniqueness(self) -> None:
        """Setup creates the current constraints and writes nodes with new labels."""
        store = build_test_store()
        await store.connect()
        entity_id = uuid4()
        alias_id = uuid4()
        merge_key = f"test-{uuid4().hex}"
        try:
            await store.setup_constraints()
            await store.upsert_nodes(
                "Person",
                [
                    NodeRecord(
                        id=entity_id,
                        labels=["Person"],
                        properties={"name": "Test Entity"},
                    )
                ],
            )

            constraints = await store.execute_read(
                "SHOW CONSTRAINTS YIELD name, labelsOrTypes, properties "
                "WHERE name IN $names RETURN name, labelsOrTypes, properties",
                {"names": ["node_5__Node_id_unique", "_mergealias_merge_key_unique"]},
            )
            assert {row["name"] for row in constraints} == {
                "node_5__Node_id_unique",
                "_mergealias_merge_key_unique",
            }
            assert any(
                row["labelsOrTypes"] == ["_Node"] and row["properties"] == ["id"]
                for row in constraints
            )
            assert any(
                row["labelsOrTypes"] == ["_MergeAlias"]
                and row["properties"] == ["merge_key"]
                for row in constraints
            )

            entity_rows = await store.execute_read(
                "MATCH (n:_Node:Person {id: $id}) RETURN n.name AS name",
                {"id": str(entity_id)},
            )
            assert entity_rows == [{"name": "Test Entity"}]

            await store.execute_write(
                f"CREATE (a:{MERGE_ALIAS_LABEL} "
                "{id: $id, merge_key: $merge_key, entity_id: $entity_id})",
                {
                    "id": str(alias_id),
                    "merge_key": merge_key,
                    "entity_id": str(entity_id),
                },
            )
            with pytest.raises(GraphStoreConstraintViolationError):
                await store.execute_write(
                    f"CREATE (a:{MERGE_ALIAS_LABEL} "
                    "{id: $id, merge_key: $merge_key, entity_id: $entity_id})",
                    {
                        "id": str(uuid4()),
                        "merge_key": merge_key,
                        "entity_id": str(entity_id),
                    },
                )
        finally:
            await store.execute_write(
                "MATCH (n) WHERE n.id = $entity_id OR n.id = $alias_id DETACH DELETE n",
                {"entity_id": str(entity_id), "alias_id": str(alias_id)},
            )
            await store.close()

    @pytest.mark.xdist_group(name="neo4j_schema")
    async def test_fresh_store_sets_up_constraints_for_existing_database(
        self,
    ) -> None:
        """A fresh store can set up constraints for data it never wrote itself.

        setup_constraints must not depend on _known_labels alone, since a
        separate process instance (a maintenance script, a new replica) may
        need to set up constraints for a database it did not populate.
        """
        label = validate_identifier(f"Legacy_{uuid4().hex[:8]}")
        writer = build_test_store()
        await writer.connect()
        try:
            await writer.upsert_nodes(
                label,
                [NodeRecord(id=uuid4(), labels=[label], properties={"text": "x"})],
            )
        finally:
            await writer.close()

        fresh = build_test_store()
        await fresh.connect()
        try:
            parameters = {"name": node_id_constraint_name(label)}
            query = "SHOW CONSTRAINTS YIELD name WHERE name = $name RETURN name"
            rows = await fresh.execute_read(query, parameters)
            assert rows == []
            await fresh.setup_constraints()
            rows = await fresh.execute_read(query, parameters)
            assert len(rows) == 1
        finally:
            await fresh.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await fresh.close()

    @pytest.mark.xdist_group(name="neo4j_schema")
    async def test_unsafe_live_label_does_not_block_setup(self) -> None:
        """A pre-existing label outside our identifier subset does not halt setup.

        Neo4j itself allows labels with spaces when backtick-quoted, unlike
        this store's own writer. One such label left over from other tooling
        must not stop setup_constraints from reaching a later, valid label.
        """
        weird_label = f"Weird Label {uuid4().hex[:8]}"
        valid_label = validate_identifier(f"Valid_{uuid4().hex[:8]}")
        store = build_test_store()
        await store.connect()
        try:
            await store.execute_write(f"CREATE (:`{weird_label}` {{id: '1'}})")
            await store.upsert_nodes(
                valid_label,
                [
                    NodeRecord(
                        id=uuid4(), labels=[valid_label], properties={"text": "x"}
                    )
                ],
            )
            await store.setup_constraints()
            rows = await store.execute_read(
                "SHOW CONSTRAINTS YIELD name WHERE name = $name RETURN name",
                {"name": node_id_constraint_query(valid_label).split()[2]},
            )
            assert len(rows) == 1
        finally:
            await store.execute_write(f"MATCH (n:`{weird_label}`) DETACH DELETE n")
            await store.execute_write(f"MATCH (n:{valid_label}) DETACH DELETE n")
            await store.close()

    async def test_multi_label_node_gets_every_label(self) -> None:
        """A node with more than one label ends up with all of them in Neo4j."""
        store = build_test_store()
        await store.connect()
        primary = validate_identifier(f"Chunk_{uuid4().hex[:8]}")
        secondary = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        try:
            node_id = uuid4()
            await store.upsert_nodes(
                primary,
                [
                    NodeRecord(
                        id=node_id,
                        labels=[primary, secondary],
                        properties={"name": "a"},
                    )
                ],
            )
            rows = await store.execute_read(
                f"MATCH (n:{primary}:{secondary} {{id: $id}}) "
                f"RETURN labels(n) AS labels",
                {"id": str(node_id)},
            )
            assert len(rows) == 1
            assert set(rows[0]["labels"]) == {primary, secondary, NODE_IDENTITY_LABEL}
        finally:
            await store.execute_write(f"MATCH (n:{primary}) DETACH DELETE n")
            await store.close()

    async def test_job_write_tags_new_rows_and_spares_existing_ones(self) -> None:
        """A job tags what it creates, leaves committed rows alone, and hides its own.

        Reads that exclude pending rows see only the committed node, so the
        job's new rows stay invisible until it commits.
        """
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Chunk_{uuid4().hex[:8]}")
        try:
            job_id = await create_live_job(store, label)
            deferred = DeferredWrites()
            committed_id, new_id = uuid4(), uuid4()
            await store.upsert_nodes(
                label,
                [NodeRecord(id=committed_id, labels=[label], properties={"v": 1})],
            )
            await store.upsert_nodes(
                label,
                [
                    NodeRecord(id=committed_id, labels=[label], properties={"v": 2}),
                    NodeRecord(id=new_id, labels=[label], properties={"v": 1}),
                ],
                pending_job_id=job_id,
                deferred=deferred,
            )
            relation_id = uuid4()
            relation_result = await store.upsert_relations(
                [
                    RelationRecord(
                        id=relation_id,
                        type="PENDING_LINK",
                        start_id=committed_id,
                        end_id=new_id,
                        properties={},
                    )
                ],
                pending_job_id=job_id,
                deferred=deferred,
            )

            rows = await store.execute_read(
                f"MATCH (n:{label}) RETURN n.id AS id, n.v AS v, "
                f"n._pending_job_id AS tag",
            )
            tags = {row["id"]: row["tag"] for row in rows}
            assert tags == {str(committed_id): None, str(new_id): str(job_id)}
            assert {row["id"]: row["v"] for row in rows}[str(committed_id)] == 1
            deferred_ids = [
                record["id"]
                for _, parameters in deferred.entries
                for record in parameters["records"]
            ]
            assert deferred_ids == [str(committed_id)]

            visible = await store.execute_read(
                f"MATCH (n:{label}) WHERE {pending_filter_clause('n')} "
                f"RETURN n.id AS id"
            )
            assert [row["id"] for row in visible] == [str(committed_id)]
            assert relation_result.failures == []
            tagged = await store.execute_read(
                "MATCH ()-[r:PENDING_LINK]->() WHERE r.id = $id "
                "RETURN r._pending_job_id AS tag",
                {"id": str(relation_id)},
            )
            assert [row["tag"] for row in tagged] == [str(job_id)]
            edges = await store.execute_read(
                f"MATCH ()-[r:PENDING_LINK]->() "
                f"WHERE r.id = $id AND {pending_filter_clause('r')} RETURN r.id AS id",
                {"id": str(relation_id)},
            )
            assert edges == []
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DELETE job",
                {"key": label},
            )
            await store.close()

    async def test_label_addition_does_not_duplicate_node(self) -> None:
        """Adding a label to an existing id updates it in place, not a copy.

        Regression guard: MERGE-ing on the full requested label set would
        only match a node that already has every one of those labels, so
        this write would otherwise create a second node sharing the same id.
        """
        store = build_test_store()
        await store.connect()
        primary = validate_identifier(f"Chunk_{uuid4().hex[:8]}")
        secondary = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        node_id = uuid4()
        try:
            await store.upsert_nodes(
                primary,
                [NodeRecord(id=node_id, labels=[primary], properties={"n": 1})],
            )
            await store.upsert_nodes(
                primary,
                [
                    NodeRecord(
                        id=node_id, labels=[primary, secondary], properties={"n": 2}
                    )
                ],
            )
            rows = await store.execute_read(
                "MATCH (n {id: $id}) RETURN labels(n) AS labels, n.n AS n",
                {"id": str(node_id)},
            )
            assert len(rows) == 1
            assert set(rows[0]["labels"]) == {primary, secondary, NODE_IDENTITY_LABEL}
            assert rows[0]["n"] == 2
        finally:
            await store.execute_write(
                "MATCH (n {id: $id}) DETACH DELETE n", {"id": str(node_id)}
            )
            await store.close()

    async def test_label_removal_request_retains_existing_labels(self) -> None:
        """Upserting a smaller label set keeps the labels already on the node.

        This store treats labels as additive only: a later upsert that omits
        a previously-written label does not remove it, since Cypher has no
        parameterized way to remove a computed set of labels without APOC.
        """
        store = build_test_store()
        await store.connect()
        primary = validate_identifier(f"Chunk_{uuid4().hex[:8]}")
        secondary = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        node_id = uuid4()
        try:
            await store.upsert_nodes(
                primary,
                [NodeRecord(id=node_id, labels=[primary, secondary], properties={})],
            )
            await store.upsert_nodes(
                primary,
                [NodeRecord(id=node_id, labels=[primary], properties={})],
            )
            rows = await store.execute_read(
                "MATCH (n {id: $id}) RETURN labels(n) AS labels",
                {"id": str(node_id)},
            )
            assert len(rows) == 1
            assert set(rows[0]["labels"]) == {primary, secondary, NODE_IDENTITY_LABEL}
        finally:
            await store.execute_write(
                "MATCH (n {id: $id}) DETACH DELETE n", {"id": str(node_id)}
            )
            await store.close()

    async def test_relation_upsert_links_nodes(self) -> None:
        """A relation MERGEs onto previously written nodes."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        try:
            start_id = uuid4()
            end_id = uuid4()
            await store.upsert_nodes(
                label,
                [
                    NodeRecord(id=start_id, labels=[label], properties={"name": "a"}),
                    NodeRecord(id=end_id, labels=[label], properties={"name": "b"}),
                ],
            )
            relation = RelationRecord(
                id=uuid4(),
                type="RELATES",
                start_id=start_id,
                end_id=end_id,
                properties={"weight": 1.0},
            )
            await store.upsert_relations([relation])
            rows = await store.execute_read(
                f"MATCH (:{label} {{id: $start_id}})-[r:RELATES]->"
                f"(:{label} {{id: $end_id}}) RETURN r.weight AS weight",
                {"start_id": str(start_id), "end_id": str(end_id)},
            )
            assert len(rows) == 1
            assert rows[0]["weight"] == 1.0
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_relation_with_missing_endpoint_is_reported(self) -> None:
        """A missing endpoint does not count its relation as written."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        try:
            start_id = uuid4()
            end_id = uuid4()
            missing_id = uuid4()
            await store.upsert_nodes(
                label,
                [
                    NodeRecord(id=start_id, labels=[label], properties={}),
                    NodeRecord(id=end_id, labels=[label], properties={}),
                ],
            )
            valid = RelationRecord(
                id=uuid4(),
                type="RELATES",
                start_id=start_id,
                end_id=end_id,
                properties={},
            )
            missing = RelationRecord(
                id=uuid4(),
                type="RELATES",
                start_id=start_id,
                end_id=missing_id,
                properties={},
            )

            result = await store.upsert_relations([valid, missing])

            assert result.written == 1
            assert [failure.id for failure in result.failures] == [str(missing.id)]
            assert result.failures[0].error_type == "MissingEndpoint"
            rows = await store.execute_read(
                "MATCH ()-[r:RELATES]->() WHERE r.id = $id RETURN r.id AS id",
                {"id": str(missing.id)},
            )
            assert rows == []
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_parallel_relations_keep_separate_identity(self) -> None:
        """Two same-type relations between the same nodes do not collapse."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        try:
            start_id = uuid4()
            end_id = uuid4()
            await store.upsert_nodes(
                label,
                [
                    NodeRecord(id=start_id, labels=[label], properties={"name": "a"}),
                    NodeRecord(id=end_id, labels=[label], properties={"name": "b"}),
                ],
            )
            relations = [
                RelationRecord(
                    id=uuid4(),
                    type="RELATES",
                    start_id=start_id,
                    end_id=end_id,
                    properties={"source": "doc1"},
                ),
                RelationRecord(
                    id=uuid4(),
                    type="RELATES",
                    start_id=start_id,
                    end_id=end_id,
                    properties={"source": "doc2"},
                ),
            ]
            await store.upsert_relations(relations)
            rows = await store.execute_read(
                f"MATCH (:{label} {{id: $start_id}})-[r:RELATES]->"
                f"(:{label} {{id: $end_id}}) RETURN r.id AS id, r.source AS source",
                {"start_id": str(start_id), "end_id": str(end_id)},
            )
            assert {row["id"] for row in rows} == {
                str(relations[0].id),
                str(relations[1].id),
            }
            assert {row["source"] for row in rows} == {"doc1", "doc2"}
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_repeated_write_of_one_id_updates_in_place(self) -> None:
        """Writing the same relation id twice updates it, not duplicates it."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        try:
            start_id = uuid4()
            end_id = uuid4()
            await store.upsert_nodes(
                label,
                [
                    NodeRecord(id=start_id, labels=[label], properties={"name": "a"}),
                    NodeRecord(id=end_id, labels=[label], properties={"name": "b"}),
                ],
            )
            rel_id = uuid4()
            await store.upsert_relations(
                [
                    RelationRecord(
                        id=rel_id,
                        type="RELATES",
                        start_id=start_id,
                        end_id=end_id,
                        properties={"weight": 1.0},
                    )
                ]
            )
            await store.upsert_relations(
                [
                    RelationRecord(
                        id=rel_id,
                        type="RELATES",
                        start_id=start_id,
                        end_id=end_id,
                        properties={"weight": 2.0},
                    )
                ]
            )
            rows = await store.execute_read(
                f"MATCH (:{label} {{id: $start_id}})-[r:RELATES]->"
                f"(:{label} {{id: $end_id}}) RETURN r.weight AS weight",
                {"start_id": str(start_id), "end_id": str(end_id)},
            )
            assert len(rows) == 1
            assert rows[0]["weight"] == 2.0
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    async def test_moving_endpoints_replaces_stale_relation(self) -> None:
        """Re-writing a relation id with a new end node drops the old edge."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        try:
            start_id = uuid4()
            first_end_id = uuid4()
            second_end_id = uuid4()
            await store.upsert_nodes(
                label,
                [
                    NodeRecord(id=start_id, labels=[label], properties={"name": "a"}),
                    NodeRecord(
                        id=first_end_id, labels=[label], properties={"name": "b"}
                    ),
                    NodeRecord(
                        id=second_end_id, labels=[label], properties={"name": "c"}
                    ),
                ],
            )
            rel_id = uuid4()
            await store.upsert_relations(
                [
                    RelationRecord(
                        id=rel_id,
                        type="RELATES",
                        start_id=start_id,
                        end_id=first_end_id,
                        properties={},
                    )
                ]
            )
            await store.upsert_relations(
                [
                    RelationRecord(
                        id=rel_id,
                        type="RELATES",
                        start_id=start_id,
                        end_id=second_end_id,
                        properties={},
                    )
                ]
            )
            rows = await store.execute_read(
                f"MATCH (:{label} {{id: $start_id}})-[r:RELATES {{id: $rel_id}}]->"
                f"(other:{label}) RETURN other.id AS end_id",
                {"start_id": str(start_id), "rel_id": str(rel_id)},
            )
            assert [row["end_id"] for row in rows] == [str(second_end_id)]
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    @staticmethod
    async def _search_with_retry(
        store: Neo4jGraphStore, label: str, vector: list[float]
    ) -> list:
        """Retry the vector search while the index warms up."""
        last: list = []
        for _ in range(10):
            last = await store.vector_search(
                label=label, vector_property="embedding", query_vector=vector, limit=2
            )
            if last:
                return last
            await asyncio.sleep(1)
        return last


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestConnectionFailure:
    """Behavior of ``connect()`` when the driver cannot authenticate."""

    async def test_wrong_password_raises_promptly(self) -> None:
        """A bad password fails fast with AuthError, not a pool-level timeout.

        Neo4j's driver rejects bad credentials during the handshake, well
        before any connection-pool or socket timeout would fire. Asserting a
        tight elapsed-time bound distinguishes that fast failure from a hang.
        """
        from neo4j.exceptions import AuthError  # noqa: PLC0415

        store = Neo4jGraphStore(
            settings=require_neo4j_settings().model_copy(
                update={"password": SecretStr("deliberately-wrong-password")}
            )
        )
        start = time.monotonic()
        try:
            with pytest.raises(AuthError):
                await store.connect()
            elapsed = time.monotonic() - start
        finally:
            await store.close()
        assert elapsed < 10.0


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestPerItemFailureIsolation:
    """Per-record fallback behavior against a real Neo4j instance."""

    @pytest.mark.xdist_group(name="neo4j_schema")
    async def test_merge_key_collision_isolates_one_record_in_a_batch(self) -> None:
        """A merge-key collision does not block the other record."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        try:
            await store.upsert_nodes(
                label,
                [
                    NodeRecord(
                        id=uuid4(),
                        labels=[label],
                        properties={"merge_key": "seed"},
                    )
                ],
            )
            await store.setup_constraints()
            colliding_id = uuid4()
            other_id = uuid4()
            result = await store.upsert_nodes(
                label,
                [
                    NodeRecord(
                        id=colliding_id,
                        labels=[label],
                        properties={"merge_key": "seed"},
                    ),
                    NodeRecord(
                        id=other_id,
                        labels=[label],
                        properties={"merge_key": "other"},
                    ),
                ],
            )

            assert result.written == 1
            assert [failure.id for failure in result.failures] == [str(colliding_id)]
            assert result.failures[0].error_type == "GraphStoreConstraintViolationError"
            colliding_rows = await store.execute_read(
                f"MATCH (n:{label} {{id: $id}}) RETURN n.id AS id",
                {"id": str(colliding_id)},
            )
            assert colliding_rows == []
            rows = await store.execute_read(
                f"MATCH (n:{label} {{id: $id}}) RETURN n.id AS id",
                {"id": str(other_id)},
            )
            assert len(rows) == 1
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()

    @pytest.mark.xdist_group(name="neo4j_schema")
    async def test_failure_does_not_block_a_later_batch(self) -> None:
        """A failed batch does not prevent a later batch from landing."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Entity_{uuid4().hex[:8]}")
        try:
            await store.upsert_nodes(
                label,
                [
                    NodeRecord(
                        id=uuid4(),
                        labels=[label],
                        properties={"merge_key": "seed"},
                    )
                ],
            )
            await store.setup_constraints()
            colliding_id = uuid4()
            later_id = uuid4()
            result = await store.upsert_nodes(
                label,
                [
                    NodeRecord(
                        id=colliding_id,
                        labels=[label],
                        properties={"merge_key": "seed"},
                    ),
                    NodeRecord(
                        id=later_id,
                        labels=[label],
                        properties={"merge_key": "later"},
                    ),
                ],
                batch_size=1,
            )

            assert result.written == 1
            assert [failure.id for failure in result.failures] == [str(colliding_id)]
            assert result.failures[0].error_type == "GraphStoreConstraintViolationError"
            colliding_rows = await store.execute_read(
                f"MATCH (n:{label} {{id: $id}}) RETURN n.id AS id",
                {"id": str(colliding_id)},
            )
            assert colliding_rows == []
            rows = await store.execute_read(
                f"MATCH (n:{label} {{id: $id}}) RETURN n.id AS id",
                {"id": str(later_id)},
            )
            assert len(rows) == 1
        finally:
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            await store.close()
