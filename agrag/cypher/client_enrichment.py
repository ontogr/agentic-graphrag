"""Cypher builders for client match, description and report work.

Every statement is parameterized. Multi-line Cypher stays here so callers
pass typed values instead of assembling query text.
"""

from agrag.common.data_models.community import COMMUNITY_LABEL
from agrag.common.data_models.graph_record import PENDING_JOB_ID_PROPERTY
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL


def write_unverified_matches_query() -> str:
    """Build Cypher storing undecided entity pairs for client verification.

    Expects ``$pairs`` with ``id``, ``entity_a_id``, ``entity_b_id``, ``similarity``,
    ``comparator`` and ``created_at``, plus an optional ``$job_id``. An existing
    edge keeps its state, so a later ingestion run cannot reset a verdict.
    When ``$reopen_uncertain`` is true, an explicit reevaluation reopens an
    uncertain answer and clears its client result.
    """
    return (
        "UNWIND $pairs AS pair "
        f"MATCH (a:{NODE_IDENTITY_LABEL} {{id: pair.entity_a_id}}), "
        f"(b:{NODE_IDENTITY_LABEL} {{id: pair.entity_b_id}}) "
        "MERGE (a)-[u:UNVERIFIED_MATCH {id: pair.id}]->(b) "
        "ON CREATE SET u.state = 'pending', u.similarity = pair.similarity, "
        "u.comparator = pair.comparator, u.created_at = pair.created_at, "
        f"u.{PENDING_JOB_ID_PROPERTY} = $job_id "
        "ON MATCH SET u += CASE WHEN $reopen_uncertain AND u.state = 'checked' "
        "AND u.verdict = 'uncertain' THEN {state: 'pending', verdict: null, "
        "reasoning: null, checked_at: null} ELSE {} END "
        "RETURN count(u) AS written"
    )


def pending_match_pairs_query() -> str:
    """Build Cypher listing pending pairs, highest similarity first.

    Expects ``$limit``. Returns ``pair_id``, ``entity_a_id``, ``entity_b_id`` and
    ``similarity``.
    """
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})-[u:UNVERIFIED_MATCH]->"
        f"(b:{NODE_IDENTITY_LABEL}) "
        f"WHERE u.state = 'pending' AND {pending_filter_clause('u')} "
        f"AND {pending_filter_clause('a')} AND {pending_filter_clause('b')} "
        "WITH a, b, u ORDER BY u.similarity DESC LIMIT $limit "
        "RETURN u.id AS pair_id, a.id AS entity_a_id, b.id AS entity_b_id, "
        "u.similarity AS similarity"
    )


def count_pending_match_pairs_query() -> str:
    """Build Cypher counting pending pairs a client has not yet checked.

    Returns ``remaining``.
    """
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})-[u:UNVERIFIED_MATCH]->"
        f"(b:{NODE_IDENTITY_LABEL}) "
        f"WHERE u.state = 'pending' AND {pending_filter_clause('u')} "
        f"AND {pending_filter_clause('a')} AND {pending_filter_clause('b')} "
        "RETURN count(u) AS remaining"
    )


def count_pending_descriptions_query() -> str:
    """Build Cypher counting entities whose description awaits a summary.

    Returns ``remaining``.
    """
    return (
        f"MATCH (e:{NODE_IDENTITY_LABEL}) "
        f"WHERE e.description_state = 'pending' AND {pending_filter_clause('e')} "
        "RETURN count(e) AS remaining"
    )


def count_pending_communities_query() -> str:
    """Build Cypher counting communities whose report a client should write.

    Returns ``remaining``.
    """
    return (
        f"MATCH (c:{COMMUNITY_LABEL}) "
        "WHERE c.report_source = 'pending' "
        "RETURN count(c) AS remaining"
    )


def unverified_match_by_id_query() -> str:
    """Build Cypher reading one pair's current state and endpoints.

    Expects ``$pair_id``. Returns no row when either endpoint no longer
    exists, which makes the item stale.
    """
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})"
        "-[u:UNVERIFIED_MATCH {id: $pair_id}]->"
        f"(b:{NODE_IDENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('u')} "
        f"AND {pending_filter_clause('a')} AND {pending_filter_clause('b')} "
        "RETURN u.id AS pair_id, u.state AS state, u.similarity AS similarity, "
        "u.verdict AS verdict, u.reasoning AS reasoning, "
        "a.id AS entity_a_id, b.id AS entity_b_id"
    )


def set_unverified_match_state_query() -> str:
    """Build Cypher closing one pending pair with a client verdict.

    Expects ``$pair_id``, ``$verdict``, ``$reasoning`` and ``$checked_at``.
    Returns ``updated``, which is zero when the pair is already checked.
    """
    return (
        "MATCH ()-[u:UNVERIFIED_MATCH {id: $pair_id}]->() "
        f"WHERE u.state = 'pending' AND {pending_filter_clause('u')} "
        "SET u.state = 'checked', u.verdict = $verdict, "
        "u.reasoning = $reasoning, u.checked_at = $checked_at "
        "RETURN count(u) AS updated"
    )


def pending_description_entities_query() -> str:
    """Build Cypher listing entities with a description awaiting a summary.

    Expects ``$limit``. Returns ``entity_id``, ``name`` and
    ``description_sources``.
    """
    return (
        f"MATCH (e:{NODE_IDENTITY_LABEL}) "
        f"WHERE e.description_state = 'pending' AND {pending_filter_clause('e')} "
        "WITH e ORDER BY e.id LIMIT $limit "
        "RETURN e.id AS entity_id, e.name AS name, "
        "e.description_sources AS description_sources"
    )


def description_sources_by_id_query() -> str:
    """Build Cypher reading one entity's pending description sources.

    Expects ``$entity_id``. Returns no row when the entity is gone.
    """
    return (
        f"MATCH (e:{NODE_IDENTITY_LABEL} {{id: $entity_id}}) "
        f"WHERE {pending_filter_clause('e')} "
        "RETURN e.id AS entity_id, e.name AS name, "
        "e.description_state AS state, e.description_sources AS sources, "
        "e.description AS description"
    )


def apply_description_summary_query(vector_value: str) -> str:
    """Build Cypher applying a summary and its embedding to the expected sources.

    Expects ``$entity_id``, ``$expected_sources``, ``$description`` and
    ``$vector``. Returns ``updated``, which is zero for a stale or repeated item.

    Args:
        vector_value: The Cypher expression stored in the embedding property,
            built from ``$vector`` with ``GraphStore.vector_value``.
    """
    return (
        f"MATCH (e:{NODE_IDENTITY_LABEL} {{id: $entity_id}}) "
        "WHERE e.description_state = 'pending' "
        "AND e.description_sources = $expected_sources "
        "SET e.description = $description, e.description_state = 'summarized', "
        f"e.embedding = {vector_value} "
        "RETURN count(e) AS updated"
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


def lock_pair_inputs_query() -> str:
    """Build Cypher locking the two entities a match verdict is about.

    Expects ``$ids``. Returns ``locked``, the number of entities found.
    """
    return (
        f"MATCH (n:{NODE_IDENTITY_LABEL}) WHERE n.id IN $ids "
        "SET n.id = n.id RETURN count(n) AS locked"
    )
