"""Cypher for claim reads and claim lifecycle deletes.

A claim is visible exactly when the chunk that owns it is visible to passage
search. The owner clause copies the chunk visibility used by ``evidence.py``
and also applies the pending filter to the ``HAS_CLAIM`` edge and the claim.
"""

from typing import Literal

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.claim import CLAIM_ABOUT, CLAIM_LABEL, HAS_CLAIM
from agrag.common.data_models.document import DOCUMENT_LABEL
from agrag.common.data_models.structure import HAS_PART
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL, validate_identifier
from agrag.cypher.evidence import chunk_fields


_CLAIM = validate_identifier(CLAIM_LABEL)
_CHUNK = validate_identifier(CHUNK_LABEL)
_DOCUMENT = validate_identifier(DOCUMENT_LABEL)
_HAS_PART = validate_identifier(HAS_PART)
_HAS_CLAIM = validate_identifier(HAS_CLAIM)
_CLAIM_ABOUT = validate_identifier(CLAIM_ABOUT)

# ``rtrim`` keeps these, and Python counts them as white space.
_OTHER_SPACES = "\x85\xa0\u2007\u202f"
_EMBEDDING = ", claim.embedding AS embedding"


def _claim_columns(*, bodies: bool = True) -> str:
    """Return the columns of a claim row.

    Without ``bodies`` the text of the passage and the vector of the claim are left
    out, and ``words_end`` gives for each cited span where the words before it end. See
    ``chunk_fields``.
    """
    words = "left(chunk.text, start)"
    for space in _OTHER_SPACES:
        words = f"replace({words}, '{space}', ' ')"
    words_end = (
        ""
        if bodies
        else f"[start IN claim.span_starts | size(rtrim({words}))] AS words_end, "
    )
    return (
        "claim.id AS claim_id, claim.text AS text, claim.polarity AS polarity, "
        "claim.modality AS modality, claim.span_starts AS span_starts, "
        f"claim.span_ends AS span_ends, {words_end}"
        f"{chunk_fields('chunk', bodies=bodies)} AS chunk, "
        "document.document_key AS document_key, part.version_id AS version_id, "
        "document.title AS title, "
        "document.published_at AS published_at, entity_ids, holder_id"
    )


def _visible_claims_clause() -> str:
    """Return the match that keeps only claims whose owning chunk is visible.

    Expects ``claim`` in scope and binds ``chunk`` and ``document``. The
    passage checks match ``evidence.py``: an open ``HAS_PART`` edge from a
    committed document, a current content hash, and a document in scope.
    """
    return (
        f"MATCH (chunk:{NODE_IDENTITY_LABEL}:{_CHUNK})-[owns:{_HAS_CLAIM}]->(claim) "
        f"WHERE {pending_filter_clause('owns')} "
        f"AND {pending_filter_clause('claim')} "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{_DOCUMENT})"
        f"-[part:{_HAS_PART}]->(chunk) "
        "WHERE document.id = chunk.document_node_id AND part.invalid_at IS NULL "
        "AND ($all_documents OR chunk.document_node_id IN $scope_ids) "
        "AND chunk.content_hash = document.current_content_hash "
        f"AND {pending_filter_clause('chunk')} "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
    )


def _claim_links_clause() -> str:
    """Return the subqueries that add ``entity_ids`` and ``holder_id``.

    Expects ``claim`` in scope. Each subquery returns one row per claim. The
    entity ids are sorted, and ``holder_id`` is null when no holder is linked.
    """
    return (
        "CALL { WITH claim "
        f"MATCH (claim)-[about:{_CLAIM_ABOUT}]->(entity:{NODE_IDENTITY_LABEL}) "
        f"WHERE about.about = true AND {pending_filter_clause('about')} "
        f"AND {pending_filter_clause('entity')} "
        "WITH entity ORDER BY entity.id "
        "RETURN collect(entity.id) AS entity_ids } "
        "CALL { WITH claim "
        f"MATCH (claim)-[holds:{_CLAIM_ABOUT}]->(holder:{NODE_IDENTITY_LABEL}) "
        f"WHERE holds.holder = true AND {pending_filter_clause('holds')} "
        f"AND {pending_filter_clause('holder')} "
        "RETURN min(holder.id) AS holder_id } "
    )


