"""Cypher builders for the graph's stored schema record and parent labels."""

from uuid import NAMESPACE_OID, uuid5

from agrag.cypher.entities import validate_identifier


STORED_SCHEMA_LABEL = "StoredSchema"
STORED_SCHEMA_ID = uuid5(NAMESPACE_OID, STORED_SCHEMA_LABEL)


def read_stored_schema_query() -> str:
    """Return the query reading the singleton stored schema record."""
    return (
        f"MATCH (node:{STORED_SCHEMA_LABEL} {{id: $id}}) "
        "RETURN node.schema_json AS schema_json"
    )


def read_stored_fingerprint_query() -> str:
    """Return the query reading the fingerprint of the stored schema record.

    Returns no row when the graph has no stored schema.
    """
    return (
        f"MATCH (node:{STORED_SCHEMA_LABEL} {{id: $id}}) "
        "RETURN node.fingerprint AS fingerprint"
    )


def write_stored_schema_query() -> str:
    """Return the query publishing a schema against the expected fingerprint.

    ``$expected`` is the fingerprint the writer observed, or the new
    fingerprint on a first publication. ``MERGE`` matches the record only when
    its fingerprint is still the expected one; any other state makes it create
    a second record with the same id, which the uniqueness constraint refuses.
    The returned fingerprint lets the caller confirm what was published.

    Returns:
        Parameterized Cypher expecting ``id``, ``expected``, ``name``,
        ``version``, ``fingerprint``, ``schema_json`` and ``updated_at``.
    """
    return (
        f"MERGE (node:{STORED_SCHEMA_LABEL} "
        "{id: $id, fingerprint: $expected}) "
        "SET node.name = $name, node.version = $version, "
        "node.fingerprint = $fingerprint, node.schema_json = $schema_json, "
        "node.updated_at = $updated_at "
        "RETURN node.fingerprint AS fingerprint"
    )


def add_parent_label_query(parent: str, child: str) -> str:
    """Return the query adding ``parent`` to existing nodes of ``child``.

    Only nodes with a merge key are children written by the entity pipeline.
    Nodes that already carry the label are not matched, so repeating the query
    writes and locks nothing.

    Args:
        parent: The newly declared parent label.
        child: The child type that declared it.

    Returns:
        A parameterized Cypher write query with no parameters.

    Raises:
        ValueError: Either label is not a safe identifier.
    """
    safe_parent = validate_identifier(parent)
    safe_child = validate_identifier(child)
    return (
        f"MATCH (node:{safe_child}) "
        f"WHERE node.merge_key IS NOT NULL AND NOT node:{safe_parent} "
        f"SET node:{safe_parent}"
    )
