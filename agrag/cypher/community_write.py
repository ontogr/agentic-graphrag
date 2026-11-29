"""Cypher for the community-detection full-replace write path."""

from agrag.common.data_models.community import COMMUNITY_LABEL
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL


def delete_communities_batch_query() -> str:
    """Build Cypher deleting up to $limit Community nodes and their edges.

    Called repeatedly by the caller (see
    agrag.ingestion.community.delete_all_communities) until no rows are
    deleted, rather than a single unbatched DETACH DELETE.

    Returns:
        Parameterized Cypher expecting $limit. Returns the count deleted.
    """
    return (
        f"MATCH (n:{COMMUNITY_LABEL}) WITH n LIMIT $limit "
        f"DETACH DELETE n RETURN count(n) AS deleted"
    )


def member_merge_keys_query() -> str:
    """Build Cypher reading the merge key of committed community members.

    Returns:
        Parameterized Cypher expecting $member_ids. Returns ``id`` and
        ``merge_key`` for each member that is an entity.
    """
    return (
        "UNWIND $member_ids AS member_id "
        f"MATCH (node:{NODE_IDENTITY_LABEL} {{id: member_id}}) "
        "WHERE node.merge_key IS NOT NULL "
        f"AND {pending_filter_clause('node')} "
        "RETURN node.id AS id, node.merge_key AS merge_key"
    )
