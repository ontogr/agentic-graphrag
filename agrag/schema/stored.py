"""Read, write, and compare the schema stored in a graph."""

import json
from datetime import UTC, datetime

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.schema_fingerprint import schema_fingerprint
from agrag.cypher.stored_schema import (
    STORED_SCHEMA_ID,
    read_stored_schema_query,
    write_stored_schema_query,
)
from agrag.graphdb.base import GraphStore
from agrag.schema.canonical import dump_schema
from agrag.schema.errors import StoredSchemaMissingError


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


async def write_stored_schema(graph_store: GraphStore, schema: GraphSchema) -> None:
    """Store ``schema`` as the graph's current schema.

    The write always replaces the record, so descriptions and ``updated_at``
    stay current on every open.

    Args:
        graph_store: The store that receives the record.
        schema: The schema to store.
    """
    await graph_store.execute_write(
        write_stored_schema_query(),
        {
            "id": str(STORED_SCHEMA_ID),
            "name": schema.name,
            "version": schema.version,
            "fingerprint": schema_fingerprint(schema),
            "schema_json": json.dumps(dump_schema(schema)),
            "updated_at": datetime.now(UTC).isoformat(),
        },
    )


def schema_changes(stored: GraphSchema, new: GraphSchema) -> list[str]:  # noqa: PLR0912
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
            if spec.enum is not None:
                if declared.enum is None:
                    changes.append(f"enum removed from property '{name}' on '{label}'")
                else:
                    removed = [
                        value for value in spec.enum if value not in declared.enum
                    ]
                    if removed:
                        changes.append(
                            f"enum value(s) {', '.join(removed)} removed from "
                            f"property '{name}' on '{label}'"
                        )
            elif declared.enum is not None:
                changes.append(f"enum added to property '{name}' on '{label}'")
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
        for side in ("max_per_source", "max_per_target"):
            before = getattr(old.cardinality, side)
            after = getattr(current.cardinality, side)
            if before is None and after is not None:
                changes.append(f"cardinality limit {side} set on relation '{label}'")
            elif before is not None and after is not None and after < before:
                changes.append(
                    f"cardinality limit {side} lowered on relation '{label}'"
                )
        if old.symmetric and not current.symmetric:
            changes.append(f"relation '{label}' is no longer symmetric")
    return changes
