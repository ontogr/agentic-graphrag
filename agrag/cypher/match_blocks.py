"""Cypher builders for keep apart blocks between entities."""

from uuid import NAMESPACE_OID, uuid5

from agrag.common.data_models.graph_record import PENDING_JOB_ID_PROPERTY
from agrag.common.data_models.resolved_entity import (
    KEEP_APART_RELATION,
    BlockSource,
)
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL


MATCH_LOCK_LABEL = "MatchLock"
MATCH_LOCK_ID = uuid5(NAMESPACE_OID, MATCH_LOCK_LABEL)


def acquire_match_write_lock_query() -> str:
    """Build a write that serializes match decisions on one shared record.

    ``MERGE`` creates the record on first use. The uniqueness constraint that
    ``Graph.open`` sets up keeps two first writers from creating it twice.
    """
    return (
        f"MERGE (node:{MATCH_LOCK_LABEL} {{id: $id}}) "
        "SET node.revision = coalesce(node.revision, 0) + 1"
    )


def upsert_keep_apart_query() -> str:
    """Record a block, letting a user block replace a model block.

    A committed user block also drops any pending job tag, so rolling that job
    back cannot delete the user's block.
    """
    user_source = BlockSource.USER.value
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL} {{id: $first_entity_id}}), "
        f"(b:{NODE_IDENTITY_LABEL} {{id: $second_entity_id}}) "
        f"MERGE (a)-[r:{KEEP_APART_RELATION} {{id: $block_id}}]->(b) "
        f"ON CREATE SET r.{PENDING_JOB_ID_PROPERTY} = $pending_job_id "
        "WITH r, (r.source IS NULL OR r.source = $source OR "
        f"$source = '{user_source}') AS takes_over "
        "SET r.source = CASE WHEN takes_over THEN $source ELSE r.source END, "
        "r.reason = CASE WHEN takes_over THEN $reason ELSE r.reason END, "
        f"r.{PENDING_JOB_ID_PROPERTY} = CASE "
        f"WHEN $source = '{user_source}' AND $pending_job_id IS NULL THEN null "
        f"ELSE r.{PENDING_JOB_ID_PROPERTY} END, "
        "r.created_at = coalesce(r.created_at, $created_at) "
        "RETURN r.id AS id, r.source AS source"
    )


def fetch_keep_apart_query() -> str:
    """Read blocks among entity ids, including the caller's pending blocks."""
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})-[r:{KEEP_APART_RELATION}]->"
        f"(b:{NODE_IDENTITY_LABEL}) "
        "WHERE a.id IN $entity_ids AND b.id IN $entity_ids "
        f"AND {pending_filter_clause('r', 'pending_job_id')} "
        "RETURN a.id AS first_entity_id, b.id AS second_entity_id, r.source AS source"
    )


def delete_keep_apart_query() -> str:
    """Delete one block between its two endpoints."""
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL} {{id: $first_entity_id}})"
        f"-[r:{KEEP_APART_RELATION} {{id: $block_id}}]->"
        f"(b:{NODE_IDENTITY_LABEL} {{id: $second_entity_id}}) "
        "WITH r, count(*) AS removed DELETE r RETURN removed"
    )


def list_keep_apart_query() -> str:
    """List committed blocks with keyset pagination."""
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})-[r:{KEEP_APART_RELATION}]->"
        f"(b:{NODE_IDENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('r')} "
        "AND ($after_created_at IS NULL OR r.created_at > $after_created_at "
        "OR (r.created_at = $after_created_at AND r.id > $after_id)) "
        "RETURN r.id AS id, a.id AS first_entity_id, b.id AS second_entity_id, "
        "r.source AS source, r.reason AS reason, r.created_at AS created_at "
        "ORDER BY r.created_at, r.id LIMIT $limit"
    )
