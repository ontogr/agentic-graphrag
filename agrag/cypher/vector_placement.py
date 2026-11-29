"""Read and create the graph's immutable vector placement record."""

from uuid import NAMESPACE_OID, uuid5


VECTOR_PLACEMENT_LABEL = "VectorPlacement"
VECTOR_PLACEMENT_ID = uuid5(NAMESPACE_OID, VECTOR_PLACEMENT_LABEL)

# Graph-owned records that say nothing about whether a graph holds vectors.
_NON_CONTENT_LABELS = (
    VECTOR_PLACEMENT_LABEL,
    "StoredSchema",
    "CutoverJob",
    "McpJob",
    "DocumentActivation",
)

_PLACEMENT_RETURN = (
    "RETURN node.store AS store, node.collection_prefix AS collection_prefix, "
    "node.dimensions AS dimensions, node.distance AS distance, "
    "node.embedding_model AS embedding_model, node.probe_vector AS probe_vector"
)


def read_placement_query() -> str:
    """Return the placement record selected by its singleton id."""
    return f"MATCH (node:{VECTOR_PLACEMENT_LABEL} {{id: $id}}) {_PLACEMENT_RETURN}"


def write_placement_query() -> str:
    """Create placement once, preserving an existing concurrent creator's values."""
    return (
        f"MERGE (node:{VECTOR_PLACEMENT_LABEL} {{id: $id}}) "
        "ON CREATE SET node.store = $store, "
        "node.collection_prefix = $collection_prefix, node.dimensions = $dimensions, "
        "node.distance = $distance, node.embedding_model = $embedding_model, "
        "node.probe_vector = $probe_vector, node.created_at = $created_at "
        f"{_PLACEMENT_RETURN}"
    )


def has_content_query() -> str:
    """Return Cypher reporting one node that is not graph-owned metadata.

    The result decides whether a graph may claim a new embedding identity. A
    placement can only be registered on a graph that holds no vectors, so the
    check ignores the schema, job, and placement records the graph writes for
    its own bookkeeping.
    """
    excluded = " OR ".join(f"node:{label}" for label in _NON_CONTENT_LABELS)
    return f"MATCH (node) WHERE NOT ({excluded}) RETURN 1 AS found LIMIT 1"
