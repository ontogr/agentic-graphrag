"""Read, write, and compare the schema stored in a graph."""

import json
from datetime import UTC, datetime

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.fingerprint import fingerprint_of
from agrag.cypher.stored_schema import (
    STORED_SCHEMA_ID,
    read_stored_schema_query,
    write_stored_schema_query,
)
from agrag.graphdb.base import GraphStore
from agrag.graphdb.errors import GraphStoreConstraintViolationError
from agrag.schema.canonical import dump_schema
from agrag.schema.errors import StaleSchemaError, StoredSchemaMissingError


NO_SCHEMA_FINGERPRINT = "no-schema"
"""Expected fingerprint for a publication that requires no stored schema."""


def stored_schema_fingerprint(schema: GraphSchema) -> str:
    """Hash the published schema, including descriptions and declaration order."""
    return fingerprint_of(dump_schema(schema))


async def read_stored_schema(
    graph_store: GraphStore, *, timeout: float | None = None
) -> GraphSchema | None:
    """Return the schema stored in the graph, or None when none was stored.

    Args:
        graph_store: The store to read the singleton record from.
        timeout: Server-side transaction timeout in seconds. None uses the
            server's default.

    Returns:
        The stored schema, or None when the record does not exist.
    """
    rows = await graph_store.execute_read(
        read_stored_schema_query(), {"id": str(STORED_SCHEMA_ID)}, timeout=timeout
    )
    if not rows or rows[0].get("schema_json") is None:
        return None
    return GraphSchema.model_validate_json(str(rows[0]["schema_json"]))


async def require_stored_schema(
    graph_store: GraphStore, *, timeout: float | None = None
) -> GraphSchema:
    """Return the stored schema, raising when the graph has none.

    Args:
        graph_store: The store to read the singleton record from.
        timeout: Server-side transaction timeout in seconds. None uses the
            server's default.

    Returns:
        The stored schema.

    Raises:
        StoredSchemaMissingError: The graph has no stored schema.
    """
    schema = await read_stored_schema(graph_store, timeout=timeout)
    if schema is None:
        raise StoredSchemaMissingError
    return schema


async def write_stored_schema(
    graph_store: GraphStore,
    schema: GraphSchema,
    *,
    expected_fingerprint: str | None = None,
) -> None:
    """Publish ``schema`` as the graph's current schema.

    The publication is a compare-and-swap against ``expected_fingerprint``.
    A writer that observed a schema publishes only while that schema is still
    stored; a first publication passes no expected fingerprint and creates the
    singleton record. The id uniqueness constraint makes concurrent first
    publications and stale writers fail instead of leaving two records or
    overwriting a newer one.

    Args:
        graph_store: The store that receives the record.
        schema: The schema to store.
        expected_fingerprint: The fingerprint the writer observed, or None for
            a first publication.

    Raises:
        StaleSchemaError: The stored schema no longer matches what the writer
            expected, so the caller must reopen against the current schema.
    """
    fingerprint = stored_schema_fingerprint(schema)
    expected = expected_fingerprint if expected_fingerprint is not None else fingerprint
    parameters = {
        "id": str(STORED_SCHEMA_ID),
        "expected": expected,
        "name": schema.name,
        "version": schema.version,
        "fingerprint": fingerprint,
        "schema_json": json.dumps(dump_schema(schema)),
        "updated_at": datetime.now(UTC).isoformat(),
    }
    try:
        rows = await graph_store.execute_write(write_stored_schema_query(), parameters)
    except GraphStoreConstraintViolationError as exc:
        current = await _current_fingerprint(graph_store)
        raise StaleSchemaError(expected=expected_fingerprint, current=current) from exc
    if not rows or str(rows[0].get("fingerprint")) != fingerprint:
        current = await _current_fingerprint(graph_store)
        raise StaleSchemaError(expected=expected_fingerprint, current=current)


async def _current_fingerprint(graph_store: GraphStore) -> str | None:
    """Return the fingerprint of the stored schema, or None when absent."""
    stored = await read_stored_schema(graph_store)
    return stored_schema_fingerprint(stored) if stored is not None else None


def schema_changes(  # noqa: PLR0912,PLR0915
    stored: GraphSchema, new: GraphSchema
) -> list[str]:
    """Return one line per removal or tightening that ``new`` makes to ``stored``.

    Additions and description edits are not reported. Type, parent, property,
    enum, pattern, cardinality and symmetry changes that narrow what the stored
    schema allows are reported in stored declaration order.

    Args:
        stored: The schema currently stored in the graph.
        new: The schema an ``open`` call was given.

    Returns:
        One line per refused change. Empty when the change is allowed.
    """
    changes: list[str] = []
    old_entities = {entity.label: entity for entity in stored.entities}
    new_entities = {entity.label: entity for entity in new.entities}
    for label, old in old_entities.items():
        current = new_entities.get(label)
        if current is None:
            changes.append(f"entity type '{label}' removed")
            continue
        for parent in old.parents:
            if parent not in current.parents:
                changes.append(f"parent '{parent}' removed from '{label}'")
        for name, spec in old.properties.items():
            declared = current.properties.get(name)
            if declared is None:
                changes.append(f"property '{name}' removed from '{label}'")
                continue
            if declared.type != spec.type:
                changes.append(
                    f"property '{name}' on '{label}' changed type from "
                    f"'{spec.type}' to '{declared.type}'"
                )
            if not spec.required and declared.required:
                changes.append(f"property '{name}' on '{label}' became required")
            if declared.enum is not None:
                if spec.enum is None:
                    changes.append(f"enum added to property '{name}' on '{label}'")
                else:
                    removed = [
                        value for value in spec.enum if value not in declared.enum
                    ]
                    if removed:
                        changes.append(
                            f"enum value(s) {', '.join(removed)} removed from "
                            f"property '{name}' on '{label}'"
                        )
        for name, declared in current.properties.items():
            if name not in old.properties and declared.required:
                changes.append(f"required property '{name}' added to '{label}'")

    old_relations = {relation.label: relation for relation in stored.relations}
    new_relations = {relation.label: relation for relation in new.relations}
    for label, old in old_relations.items():
        current = new_relations.get(label)
        if current is None:
            changes.append(f"relation type '{label}' removed")
            continue
        old_patterns = {tuple(pattern) for pattern in old.patterns}
        new_patterns = {tuple(pattern) for pattern in current.patterns}
        for source, target in sorted(old_patterns - new_patterns):
            changes.append(
                f"pattern ({source}, {target}) removed from relation '{label}'"
            )
        source_before = old.cardinality.max_per_source
        source_after = current.cardinality.max_per_source
        if source_before is None and source_after is not None:
            changes.append(
                f"cardinality limit max_per_source set on relation '{label}'"
            )
        elif (
            source_before is not None
            and source_after is not None
            and source_after < source_before
        ):
            changes.append(
                f"cardinality limit max_per_source lowered on relation '{label}'"
            )
        target_before = old.cardinality.max_per_target
        target_after = current.cardinality.max_per_target
        if target_before is None and target_after is not None:
            changes.append(
                f"cardinality limit max_per_target set on relation '{label}'"
            )
        elif (
            target_before is not None
            and target_after is not None
            and target_after < target_before
        ):
            changes.append(
                f"cardinality limit max_per_target lowered on relation '{label}'"
            )
        if old.symmetric and not current.symmetric:
            changes.append(f"relation '{label}' is no longer symmetric")
    return changes
