"""Cypher builders for external-vector cleanup during Cutover Jobs."""

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.claim import CLAIM_LABEL
from agrag.common.data_models.community import COMMUNITY_LABEL
from agrag.common.data_models.graph_schema import RESERVED_ENTITY_LABELS
from agrag.common.data_models.resolved_entity import RESOLVED_ENTITY_LABEL
from agrag.cypher.entities import NODE_IDENTITY_LABEL


def document_chunk_ids_query() -> str:
    """Build a query returning every chunk id owned by a document."""
    return (
        f"MATCH (chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} "
        "{document_node_id: $document_node_id}) "
        "RETURN chunk.id AS id"
    )


def document_claim_ids_query() -> str:
    """Build a query returning every claim id owned by a document."""
    return (
        f"MATCH (claim:{NODE_IDENTITY_LABEL}:{CLAIM_LABEL} "
        "{document_node_id: $document_node_id}) "
        "RETURN claim.id AS id"
    )


def pending_vector_ids_query() -> str:
    """Build a query returning vector-bearing node ids tagged by one job."""
    structural_labels = RESERVED_ENTITY_LABELS - {NODE_IDENTITY_LABEL}
    excluded = ", ".join(f"'{label}'" for label in sorted(structural_labels))
    return (
        f"MATCH (node:{NODE_IDENTITY_LABEL} {{_pending_job_id: $job_id}}) "
        "WITH node, CASE "
        f"WHEN node:{CHUNK_LABEL} THEN 'chunks' "
        f"WHEN node:{CLAIM_LABEL} THEN 'claims' "
        f"WHEN node:{COMMUNITY_LABEL} THEN 'communities' "
        f"WHEN node:{RESOLVED_ENTITY_LABEL} THEN 'resolved_entities' "
        "ELSE 'entities' END AS kind "
        f"WHERE node:{CHUNK_LABEL} OR node:{CLAIM_LABEL} "
        f"OR node:{COMMUNITY_LABEL} "
        f"OR node:{RESOLVED_ENTITY_LABEL} OR any(label IN labels(node) "
        f"WHERE NOT label IN [{excluded}]) "
        "RETURN node.id AS id, kind"
    )
