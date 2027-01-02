"""Cypher reads for local entity-resolution rebuild."""

from agrag.common.data_models.resolved_entity import (
    MATCHES,
    RESOLVED_AS,
    RESOLVED_ENTITY_LABEL,
)
from agrag.common.data_models.structure import HAS_PART
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL


def fetch_match_endpoints_query() -> str:
    """Build Cypher returning both endpoints of one match edge."""
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})-"
        f"[match:{MATCHES} {{id: $match_id}}]->"
        f"(b:{NODE_IDENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('match')} "
        f"AND {pending_filter_clause('a')} AND {pending_filter_clause('b')} "
        "RETURN a, b"
    )


def fetch_visible_nodes_query() -> str:
    """Build Cypher returning the committed identity nodes among the given ids.

    Returns:
        Parameterized Cypher expecting $ids (list of string ids). Returns each
        committed node as ``member`` with its ``id``.
    """
    return (
        "UNWIND $ids AS id "
        f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: id}}) "
        f"WHERE {pending_filter_clause('n')} "
        "RETURN id, n AS member"
    )


def fetch_passage_positions_query() -> str:
    """Build Cypher returning where each entity is mentioned in current documents.

    Returns:
        Parameterized Cypher expecting $ids (list of string ids). Returns one row
        per committed mention with the ``entity_id``, the ``document_key`` and
        the passage's ``chunk_index``.
    """
    return (
        "UNWIND $ids AS id "
        f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: id}})"
        f"<-[mention:MENTIONED_IN]-(chunk:{NODE_IDENTITY_LABEL}:Chunk) "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:Document)-[part:{HAS_PART}]->(chunk) "
        f"WHERE part.invalid_at IS NULL AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('mention')} "
        f"AND {pending_filter_clause('chunk')} AND {pending_filter_clause('n')} "
        "RETURN n.id AS entity_id, document.document_key AS document_key, "
        "chunk.index AS chunk_index"
    )


def fetch_active_match_neighbors_query() -> str:
    """Build Cypher returning the committed entities one active match away.

    Returns:
        Parameterized Cypher expecting $ids (list of string ids). Returns one
        row per active match edge: the start ``id``, the ``neighbor_id`` and
        the neighbor node as ``member``.
    """
    return (
        "UNWIND $ids AS id "
        f"MATCH (a:{NODE_IDENTITY_LABEL} {{id: id}})"
        f"-[match:{MATCHES}]-(b:{NODE_IDENTITY_LABEL}) "
        "WHERE match.active = true "
        f"AND {pending_filter_clause('match')} "
        f"AND {pending_filter_clause('a')} "
        f"AND {pending_filter_clause('b')} "
        "RETURN DISTINCT id, b.id AS neighbor_id, b AS member"
    )


def fetch_committed_component_decided_at_query() -> str:
    """Build Cypher returning when each committed match of a component was decided.

    Reads the active committed matches between the given members directly,
    so the cost does not depend on how many paths join them.

    Returns:
        Parameterized Cypher expecting $member_ids (list of string ids).
        Returns one row per distinct ``decided_at`` value among the active,
        committed matches whose two ends are both members.
    """
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})-[match:{MATCHES}]->"
        f"(b:{NODE_IDENTITY_LABEL}) "
        "WHERE a.id IN $member_ids AND b.id IN $member_ids "
        "AND match.active = true AND match._pending_job_id IS NULL "
        "RETURN DISTINCT match.decided_at AS decided_at"
    )


def fetch_active_matches_among_ids_query() -> str:
    """Build Cypher returning committed active match edges inside an id set."""
    return (
        "UNWIND $ids AS entity_id "
        f"MATCH (a:{NODE_IDENTITY_LABEL} {{id: entity_id}})"
        f"-[match:{MATCHES}]->(b:{NODE_IDENTITY_LABEL}) "
        "WHERE match.active = true AND b.id IN $ids "
        f"AND {pending_filter_clause('a')} "
        f"AND {pending_filter_clause('b')} "
        f"AND {pending_filter_clause('match')} "
        "RETURN match.id AS match_id, a.id AS entity_a_id, b.id AS entity_b_id"
    )


def fetch_matches_among_ids_query() -> str:
    """Build Cypher returning every committed match edge inside an id set.

    Returns:
        Parameterized Cypher expecting $ids (list of string ids). Returns one row
        per committed match edge whose two ends are both in the set, active or
        inactive, with ``entity_a_id``, ``entity_b_id``, ``active``,
        ``comparator`` and ``decided_at``.
    """
    return (
        "UNWIND $ids AS entity_id "
        f"MATCH (a:{NODE_IDENTITY_LABEL} {{id: entity_id}})"
        f"-[match:{MATCHES}]->(b:{NODE_IDENTITY_LABEL}) "
        "WHERE b.id IN $ids "
        f"AND {pending_filter_clause('a')} "
        f"AND {pending_filter_clause('b')} "
        f"AND {pending_filter_clause('match')} "
        "RETURN a.id AS entity_a_id, b.id AS entity_b_id, match.active AS active, "
        "match.comparator AS comparator, match.decided_at AS decided_at"
    )


def fetch_entities_with_open_evidence_query() -> str:
    """Build Cypher returning candidate ids with committed open evidence."""
    return (
        "UNWIND $ids AS entity_id "
        f"MATCH (chunk:{NODE_IDENTITY_LABEL}:Chunk)-[mention:MENTIONED_IN]->"
        f"(entity:{NODE_IDENTITY_LABEL} {{id: entity_id}}) "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:Document)-[part:{HAS_PART}]->(chunk) "
        "WHERE part.invalid_at IS NULL "
        f"AND {pending_filter_clause('entity')} "
        f"AND {pending_filter_clause('chunk')} "
        f"AND {pending_filter_clause('mention')} "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        "RETURN DISTINCT entity.id AS id"
    )


def fetch_entity_cluster_memberships_query() -> str:
    """Build Cypher returning visible cluster memberships for candidates."""
    return (
        "UNWIND $ids AS entity_id "
        f"MATCH (entity:{NODE_IDENTITY_LABEL} {{id: entity_id}})"
        f"-[membership:{RESOLVED_AS}]->(resolved:{RESOLVED_ENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('entity')} "
        f"AND {pending_filter_clause('membership')} "
        f"AND {pending_filter_clause('resolved')} "
        "RETURN entity_id, resolved.id AS resolved_id, "
        "resolved.member_ids AS member_ids"
    )


def list_matches_query() -> str:
    """List committed match edges with keyset pagination."""
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})-[r:{MATCHES}]->"
        f"(b:{NODE_IDENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('r')} "
        "AND ($entity_id IS NULL OR a.id = $entity_id OR b.id = $entity_id) "
        "AND ($after_decided_at IS NULL OR r.decided_at > $after_decided_at "
        "OR (r.decided_at = $after_decided_at AND r.id > $after_id)) "
        "RETURN r.id AS match_id, a.id AS entity_a_id, b.id AS entity_b_id, "
        "r.active AS active, r.comparator AS comparator, r.score AS score, "
        "r.decided_at AS decided_at "
        "ORDER BY r.decided_at, r.id LIMIT $limit"
    )
