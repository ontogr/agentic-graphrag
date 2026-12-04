"""Read and create the graph's immutable vector placement record."""

from uuid import NAMESPACE_OID, uuid5


VECTOR_PLACEMENT_LABEL = "VectorPlacement"
VECTOR_PLACEMENT_ID = uuid5(NAMESPACE_OID, VECTOR_PLACEMENT_LABEL)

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


def claim_legacy_placement_query() -> str:
    """Fill in embedding identity on an older empty graph's placement record.

    The record predates the identity fields. The write only matches a record
    that still lacks both, so a concurrent claim cannot overwrite it.
    """
    return (
        f"MATCH (node:{VECTOR_PLACEMENT_LABEL} {{id: $id}}) "
        "WHERE node.embedding_model IS NULL AND node.probe_vector IS NULL "
        "SET node.embedding_model = $embedding_model, "
        "node.probe_vector = $probe_vector "
        f"{_PLACEMENT_RETURN}"
    )


def graph_vectors_exist_query() -> str:
    """Return Cypher reporting one node that stores an embedding.

    A graph that holds vectors cannot claim an embedding identity it never
    recorded. Schema, job, and placement records carry no embedding, so they
    do not count.
    """
    return "MATCH (node) WHERE node.embedding IS NOT NULL RETURN 1 AS found LIMIT 1"