def claims_about_entities_query(
    *, role: Literal["about", "holder"] = "about", bodies: bool = True
) -> str:
    """Build the query that returns visible claims about the given entities.

    A claim qualifies when it has a ``CLAIM_ABOUT`` edge with the flag of ``role``
    true to one of the entities. Pending entities and edges are left out.

    Args:
        role: ``about`` for the claims about the entities, ``holder`` for the claims
            that the entities hold.
        bodies: Whether to return the text of the owning passages and the vectors.

    Returns:
        Parameterized Cypher expecting $entity_ids, $limit, $scope_ids and
        $all_documents. Each row is a visible claim with ``claim_id``, ``text``,
        ``polarity``, ``modality``, ``span_starts``, ``span_ends``, ``chunk`` (the
        owning chunk, shaped like ``evidence.py`` chunk rows), ``document_key``,
        ``version_id``, ``title``, ``published_at``, ``entity_ids`` (sorted ids of
        the entities the claim is about) and ``holder_id``. With ``bodies`` it
        also has the ``embedding`` of the claim, and without it ``words_end``. Rows
        are ordered by ``claim_id`` and capped at $limit.
    """
    return (
        "UNWIND $entity_ids AS entity_id "
        f"MATCH (entity:{NODE_IDENTITY_LABEL} {{id: entity_id}}) "
        f"WHERE {pending_filter_clause('entity')} "
        f"MATCH (claim:{NODE_IDENTITY_LABEL}:{_CLAIM})"
        f"-[about:{_CLAIM_ABOUT}]->(entity) "
        f"WHERE about.{role} = true AND {pending_filter_clause('about')} "
        f"AND {pending_filter_clause('claim')} "
        "WITH DISTINCT claim "
        + _visible_claims_clause()
        + _claim_links_clause()
        + f"RETURN {_claim_columns(bodies=bodies)}{_EMBEDDING if bodies else ''} "
        "ORDER BY claim_id LIMIT $limit"
    )


def claims_by_id_query(*, bodies: bool = True) -> str:
    """Build the query that returns visible claims by id.

    Args:
        bodies: Whether to return the text of the owning passages and the vectors.

    Returns:
        Parameterized Cypher expecting $claim_ids, $scope_ids and
        $all_documents. The rows have the columns of
        ``claims_about_entities_query``. Claims that are missing or not visible
        give no row. Rows are ordered by ``claim_id``.
    """
    return (
        "UNWIND $claim_ids AS wanted_id "
        f"MATCH (claim:{NODE_IDENTITY_LABEL}:{_CLAIM} {{id: wanted_id}}) "
        "WITH claim "
        + _visible_claims_clause()
        + _claim_links_clause()
        + f"RETURN {_claim_columns(bodies=bodies)}{_EMBEDDING if bodies else ''} "
        "ORDER BY claim_id"
    )


def claims_of_chunks_query() -> str:
    """Build the query that returns the visible claims that some chunks own.

    Returns:
        Parameterized Cypher expecting $chunk_ids, $scope_ids and $all_documents. The
        rows are those of ``claims_by_id_query``, without the text of the passages.
    """
    return (
        "UNWIND $chunk_ids AS chunk_id "
        f"MATCH (:{NODE_IDENTITY_LABEL}:{_CHUNK} {{id: chunk_id}})"
        f"-[:{_HAS_CLAIM}]->(claim:{NODE_IDENTITY_LABEL}:{_CLAIM}) "
        "WITH DISTINCT claim "
        + _visible_claims_clause()
        + _claim_links_clause()
        + f"RETURN {_claim_columns(bodies=False)} "
        "ORDER BY claim_id"
    )


def visible_claims_query() -> str:
    """Build the query that returns every visible claim in scope.

    Returns:
        Parameterized Cypher expecting $scope_ids and $all_documents. The rows are
        those of ``claims_by_id_query``.
    """
    return (
        f"MATCH (claim:{NODE_IDENTITY_LABEL}:{_CLAIM}) "
        "WITH claim "
        + _visible_claims_clause()
        + _claim_links_clause()
        + f"RETURN {_claim_columns()}{_EMBEDDING} "
        "ORDER BY claim_id"
    )


