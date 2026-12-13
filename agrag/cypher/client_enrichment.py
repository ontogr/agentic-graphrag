"""Cypher builders for client report work.

Every statement is parameterized. Multi-line Cypher stays here so callers
pass typed values instead of assembling query text.
"""

from agrag.common.data_models.community import COMMUNITY_LABEL
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL


def count_pending_communities_query() -> str:
    """Build Cypher counting communities whose report a client should write.

    Returns ``remaining``.
    """
    return (
        f"MATCH (c:{COMMUNITY_LABEL}) "
        "WHERE c.report_source = 'pending' "
        "RETURN count(c) AS remaining"
    )


def pending_communities_query() -> str:
    """Build Cypher listing communities whose report a client should write.

    Expects ``$limit``. Returns ``community_id`` and ``member_ids``.
    """
    return (
        f"MATCH (c:{COMMUNITY_LABEL}) "
        "WHERE c.report_source = 'pending' "
        "WITH c ORDER BY c.id LIMIT $limit "
        "RETURN c.id AS community_id, c.member_ids AS member_ids"
    )


def community_by_id_query() -> str:
    """Build Cypher reading one community's current pending state.

    Expects ``$community_id``. Returns no row when detection replaced it.
    """
    return (
        f"MATCH (c:{COMMUNITY_LABEL} {{id: $community_id}}) "
        "RETURN c.id AS community_id, c.member_ids AS member_ids, "
        "c.report_source AS report_source, c.internal_weight AS internal_weight, "
        "c.title AS title, c.summary AS summary, c.rating AS rating, "
        "c.rating_explanation AS rating_explanation, c.findings AS findings"
    )


def entity_source_document_keys_query() -> str:
    """Build Cypher listing the source documents of a set of entities.

    Expects ``$ids``. Returns one ``(owner_id, document_key)`` row per
    committed source document.
    """
    return (
        "UNWIND $ids AS id "
        f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: id}})"
        f"<-[mention:MENTIONED_IN]-(chunk:{NODE_IDENTITY_LABEL}:Chunk) "
        f"MATCH (d:{NODE_IDENTITY_LABEL}:Document)-[p:HAS_PART]->(chunk) "
        f"WHERE p.invalid_at IS NULL AND {pending_filter_clause('p')} "
        f"AND {pending_filter_clause('mention')} "
        f"AND {pending_filter_clause('chunk')} AND {pending_filter_clause('n')} "
        "RETURN DISTINCT n.id AS owner_id, d.document_key AS document_key"
    )


def community_source_document_keys_query() -> str:
    """Build Cypher listing the source documents of a set of communities.

    Expects ``$ids``. Returns one ``(owner_id, document_key)`` row per
    member's committed source document.
    """
    return (
        "UNWIND $ids AS id "
        f"MATCH (e:{NODE_IDENTITY_LABEL})-[:MEMBER_OF]->"
        f"(c:{COMMUNITY_LABEL} {{id: id}}) "
        f"MATCH (e)<-[mention:MENTIONED_IN]-(chunk:{NODE_IDENTITY_LABEL}:Chunk) "
        f"MATCH (d:{NODE_IDENTITY_LABEL}:Document)-[p:HAS_PART]->(chunk) "
        f"WHERE p.invalid_at IS NULL AND {pending_filter_clause('p')} "
        f"AND {pending_filter_clause('mention')} "
        f"AND {pending_filter_clause('chunk')} AND {pending_filter_clause('e')} "
        "RETURN DISTINCT c.id AS owner_id, d.document_key AS document_key"
    )


def apply_community_report_query(vector_value: str) -> str:
    """Build Cypher applying a client report and its embedding to one community.

    Expects ``$community_id``, ``$title``, ``$summary``, ``$rating``,
    ``$rating_explanation``, ``$findings`` and ``$vector``. Returns ``updated``.

    Args:
        vector_value: The Cypher expression stored in the embedding property,
            built from ``$vector`` with ``GraphStore.vector_value``.
    """
    return (
        f"MATCH (c:{COMMUNITY_LABEL} {{id: $community_id}}) "
        "WHERE c.report_source = 'pending' "
        "SET c.title = $title, c.summary = $summary, c.rating = $rating, "
        "c.rating_explanation = $rating_explanation, c.findings = $findings, "
        f"c.embedding = {vector_value}, "
        "c.report_source = 'client' "
        "RETURN count(c) AS updated"
    )


def lock_community_report_inputs_query() -> str:
    """Lock a community and its current member nodes."""
    return f"""
    MATCH (c:{COMMUNITY_LABEL} {{id: $community_id}})
    SET c.id = c.id
    WITH c
    OPTIONAL MATCH (n:{NODE_IDENTITY_LABEL}) WHERE n.id IN coalesce(c.member_ids, [])
    SET n.id = n.id
    RETURN c.id AS id
    """
