"""Cypher for claim lifecycle deletes."""

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.claim import CLAIM_LABEL, HAS_CLAIM
from agrag.common.data_models.document import DOCUMENT_LABEL
from agrag.common.data_models.structure import HAS_PART
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL, validate_identifier


_CLAIM = validate_identifier(CLAIM_LABEL)
_CHUNK = validate_identifier(CHUNK_LABEL)
_DOCUMENT = validate_identifier(DOCUMENT_LABEL)
_HAS_PART = validate_identifier(HAS_PART)
_HAS_CLAIM = validate_identifier(HAS_CLAIM)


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
