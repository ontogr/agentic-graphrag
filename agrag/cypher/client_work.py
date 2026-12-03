"""Cypher builders for work an MCP client's model performs.

Every statement is parameterized and runs on both supported backends. The
builders here cover chunk extraction, the first kind of client work. Later
kinds add their own builders in this module.
"""

from agrag.common.data_models.candidate import CANDIDATE_LABEL, EVIDENCED_BY
from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.document import DOCUMENT_LABEL
from agrag.common.data_models.graph_record import PENDING_JOB_ID_PROPERTY
from agrag.common.data_models.structure import HAS_PART
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL


def pending_chunks_query() -> str:
    """Return one page of pending extraction chunks, weakest first."""
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})-"
        f"[p:{HAS_PART}]->(c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        f"WHERE p.invalid_at IS NULL AND c.llm_state = 'pending' "
        f"AND {pending_filter_clause('p')} AND {pending_filter_clause('c')} "
        "WITH d, c ORDER BY c.llm_rank_group, c.llm_rank_score LIMIT $limit "
        "RETURN c.id AS chunk_id, c.text AS text, c.content_hash AS content_hash, "
        "c.extraction_fingerprint AS extraction_fingerprint, "
        "c.schema_fingerprint AS schema_fingerprint, "
        "c.local_result AS local_result, d.document_key AS document_key"
    )


def chunk_work_query() -> str:
    """Return the work and stamps of chunks still attached to open documents."""
    return (
        f"MATCH (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        "WHERE c.id IN $chunk_ids "
        f"AND {pending_filter_clause('c')} "
        f"MATCH (d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})-"
        f"[p:{HAS_PART}]->(c) "
        "WHERE p.invalid_at IS NULL "
        f"AND {pending_filter_clause('p')} "
        "RETURN c.id AS chunk_id, c.document_node_id AS document_node_id, "
        "c.text AS text, c.provenance AS provenance, "
        "c.content_hash AS content_hash, "
        "c.extraction_fingerprint AS extraction_fingerprint, "
        "c.schema_fingerprint AS schema_fingerprint, "
        "c.llm_state AS llm_state, c.llm_rank_group AS llm_rank_group, "
        "c.llm_rank_score AS llm_rank_score, c.local_result AS local_result, "
        "c.client_result AS client_result, c.client_model AS client_model, "
        "c.client_prompt AS client_prompt, d.document_key AS document_key"
    )


def count_pending_chunks_query() -> str:
    """Return how many chunks in open documents still carry pending work."""
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})-"
        f"[p:{HAS_PART}]->(c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        f"WHERE p.invalid_at IS NULL AND c.llm_state = 'pending' "
        f"AND {pending_filter_clause('p')} AND {pending_filter_clause('c')} "
        "RETURN count(DISTINCT c) AS remaining"
    )


def set_chunk_llm_work_query() -> str:
    """Write one chunk's language work state in the job's commit transaction."""
    return (
        "UNWIND $items AS item "
        f"MATCH (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: item.chunk_id}}) "
        "SET c.llm_state = item.state, c.llm_rank_group = item.rank_group, "
        "c.llm_rank_score = item.rank_score, c.local_result = item.local_result, "
        "c.client_result = item.client_result, c.client_model = item.client_model, "
        "c.client_prompt = item.client_prompt"
    )


def chunk_entity_ids_query() -> str:
    """Return the ids of the entities a set of chunks mentions."""
    return (
        f"MATCH (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL})-[:MENTIONED_IN]->"
        f"(e:{NODE_IDENTITY_LABEL}) "
        "WHERE c.id IN $chunk_ids "
        "RETURN DISTINCT e.id AS entity_id"
    )


def chunk_client_results_query() -> str:
    """Return applied client results for the open chunks of one document."""
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} "
        f"{{id: $document_node_id}})-[p:{HAS_PART}]->"
        f"(c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        f"WHERE p.invalid_at IS NULL AND {pending_filter_clause('p')} "
        f"AND {pending_filter_clause('c')} AND c.client_result IS NOT NULL "
        "RETURN c.id AS chunk_id, c.content_hash AS content_hash, "
        "c.client_result AS client_result, c.client_model AS client_model, "
        "c.client_prompt AS client_prompt, c.llm_rank_group AS rank_group, "
        "c.llm_rank_score AS rank_score, c.local_result AS local_result"
    )


def delete_chunk_candidates_query() -> str:
    """Delete pending candidates whose only evidence is in the given chunks."""
    return (
        f"MATCH (chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        "WHERE chunk.id IN $chunk_ids "
        f"MATCH (candidate:{CANDIDATE_LABEL})-[:{EVIDENCED_BY}]->(chunk) "
        f"WHERE candidate.state = 'pending' "
        f"AND candidate.{PENDING_JOB_ID_PROPERTY} IS NULL "
        "WITH collect(DISTINCT candidate) AS stale "
        "FOREACH (candidate IN stale | DETACH DELETE candidate) "
        "RETURN size(stale) AS removed"
    )
