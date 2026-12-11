"""Cypher builders for the decision reads exposed by ``DecisionTraces``."""

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.decision import (
    DECISION_LABEL,
    HAS_SUPPORT,
    MADE,
    SUPPORT_LABEL,
)
from agrag.common.data_models.document import DOCUMENT_LABEL
from agrag.common.data_models.structure import HAS_PART
from agrag.common.data_models.task import (
    HISTORY_RECORD_PROPERTY,
    PROJECT_LABEL,
    TASK_LABEL,
)
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL
from agrag.cypher.evidence import CHUNK_FIELDS
from agrag.cypher.scope import visible_task_clause


_TASK = TASK_LABEL
_DECISION = DECISION_LABEL
_SUPPORT = SUPPORT_LABEL
_MADE = MADE
_HAS_SUPPORT = HAS_SUPPORT
_MARKER = HISTORY_RECORD_PROPERTY
_PROJECT = PROJECT_LABEL


def decision_review_page_query() -> str:
    """Build a bounded page of active decisions that need review.

    Expects the scope parameters, ``$project_id``, ``$task_name``, ``$offset``
    and ``$limit``.
    """
    return (
        f"MATCH (t:{_TASK} {{{_MARKER}: true, project_id: $project_id}})"
        f"-[:{_MADE}]->(d:{_DECISION} {{{_MARKER}: true, state: 'active'}}) "
        f"MATCH (p:{_PROJECT} {{{_MARKER}: true, project_id: $project_id}}) "
        f"WHERE {visible_task_clause('t')} "
        "AND (d.review_state = 'needs_review' OR p.review_incomplete) "
        "AND ($task_name IS NULL OR t.name = $task_name) "
        f"OPTIONAL MATCH (d)-[:{_HAS_SUPPORT}]->"
        f"(s:{_SUPPORT} {{{_MARKER}: true, current: true}}) "
        "WITH t, d, p, s ORDER BY s.current DESC, s.ordinal "
        "WITH t, d, p, collect(s) AS supports "
        "RETURN d AS decision, supports, t.name AS task_name, "
        "p.review_incomplete AS review_incomplete "
        "ORDER BY d.created_at DESC SKIP $offset LIMIT $limit"
    )


def decision_review_count_query() -> str:
    """Build the count of active decisions that need review.

    The visibility predicate is applied before the count, so a task hidden by
    the scope does not contribute to it.
    """
    return (
        f"MATCH (t:{_TASK} {{{_MARKER}: true, project_id: $project_id}})"
        f"-[:{_MADE}]->(d:{_DECISION} {{{_MARKER}: true, state: 'active'}}) "
        f"MATCH (p:{_PROJECT} {{{_MARKER}: true, project_id: $project_id}}) "
        f"WHERE {visible_task_clause('t')} "
        "AND (d.review_state = 'needs_review' OR p.review_incomplete) "
        "AND ($task_name IS NULL OR t.name = $task_name) "
        "RETURN count(d) AS count"
    )


def decision_count_query() -> str:
    """Build the count of one task's decisions under the current scope."""
    return (
        f"MATCH (t:{_TASK} {{{_MARKER}: true, "
        "project_id: $project_id, name: $task_name})"
        f"-[:{_MADE}]->(d:{_DECISION} {{{_MARKER}: true}}) "
        f"WHERE {visible_task_clause('t')} "
        "AND ($include_history OR d.state = 'active') "
        "RETURN count(d) AS count"
    )


def decision_search_query(search_call: str) -> str:
    """Build the full-text decision search with task visibility.

    Args:
        search_call: The index search fragment from
            ``GraphStore.fulltext_search_call``.
    """
    return (
        f"{search_call} "
        f"MATCH (t:{_TASK} {{{_MARKER}: true, project_id: $project_id}})"
        f"-[:{_MADE}]->(node) "
        f"WHERE node:{_DECISION} AND node.{_MARKER} = true "
        f"AND {visible_task_clause('t')} "
        "AND node.state = 'active' "
        "AND ($task_name IS NULL OR t.name = $task_name) "
        f"OPTIONAL MATCH (node)-[:{_HAS_SUPPORT}]->"
        f"(s:{_SUPPORT} {{{_MARKER}: true, current: true}}) "
        f"OPTIONAL MATCH (p:{_PROJECT} {{{_MARKER}: true, "
        "project_id: $project_id}) "
        "WITH node, score, t, p, s ORDER BY s.current DESC, s.ordinal "
        "WITH node, score, t, p, collect(s) AS supports "
        "RETURN node AS decision, supports, t.name AS task_name, "
        "t.goal AS task_goal, score, "
        "coalesce(p.review_incomplete, false) AS review_incomplete "
        "ORDER BY score DESC LIMIT $limit"
    )


