"""Cypher builders for match questions.

A question is stored as one ``UNVERIFIED_MATCH`` edge per listed candidate, from
the entity that asks to the candidate. ``asker_id`` tells these edges apart.
"""

from agrag.common.data_models.graph_record import PENDING_JOB_ID_PROPERTY
from agrag.common.data_models.graph_schema import UNVERIFIED_MATCH
from agrag.common.data_models.structure import HAS_PART
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL


def _asked_edges() -> str:
    """Match the committed question edges between committed entities."""
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})-[u:{UNVERIFIED_MATCH}]->"
        f"(b:{NODE_IDENTITY_LABEL}) "
        f"WHERE u.asker_id = a.id AND {pending_filter_clause('u')} "
        f"AND {pending_filter_clause('a')} AND {pending_filter_clause('b')} "
    )


def delete_match_questions_query() -> str:
    """Build Cypher removing the stored edges of the given pairs.

    Expects ``$ids``.
    """
    return f"MATCH ()-[u:{UNVERIFIED_MATCH}]->() WHERE u.id IN $ids DELETE u"


def write_match_questions_query() -> str:
    """Build Cypher storing asked pairs.

    Expects ``$rows``, each with ``id``, ``entity_id``, ``candidate_id``,
    ``state``, ``similarity``, ``verdict``, ``number``, ``content_version`` and
    ``created_at``.
    """
    return (
        "UNWIND $rows AS row "
        f"MATCH (a:{NODE_IDENTITY_LABEL} {{id: row.entity_id}}), "
        f"(b:{NODE_IDENTITY_LABEL} {{id: row.candidate_id}}) "
        f"MERGE (a)-[u:{UNVERIFIED_MATCH} {{id: row.id}}]->(b) "
        "SET u.asker_id = row.entity_id, u.state = row.state, "
        "u.similarity = row.similarity, u.verdict = row.verdict, "
        "u.number = row.number, u.content_version = row.content_version, "
        "u.created_at = row.created_at, "
        f"u.{PENDING_JOB_ID_PROPERTY} = null "
        "RETURN count(u) AS written"
    )


def match_question_edges_query() -> str:
    """Build Cypher reading the asked pairs that touch the given entities.

    Expects ``$ids``. Returns ``entity_id`` (the one that asks), ``candidate_id``,
    ``state``, ``similarity``, ``verdict``, ``number`` and ``content_version``.
    """
    return (
        _asked_edges() + "AND (a.id IN $ids OR b.id IN $ids) "
        "RETURN a.id AS entity_id, b.id AS candidate_id, u.state AS state, "
        "u.similarity AS similarity, u.verdict AS verdict, u.number AS number, "
        "u.content_version AS content_version"
    )


def pending_match_questions_query() -> str:
    """Build Cypher listing entities with a pending question, most similar first.

    Expects ``$limit``. Returns ``entity_id``.
    """
    return (
        _asked_edges() + "AND u.state = 'pending' "
        "WITH a.id AS entity_id, max(u.similarity) AS top "
        "ORDER BY top DESC, entity_id LIMIT $limit "
        "RETURN entity_id"
    )


def count_pending_match_questions_query() -> str:
    """Build Cypher counting pending questions. Returns ``remaining``."""
    return (
        _asked_edges() + "AND u.state = 'pending' "
        "RETURN count(DISTINCT a.id) AS remaining"
    )


def entity_passages_query() -> str:
    """Build Cypher reading the current passages that mention entities.

    Expects ``$ids``. Returns ``entity_id`` and ``text``, in document order.
    """
    return (
        "UNWIND $ids AS id "
        f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: id}})"
        f"<-[mention:MENTIONED_IN]-(chunk:{NODE_IDENTITY_LABEL}:Chunk) "
        f"MATCH (d:{NODE_IDENTITY_LABEL}:Document)-[p:{HAS_PART}]->(chunk) "
        f"WHERE p.invalid_at IS NULL AND {pending_filter_clause('p')} "
        f"AND {pending_filter_clause('mention')} "
        f"AND {pending_filter_clause('chunk')} AND {pending_filter_clause('n')} "
        "RETURN n.id AS entity_id, chunk.text AS text "
        "ORDER BY d.document_key, chunk.index, chunk.id"
    )