def delete_chunk_claims_query() -> str:
    """Build the query that deletes the committed claims of some open chunks.

    The chunks must be open and committed edges of the document. Claims and
    ``HAS_CLAIM`` edges that carry a pending tag are kept, so an in-flight job
    keeps its own claims. Deleting a claim also removes its ``CLAIM_ABOUT``
    edges.

    Returns:
        Parameterized Cypher expecting $document_node_id and $chunk_ids (a list
        of chunk id strings). Returns ``removed_ids``, the ids of the claims
        deleted, or an empty list when none matched.
    """
    return (
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{_DOCUMENT} "
        "{id: $document_node_id})"
        f"-[part:{_HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{_CHUNK})"
        f"-[owns:{_HAS_CLAIM}]->(claim:{NODE_IDENTITY_LABEL}:{_CLAIM}) "
        "WHERE chunk.id IN $chunk_ids AND part.invalid_at IS NULL "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
        f"AND {pending_filter_clause('owns')} "
        f"AND {pending_filter_clause('claim')} "
        "WITH DISTINCT claim, claim.id AS claim_id "
        "DETACH DELETE claim RETURN collect(claim_id) AS removed_ids"
    )


# A committed claim of a document's chunk is replaced when the chunk's edge is
# closed, or when the chunk is not kept open by the commit that replaces it.
_REPLACED_CLAIM_MATCH = (
    f"MATCH (document:{NODE_IDENTITY_LABEL}:{_DOCUMENT} "
    "{id: $document_node_id})"
    f"-[part:{_HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{_CHUNK})"
    f"-[owns:{_HAS_CLAIM}]->(claim:{NODE_IDENTITY_LABEL}:{_CLAIM}) "
    "WHERE (part.invalid_at IS NOT NULL OR NOT chunk.id IN $keep_node_ids) "
    f"AND {pending_filter_clause('document')} "
    f"AND {pending_filter_clause('part')} "
    f"AND {pending_filter_clause('chunk')} "
    f"AND {pending_filter_clause('owns')} "
    f"AND {pending_filter_clause('claim')} "
)


def replaced_claim_ids_query() -> str:
    """Build the query that returns the committed claims a replacement retires.

    Uses the same condition as ``delete_replaced_claims_query``, so the vectors
    read before the commit are the ones the commit deletes.

    Returns:
        Parameterized Cypher expecting $document_node_id and $keep_node_ids (a
        list of node id strings). Each row has ``id``, the id of a claim.
    """
    return _REPLACED_CLAIM_MATCH + "RETURN DISTINCT claim.id AS id"


def delete_replaced_claims_query() -> str:
    """Build the query that deletes the committed claims a replacement retires.

    A replacement closes the chunks of the old version. Claims of those chunks
    are removed with their edges, so a version that comes back does not bring them
    with it. Claims of chunks that stay open, and claims tagged by the in-flight
    job, are kept. Safe to run again.

    Returns:
        Parameterized Cypher expecting $document_node_id and $keep_node_ids (a
        list of node id strings). Returns ``removed_ids``, the ids of the claims
        deleted, or an empty list when none matched.
    """
    return (
        _REPLACED_CLAIM_MATCH + "WITH DISTINCT claim, claim.id AS claim_id "
        "DETACH DELETE claim RETURN collect(claim_id) AS removed_ids"
    )


def purge_document_claims_query() -> str:
    """Build the query that deletes every claim of a document.

    Matches on ``document_node_id``, so claims of every version and claims of
    pending jobs are removed. Detach deletion also removes their edges.

    Returns:
        Parameterized Cypher expecting $document_node_id. Returns
        ``removed_ids``, the ids of the claims deleted, or an empty list when
        none matched.
    """
    return (
        f"MATCH (claim:{NODE_IDENTITY_LABEL}:{_CLAIM}) "
        "WHERE claim.document_node_id = $document_node_id "
        "WITH claim, claim.id AS claim_id "
        "DETACH DELETE claim RETURN collect(claim_id) AS removed_ids"
    )


def committed_chunk_claim_ids_query() -> str:
    """Build the query that returns the committed claim ids of some chunks.

    Only claims and ``HAS_CLAIM`` edges without a pending tag match, so the
    claims an in-flight job wrote are left out.

    Returns:
        Parameterized Cypher expecting $document_node_id and $chunk_ids (a list
        of chunk id strings). Each row has ``id``, the id of a claim.
    """
    return (
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{_DOCUMENT} "
        "{id: $document_node_id})"
        f"-[part:{_HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{_CHUNK})"
        f"-[owns:{_HAS_CLAIM}]->(claim:{NODE_IDENTITY_LABEL}:{_CLAIM}) "
        "WHERE chunk.id IN $chunk_ids AND part.invalid_at IS NULL "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
        f"AND {pending_filter_clause('owns')} "
        f"AND {pending_filter_clause('claim')} "
        "RETURN DISTINCT claim.id AS id"
    )
