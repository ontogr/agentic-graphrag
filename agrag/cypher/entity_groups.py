"""Cypher builders for reading the groups that matches form."""

from agrag.common.data_models.resolved_entity import RESOLVED_AS, RESOLVED_ENTITY_LABEL
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL


def entity_group_ids_query() -> str:
    """Build Cypher reading the group of each entity or resolved entity.

    Expects ``$ids``. Returns one row per committed node, holding its
    ``entity_id``, its own ``member_ids`` when it is a resolved entity, and the
    ``group_member_ids`` of the resolved entity it belongs to, if any.
    """
    return (
        "UNWIND $ids AS id "
        f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: id}}) "
        f"WHERE {pending_filter_clause('n')} "
        f"AND (n:{RESOLVED_ENTITY_LABEL} OR n.merge_key IS NOT NULL) "
        f"OPTIONAL MATCH (n)-[m:{RESOLVED_AS}]->(r:{RESOLVED_ENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('m')} AND {pending_filter_clause('r')} "
        "RETURN n.id AS entity_id, "
        f"CASE WHEN n:{RESOLVED_ENTITY_LABEL} THEN n.member_ids END "
        "AS member_ids, "
        f"CASE WHEN n:{RESOLVED_ENTITY_LABEL} THEN null ELSE r.member_ids END "
        "AS group_member_ids"
    )
