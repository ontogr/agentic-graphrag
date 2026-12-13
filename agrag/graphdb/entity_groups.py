"""Read the groups that entity matches form."""

from collections.abc import Sequence
from uuid import UUID

from agrag.common.data_models.entity_group import EntityGroup, GroupMember
from agrag.cypher.entity_groups import entity_group_ids_query
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.entities import load_entities


async def read_entity_groups(
    graph_store: GraphStore | GraphStoreTransaction, entity_ids: Sequence[UUID]
) -> dict[UUID, EntityGroup]:
    """Return the group of each entity, ranked by every passage of its members.

    Args:
        graph_store: Where the entities live.
        entity_ids: Entity ids or resolved entity ids.

    Returns:
        The group by requested id. An id with no committed entity is absent.
    """
    if not entity_ids:
        return {}
    rows = await graph_store.execute_read(
        entity_group_ids_query(), {"ids": [str(item) for item in set(entity_ids)]}
    )
    ids_by_request = {
        UUID(str(row["entity_id"])): [
            UUID(str(item))
            for item in row.get("member_ids")
            or row.get("group_member_ids")
            or [row["entity_id"]]
        ]
        for row in rows
    }
    entities = await load_entities(
        graph_store, [item for ids in ids_by_request.values() for item in ids]
    )
    return {
        requested: EntityGroup(members=members)
        for requested, ids in ids_by_request.items()
        if (
            members := [
                GroupMember(
                    id=member_id,
                    name=entities[member_id].name,
                    passage_count=len(entities[member_id].source_chunk_ids),
                )
                for member_id in ids
                if member_id in entities
            ]
        )
    }
