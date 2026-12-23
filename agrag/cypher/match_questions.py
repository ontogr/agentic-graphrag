"""Cypher builders for match questions.

A question is stored as one ``UNVERIFIED_MATCH`` edge per listed candidate, from
the entity that asks to the candidate. ``asker_id`` tells these edges apart.
"""

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.document import DOCUMENT_LABEL
from agrag.common.data_models.document_run import DOCUMENT_RUN_LABEL
from agrag.common.data_models.graph_record import PENDING_JOB_ID_PROPERTY
from agrag.common.data_models.graph_schema import UNVERIFIED_MATCH
from agrag.common.data_models.relation import QUOTES_PROPERTY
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
    ``state``, ``similarity``, ``verdict``, ``number``, ``content_version``,
    ``recheck`` and ``created_at``.
    """
    return (
        "UNWIND $rows AS row "
        f"MATCH (a:{NODE_IDENTITY_LABEL} {{id: row.entity_id}}), "
        f"(b:{NODE_IDENTITY_LABEL} {{id: row.candidate_id}}) "
        f"MERGE (a)-[u:{UNVERIFIED_MATCH} {{id: row.id}}]->(b) "
        "SET u.asker_id = row.entity_id, u.state = row.state, "
        "u.similarity = row.similarity, u.verdict = row.verdict, "
        "u.number = row.number, u.content_version = row.content_version, "
        "u.recheck = row.recheck, u.created_at = row.created_at, "
        f"u.{PENDING_JOB_ID_PROPERTY} = null "
        "RETURN count(u) AS written"
    )


def match_question_edges_query() -> str:
    """Build Cypher reading the asked pairs that touch the given entities.

    Expects ``$ids``. Returns ``entity_id`` (the one that asks), ``candidate_id``,
    ``state``, ``similarity``, ``verdict``, ``number``, ``content_version`` and
    ``recheck``.
    """
    return (
        _asked_edges() + "AND (a.id IN $ids OR b.id IN $ids) "
        "RETURN a.id AS entity_id, b.id AS candidate_id, u.state AS state, "
        "u.similarity AS similarity, u.verdict AS verdict, u.number AS number, "
        "u.content_version AS content_version, "
        "coalesce(u.recheck, false) AS recheck"
    )


def open_pairs_query() -> str:
    """Build Cypher listing the pending pairs that no re-evaluation marks.

    Takes no parameters. Returns ``id``, ``entity_id``, ``candidate_id``,
    ``similarity``, ``asker_key`` and ``candidate_key`` (the name keys of the two
    ends), ordered by ``id``.
    """
    return (
        _asked_edges() + "AND u.state = 'pending' "
        "AND coalesce(u.recheck, false) = false "
        "RETURN u.id AS id, a.id AS entity_id, b.id AS candidate_id, "
        "u.similarity AS similarity, a.name_key AS asker_key, "
        "b.name_key AS candidate_key ORDER BY id"
    )


def close_pairs_query() -> str:
    """Build Cypher closing stored pending pairs with an answer.

    Expects ``$pairs``, each map with ``id`` and ``verdict``, and
    ``$content_version``. Only pending pairs that no re-evaluation marks change.
    The stored edge stays in place. Returns ``closed``.
    """
    return (
        "UNWIND $pairs AS pair "
        f"MATCH (a:{NODE_IDENTITY_LABEL})-[u:{UNVERIFIED_MATCH}]->"
        f"(b:{NODE_IDENTITY_LABEL}) "
        "WHERE u.id = pair.id AND u.asker_id = a.id "
        f"AND {pending_filter_clause('u')} AND {pending_filter_clause('a')} "
        f"AND {pending_filter_clause('b')} "
        "AND u.state = 'pending' AND coalesce(u.recheck, false) = false "
        "SET u.state = 'answered', u.verdict = pair.verdict, "
        "u.content_version = $content_version "
        "RETURN count(u) AS closed"
    )


def pending_match_questions_query() -> str:
    """Build Cypher listing entities with a re-evaluation pending, most similar first.

    Only pairs that carry the ``recheck`` mark count. Expects ``$limit``. Returns
    ``entity_id``.
    """
    return (
        _asked_edges() + "AND u.state = 'pending' "
        "AND coalesce(u.recheck, false) = true "
        "WITH a.id AS entity_id, max(u.similarity) AS top "
        "ORDER BY top DESC, entity_id LIMIT $limit "
        "RETURN entity_id"
    )


def count_pending_match_questions_query() -> str:
    """Build Cypher counting entities with a pending re-evaluation.

    Only pairs that carry the ``recheck`` mark count. Returns ``remaining``.
    """
    return (
        _asked_edges() + "AND u.state = 'pending' "
        "AND coalesce(u.recheck, false) = true "
        "RETURN count(DISTINCT a.id) AS remaining"
    )


def entity_passages_query() -> str:
    """Build Cypher reading the current passages that mention entities.

    Expects ``$ids``. Returns ``entity_id``, ``chunk_id``, ``text``, ``names``,
    the distinct names of the committed entities with a merge key that the passage
    mentions, and ``previous_text``, the text of the passage directly before it in
    the same document version, or null. Rows are in document order.
    """
    return (
        "UNWIND $ids AS id "
        f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: id}})"
        f"<-[mention:MENTIONED_IN]-(chunk:{NODE_IDENTITY_LABEL}:Chunk) "
        f"MATCH (d:{NODE_IDENTITY_LABEL}:Document)-[p:{HAS_PART}]->(chunk) "
        f"WHERE p.invalid_at IS NULL AND {pending_filter_clause('p')} "
        f"AND {pending_filter_clause('mention')} "
        f"AND {pending_filter_clause('chunk')} AND {pending_filter_clause('n')} "
        f"OPTIONAL MATCH (chunk)-[other_mention:MENTIONED_IN]->"
        f"(other:{NODE_IDENTITY_LABEL}) "
        "WHERE other.merge_key IS NOT NULL "
        f"AND {pending_filter_clause('other_mention')} "
        f"AND {pending_filter_clause('other')} "
        f"OPTIONAL MATCH (d)-[previous_part:{HAS_PART}]->"
        f"(previous:{NODE_IDENTITY_LABEL}:Chunk) "
        "WHERE previous.index = chunk.index - 1 "
        "AND previous_part.invalid_at IS NULL "
        f"AND {pending_filter_clause('previous_part')} "
        f"AND {pending_filter_clause('previous')} "
        "WITH n, chunk, d.document_key AS document_key, chunk.index AS chunk_index, "
        "collect(DISTINCT other.name) AS names, previous.text AS previous_text "
        "RETURN n.id AS entity_id, chunk.id AS chunk_id, chunk.text AS text, names, "
        "previous_text "
        "ORDER BY document_key, chunk_index, chunk_id"
    )


def _visible_mentions(extra: str) -> str:
    """Build the MATCH of mentions that a question may show, with more conditions.

    Binds ``n`` (the entity), ``mention``, ``chunk``, ``p`` and ``d`` (the
    document). Expects ``$waiting``. ``extra`` is appended to the WHERE clause.
    """
    return (
        f"MATCH (n:{NODE_IDENTITY_LABEL})"
        f"<-[mention:MENTIONED_IN]-(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        f"MATCH (d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})-[p:{HAS_PART}]->(chunk) "
        f"WHERE p.invalid_at IS NULL AND {pending_filter_clause('p')} "
        f"AND {pending_filter_clause('mention')} "
        f"AND {pending_filter_clause('chunk')} AND {pending_filter_clause('n')} "
        "AND n.merge_key IS NOT NULL "
        "AND NOT d.document_key IN $waiting " + extra
    )


def unsearched_mentions_query() -> str:
    """Build Cypher reading the visible mentions that no search has covered.

    Expects ``$waiting``, the document keys to leave out. Returns ``entity_id`` and
    ``name_key``, in document order.
    """
    return _visible_mentions("AND NOT coalesce(n.match_searched, false) ") + (
        "RETURN n.id AS entity_id, n.name_key AS name_key "
        "ORDER BY d.document_key, chunk.index, n.id"
    )


def open_name_mentions_query() -> str:
    """Build Cypher reading the mentions of the given names.

    Expects ``$waiting`` and ``$keys``, the name keys. Returns ``entity_id`` and
    ``name_key``, in document order.
    """
    return _visible_mentions("AND n.name_key IN $keys ") + (
        "RETURN n.id AS entity_id, n.name_key AS name_key "
        "ORDER BY d.document_key, chunk.index, n.id"
    )


def open_name_keys_query() -> str:
    """Build Cypher listing the names that have an unplaced visible mention.

    Expects ``$waiting``, the document keys to leave out, and ``$keys``, the name
    keys to look at, or None for every name. A mention is placed when an answered
    question edge joins it to another visible mention with the same name key, in
    either direction. Returns ``name_key``, each name once, for names with at
    least two visible mentions of which one is not placed.
    """
    return _visible_mentions("AND ($keys IS NULL OR n.name_key IN $keys) ") + (
        f"OPTIONAL MATCH (n)-[out:{UNVERIFIED_MATCH}]->(other:{NODE_IDENTITY_LABEL})"
        f"<-[other_mention:MENTIONED_IN]-"
        f"(other_chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL})"
        f"<-[other_part:{HAS_PART}]-(other_doc:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL}) "
        "WHERE out.asker_id = n.id AND out.state = 'answered' "
        "AND other.name_key = n.name_key AND other.merge_key IS NOT NULL "
        "AND NOT other_doc.document_key IN $waiting "
        "AND other_part.invalid_at IS NULL "
        f"AND {pending_filter_clause('out')} AND {pending_filter_clause('other')} "
        f"AND {pending_filter_clause('other_mention')} "
        f"AND {pending_filter_clause('other_chunk')} "
        f"AND {pending_filter_clause('other_part')} "
        f"OPTIONAL MATCH (asker:{NODE_IDENTITY_LABEL})-[inn:{UNVERIFIED_MATCH}]->(n)"
        f"<-[asker_mention:MENTIONED_IN]-"
        f"(asker_chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL})"
        f"<-[asker_part:{HAS_PART}]-(asker_doc:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL}) "
        "WHERE inn.asker_id = asker.id AND inn.state = 'answered' "
        "AND asker.name_key = n.name_key AND asker.merge_key IS NOT NULL "
        "AND NOT asker_doc.document_key IN $waiting "
        "AND asker_part.invalid_at IS NULL "
        f"AND {pending_filter_clause('inn')} AND {pending_filter_clause('asker')} "
        f"AND {pending_filter_clause('asker_mention')} "
        f"AND {pending_filter_clause('asker_chunk')} "
        f"AND {pending_filter_clause('asker_part')} "
        "WITH n.id AS entity_id, n.name_key AS name_key, "
        "count(DISTINCT other.id) + count(DISTINCT asker.id) AS placed "
        "WITH name_key, count(entity_id) AS mentions, "
        "count(CASE WHEN placed = 0 THEN 1 END) AS unplaced "
        "WHERE mentions >= 2 AND unplaced >= 1 "
        "RETURN name_key"
    )


def waiting_documents_query() -> str:
    """Build Cypher listing the documents that still wait.

    A document waits while one of its open chunks is pending extraction, or while
    its run has not completed. Returns ``document_key``.
    """
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})-[p:{HAS_PART}]->"
        f"(c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        "WHERE p.invalid_at IS NULL AND c.llm_state = 'pending' "
        f"AND {pending_filter_clause('p')} AND {pending_filter_clause('c')} "
        "RETURN DISTINCT d.document_key AS document_key "
        "UNION "
        f"MATCH (r:{DOCUMENT_RUN_LABEL}) WHERE r.state <> 'complete' "
        "RETURN DISTINCT r.document_key AS document_key"
    )


def entity_documents_query() -> str:
    """Build Cypher reading the documents with open links to mentions of entities.

    Expects ``$ids``. Returns ``document_key``, each document once.
    """
    return (
        f"MATCH (n:{NODE_IDENTITY_LABEL}) WHERE n.id IN $ids "
        f"MATCH (n)<-[mention:MENTIONED_IN]-(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL})"
        f"<-[p:{HAS_PART}]-(d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL}) "
        f"WHERE p.invalid_at IS NULL AND {pending_filter_clause('p')} "
        f"AND {pending_filter_clause('mention')} "
        f"AND {pending_filter_clause('chunk')} AND {pending_filter_clause('n')} "
        "RETURN DISTINCT d.document_key AS document_key"
    )


def entity_relations_query() -> str:
    """Build Cypher reading the stated relations that touch entities.

    Only relations with quotes and not derived ones count. Expects ``$ids``.
    Returns ``relation_id``, ``relation_type``, ``source_id``, ``target_id``,
    ``source_name``, ``target_name`` and ``quotes``, ordered by relation id.
    """
    return (
        f"MATCH (source:{NODE_IDENTITY_LABEL})-[relation]->"
        f"(target:{NODE_IDENTITY_LABEL}) "
        "WHERE (source.id IN $ids OR target.id IN $ids) "
        "AND source.merge_key IS NOT NULL AND target.merge_key IS NOT NULL "
        f"AND size(coalesce(relation.{QUOTES_PROPERTY}, [])) > 0 "
        "AND NOT coalesce(relation.derived, false) "
        f"AND {pending_filter_clause('relation')} "
        f"AND {pending_filter_clause('source')} "
        f"AND {pending_filter_clause('target')} "
        "RETURN relation.id AS relation_id, type(relation) AS relation_type, "
        "source.id AS source_id, target.id AS target_id, "
        "source.name AS source_name, target.name AS target_name, "
        f"relation.{QUOTES_PROPERTY} AS quotes "
        "ORDER BY relation_id"
    )


def mark_searched_query() -> str:
    """Build Cypher marking entities as searched for different names.

    Expects ``$ids``.
    """
    return (
        f"MATCH (n:{NODE_IDENTITY_LABEL}) WHERE n.id IN $ids "
        "SET n.match_searched = true "
        "RETURN count(n) AS marked"
    )


def alias_matches_query() -> str:
    """Build Cypher finding the entities whose name or alias is another's.

    Names are compared by their name keys, which are case folded and carry the
    entity type. Expects ``$members``, the ids of the asking group, ``$key``, the
    name key of the asking entity, and ``$waiting``, the document keys to leave
    out. Returns ``entity_id``, from the aliases of the members that name an entity
    and from the aliases of entities that name the asking entity. Only entities
    with a visible mention are returned.
    """
    return (
        f"MATCH (m:{NODE_IDENTITY_LABEL}) WHERE m.id IN $members "
        "UNWIND coalesce(m.alias_keys, []) AS alias_key "
        + _visible_mentions("AND n.name_key = alias_key AND NOT n.id IN $members ")
        + "RETURN DISTINCT n.id AS entity_id "
        + "UNION "
        + _visible_mentions(
            "AND NOT n.id IN $members AND $key IN coalesce(n.alias_keys, []) "
        )
        + "RETURN DISTINCT n.id AS entity_id"
    )
