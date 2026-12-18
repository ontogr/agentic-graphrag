"""Check which edges and neighbors are visible in the entity graph."""

from uuid import uuid4

from agrag.common.data_models.graph_record import NodeRecord, RelationRecord
from agrag.cypher.relations import (
    bfs_expand_query,
    fetch_all_relations_query_cursor,
    relationship_types_from_query,
)
from tests.integration._backend import isolated_test_store


class TestFetchAllRelationsQueryIntegration:
    """Domain queries exclude document structure and bookkeeping edges."""

    async def test_excludes_mentions_chunks_and_derived_edges(self) -> None:
        """Only an asserted domain edge appears in the relation listing."""
        async with isolated_test_store() as (store, _):
            await store.connect()
            source, target = uuid4(), uuid4()
            await store.upsert_nodes(
                "Person",
                [
                    NodeRecord(id=node_id, labels=["Person"], properties={})
                    for node_id in (source, target)
                ],
            )
            chunk = uuid4()
            await store.upsert_nodes(
                "Chunk", [NodeRecord(id=chunk, labels=["Chunk"], properties={})]
            )
            edges = [
                RelationRecord(
                    id=uuid4(), type=kind, start_id=source, end_id=target, properties={}
                )
                for kind in (
                    "KNOWS",
                    "HAS_PART",
                    "HAS_CHILD",
                    "HAS_DOCUMENT",
                    "HAS_ACTIVATION",
                    "HAS_EVENT",
                    "HAS_STEP",
                    "MENTIONED_IN",
                    "MEMBER_OF",
                )
            ]
            edges.extend(
                [
                    RelationRecord(
                        id=uuid4(),
                        type="KNOWS",
                        start_id=source,
                        end_id=target,
                        properties={"derived": True},
                    ),
                    RelationRecord(
                        id=uuid4(),
                        type="KNOWS",
                        start_id=chunk,
                        end_id=source,
                        properties={},
                    ),
                ]
            )
            result = await store.upsert_relations(edges)
            assert result.written == len(edges)

            rows = await store.execute_read(
                fetch_all_relations_query_cursor(),
                {
                    "last_a": "",
                    "last_b": "",
                    "last_type": "",
                    "last_rel_id": "",
                    "limit": 100,
                },
            )
            assert [row["rel_id"] for row in rows] == [str(edges[0].id)]
            params = {"seed_ids": [str(source)], "job_id": None}
            types = await store.execute_read(relationship_types_from_query(), params)
            assert types == [{"rel_type": "KNOWS"}]

            for label in ("Section", "Table", "Figure", "Source", "DocumentActivation"):
                node = NodeRecord(id=uuid4(), labels=[label], properties={})
                await store.upsert_nodes(label, [node])
                written = await store.upsert_relations(
                    [
                        RelationRecord(
                            id=uuid4(),
                            type="KNOWS",
                            start_id=source,
                            end_id=node.id,
                            properties={},
                        )
                    ]
                )
                assert written.written == 1
            query, filters = bfs_expand_query(depth=1)
            neighbors = await store.execute_read(query, {**params, **filters})
            assert [row["id"] for row in neighbors] == [str(target)]