def conflict_keys_query() -> str:
    """Build one page of choice keys with conflicting visible decisions.

    Expects ``$after_choice_key``, which is null for the first page, and the
    scope parameters. Keys come back in ascending order.
    """
    return (
        f"MATCH (t:{_TASK} {{{_MARKER}: true, project_id: $project_id}})"
        f"-[:{_MADE}]->(d:{_DECISION} {{{_MARKER}: true, state: 'active'}}) "
        f"WHERE {visible_task_clause('t')} "
        "WITH d.choice_key AS choice_key, collect(d) AS decisions, "
        "collect(DISTINCT d.conclusion) AS conclusions, "
        "collect(DISTINCT t.name) AS task_names "
        "WITH choice_key, decisions, conclusions, task_names "
        "WHERE size(conclusions) > 1 AND size(task_names) > 1 "
        "AND ($after_choice_key IS NULL OR choice_key > $after_choice_key) "
        "RETURN choice_key, [item IN decisions[..51] | item.id] AS ids, "
        "size(decisions) AS count ORDER BY choice_key LIMIT 51"
    )


def conflict_decisions_query() -> str:
    """Build the read of visible decisions for conflicting choice keys."""
    return (
        f"MATCH (t:{_TASK} {{{_MARKER}: true, project_id: $project_id}})"
        f"-[:{_MADE}]->(d:{_DECISION} {{{_MARKER}: true}}) "
        f"WHERE {visible_task_clause('t')} AND d.id IN $ids "
        f"OPTIONAL MATCH (p:{_PROJECT} {{{_MARKER}: true, "
        "project_id: $project_id}) "
        f"OPTIONAL MATCH (d)-[:{_HAS_SUPPORT}]->"
        f"(s:{_SUPPORT} {{{_MARKER}: true, current: true}}) "
        "WITH d, t, p, s ORDER BY s.current DESC, s.ordinal "
        "WITH d, t, p, collect(s) AS supports "
        "RETURN d AS decision, supports, t.name AS task_name, "
        "coalesce(p.review_incomplete, false) AS review_incomplete"
    )


def document_staleness_state_query() -> str:
    """Build the read of the stored state of cited documents.

    Expects ``$document_node_ids``. A document that has been deleted or purged
    still has its node, so the caller also needs the committed open chunk count.
    A document that is absent or pending returns no row.

    Returns:
        One row per visible document with ``document_node_id``,
        ``current_content_hash``, ``activation_sequence``, ``header_changed_at``
        and ``open_chunk_count``.
    """
    return (
        "UNWIND $document_node_ids AS document_node_id "
        f"MATCH (d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} {{id: document_node_id}}) "
        f"WHERE {pending_filter_clause('d')} "
        f"OPTIONAL MATCH (d)-[open:{HAS_PART}]->"
        f"(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        f"WHERE open.invalid_at IS NULL AND {pending_filter_clause('open')} "
        f"AND {pending_filter_clause('chunk')} "
        "RETURN d.id AS document_node_id, "
        "d.current_content_hash AS current_content_hash, "
        "d.activation_sequence AS activation_sequence, "
        "d.header_changed_at AS header_changed_at, "
        "count(chunk) AS open_chunk_count"
    )


def document_staleness_chunks_query() -> str:
    """Build the read of the chunks that a staleness check compares.

    Expects ``$documents``, a list of maps with ``document_node_id`` and
    ``content_hash_prefixes``. For each document it returns the committed chunks
    with an open ``HAS_PART`` edge, which are the current passages, and the
    chunks of a cited version whose content hash starts with one of the prefixes.

    Returns:
        One row per chunk with ``document_node_id``, ``chunk``, ``version_id``,
        ``closed_at`` (null while the edge is open), ``document_key`` and
        ``current_content_hash``.
    """
    return (
        "UNWIND $documents AS document "
        f"MATCH (d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} "
        "{id: document.document_node_id})"
        f"-[part:{HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        f"WHERE {pending_filter_clause('d')} AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
        "AND (part.invalid_at IS NULL OR any(prefix IN document.content_hash_prefixes "
        "WHERE chunk.content_hash STARTS WITH prefix)) "
        "RETURN d.id AS document_node_id, "
        f"chunk {CHUNK_FIELDS} AS chunk, part.version_id AS version_id, "
        "toString(part.invalid_at) AS closed_at, "
        "d.document_key AS document_key, "
        "d.current_content_hash AS current_content_hash"
    )
