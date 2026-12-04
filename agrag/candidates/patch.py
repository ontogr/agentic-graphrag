"""Plan and serialize deterministic candidate schema patches."""

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml

from agrag.common.data_models.candidate import CandidateRecord
from agrag.common.data_models.candidate_review import (
    PatchBase,
    PatchProperty,
    SchemaPatch,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.schema_fingerprint import schema_fingerprint
from agrag.cypher.candidate_review import (
    entity_labels_query,
    load_candidates_query,
    select_candidate_ids_query,
)
from agrag.graphdb.base import GraphStore
from agrag.schema.canonical import dump_schema
from agrag.schema.loader import load_schema


@dataclass
class _EndpointPairs:
    pairs: set[tuple[str, str]] = field(default_factory=set)


def endpoint_type(labels: Sequence[str], schema: GraphSchema) -> str | None:
    """Select the most specific declared type among an entity's labels.

    If multiple leaf types remain, the alphabetically first label is returned.

    Args:
        labels: Labels attached to an entity.
        schema: Schema that declares entity types and their ancestry.

    Returns:
        Selected schema type, or ``None`` when no label is declared.
    """
    declared = {entity.label for entity in schema.entities}
    present = [label for label in labels if label in declared]
    leaves = [
        label
        for label in present
        if not any(
            label in schema.ancestors(other) for other in present if other != label
        )
    ]
    return min(leaves) if leaves else None


def declares_property(schema: GraphSchema, entity_label: str, name: str) -> bool:
    """Check whether an entity type directly declares a property.

    Args:
        schema: Schema containing entity definitions.
        entity_label: Entity type to check.
        name: Property name to find.

    Returns:
        Whether the entity type directly defines the property.
    """
    entity = next(
        (entity for entity in schema.entities if entity.label == entity_label), None
    )
    return entity is not None and name in entity.properties


def plan_patch(
    records: Sequence[CandidateRecord],
    *,
    schema: GraphSchema,
    labels_by_entity: Mapping[str, Sequence[str]],
    base: PatchBase,
    created_at: datetime,
    type_descriptions: Mapping[str, Mapping[str, str]] | None = None,
) -> SchemaPatch:
    """Plan sorted schema additions and evidence from candidate records.

    Records with unresolved endpoints are excluded. Entity, relation, and
    property changes already covered by the schema are omitted. A stable patch
    identifier is derived from the base fingerprint and included record ids.

    Args:
        records: Candidate records considered for inclusion.
        schema: Current schema used to identify existing definitions.
        labels_by_entity: Graph labels keyed by entity id.
        base: Name, version, and fingerprint of the base schema.
        created_at: Timestamp recorded in the resulting patch.
        type_descriptions: Descriptions keyed by entity or relation label.

    Returns:
        Patch with sorted additions, evidence totals, and included candidate ids.
    """
    entity_labels = {entity.label for entity in schema.entities}
    relation_labels = {relation.label for relation in schema.relations}
    evidence: dict[str, int] = {}
    entities: set[str] = set()
    new_relations: dict[str, _EndpointPairs] = {}
    widened: dict[str, _EndpointPairs] = {}
    properties: dict[tuple[str, str], PatchProperty] = {}
    planned: list[str] = []
    descriptions = {
        kind: {
            label: description[:500]
            for label, description in values.items()
            if description.strip()
        }
        for kind, values in (type_descriptions or {}).items()
    }

    def add_evidence(key: str, count: int) -> None:
        evidence[key] = evidence.get(key, 0) + count

    for record in sorted(
        records, key=lambda item: (item.kind, item.label, str(item.id))
    ):
        if record.kind == "entity":
            if record.label not in entity_labels:
                entities.add(record.label)
                add_evidence(f"entity:{record.label}", record.sighting_count)
            planned.append(str(record.id))
            continue
        source = (
            endpoint_type(
                labels_by_entity.get(str(record.source_entity_id), ()), schema
            )
            if record.source_entity_id
            else record.source_label
        )
        if source is None:
            continue
        if record.kind == "property":
            if not declares_property(schema, source, record.label):
                properties.setdefault(
                    (source, record.label),
                    PatchProperty(entity=source, name=record.label),
                )
                add_evidence(f"property:{source}.{record.label}", record.sighting_count)
            planned.append(str(record.id))
            continue
        target = (
            endpoint_type(
                labels_by_entity.get(str(record.target_entity_id), ()), schema
            )
            if record.target_entity_id
            else record.target_label
        )
        if target is None:
            continue
        planned.append(str(record.id))
        if record.label not in relation_labels:
            new_relations.setdefault(record.label, _EndpointPairs()).pairs.add(
                (source, target)
            )
        elif not schema.allows(record.label, source, target):
            widened.setdefault(record.label, _EndpointPairs()).pairs.add(
                (source, target)
            )
        else:
            continue
        add_evidence(f"relation:{record.label}", record.sighting_count)

    ids = sorted(planned)
    payload = json.dumps({"base": base.fingerprint, "ids": ids}, sort_keys=True)
    patch_id = hashlib.sha256(payload.encode()).hexdigest()[:16]
    relations: list[dict[str, Any]] = [
        {
            "label": label,
            "description": descriptions.get("relation", {}).get(label, ""),
            "patterns": sorted(map(list, pair_set.pairs)),
        }
        for label, pair_set in sorted(new_relations.items())
    ] + [
        {"label": label, "add_patterns": sorted(map(list, pair_set.pairs))}
        for label, pair_set in sorted(widened.items())
    ]
    return SchemaPatch(
        patch_id=patch_id,
        created_at=created_at,
        base_schema=base,
        additions={
            "entities": [
                {
                    "label": label,
                    "description": descriptions.get("entity", {}).get(label, ""),
                }
                for label in sorted(entities)
            ],
            "relations": relations,
        },
        add_properties=[properties[key] for key in sorted(properties)],
        evidence=dict(sorted(evidence.items())),
        candidate_ids=[UUID(value) for value in ids],
    )


def schema_with_patch(
    schema: GraphSchema, patch: SchemaPatch, *, version: str | None = None
) -> GraphSchema:
    """Validate the schema produced by an additive candidate patch.

    Args:
        schema: Current schema the patch was planned against.
        patch: Entity, relation, and property additions.
        version: New version. None increments a numeric version.

    Raises:
        ValueError: The patch has a different base or needs an explicit version.
    """
    if (
        patch.base_schema.name != schema.name
        or patch.base_schema.fingerprint != schema_fingerprint(schema)
    ):
        raise ValueError("The patch was planned against a different schema.")
    if version is None:
        if not schema.version.isascii() or not schema.version.isdecimal():
            raise ValueError(
                "Supply an explicit version for a non-numeric schema version."
            )
        version = str(int(schema.version) + 1)
    if not version.strip() or version == schema.version:
        raise ValueError("The new schema version must differ from the current version.")

    schema_data = dump_schema(schema)
    entities = {entity["label"]: entity for entity in schema_data["entities"]}
    relations = {relation["label"]: relation for relation in schema_data["relations"]}
    for entity in patch.additions.get("entities", []):
        entities.setdefault(
            entity["label"], {"parents": [], "properties": {}, **entity}
        )
    for addition in patch.additions.get("relations", []):
        label = addition["label"]
        if label in relations:
            patterns = relations[label]["patterns"]
            for pair in (
                *addition.get("patterns", []),
                *addition.get("add_patterns", []),
            ):
                if pair not in patterns:
                    patterns.append(pair)
        else:
            relations[label] = addition
    for prop in patch.add_properties:
        if prop.entity not in entities:
            raise ValueError(f"Unknown patch property owner {prop.entity!r}.")
        entities[prop.entity]["properties"].setdefault(prop.name, prop.spec)
    return load_schema(
        {
            **schema_data,
            "entities": list(entities.values()),
            "relations": list(relations.values()),
            "version": version,
        }
    )


def write_schema_file(
    schema: GraphSchema, path: Path, *, overwrite: bool = False
) -> Path:
    """Publish a complete YAML schema in the destination directory.

    Args:
        schema: Schema to serialize.
        path: Destination path.
        overwrite: Whether to replace an existing file atomically.

    Raises:
        FileExistsError: A destination exists and overwrite is false.
        OSError: The file could not be written or published.
    """
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as handle:
        temporary = Path(handle.name)
        try:
            yaml.safe_dump(dump_schema(schema), handle, sort_keys=False)
            handle.close()
            if overwrite:
                temporary.replace(path)
            else:
                os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return path


def write_patch(patch: SchemaPatch, path: Path, *, overwrite: bool = False) -> Path:
    """Write the patch as indented JSON, refusing replacement by default.

    The file is created or truncated only after opening it in exclusive-create
    or write mode. A trailing newline is included.

    Args:
        patch: Patch to serialize.
        path: Destination file path.
        overwrite: Whether to truncate an existing file.

    Returns:
        The destination path after a successful write.

    Raises:
        FileExistsError: If the destination exists and overwrite is false.
        OSError: If the destination cannot be opened or written.
    """
    with path.open("w" if overwrite else "x", encoding="utf-8") as handle:
        handle.write(patch.model_dump_json(indent=2) + "\n")
    return path


def read_patch(path: Path) -> SchemaPatch:
    """Read a JSON file and validate it as a schema patch.

    Args:
        path: Patch file to read.

    Returns:
        Validated schema patch.

    Raises:
        OSError: If the file cannot be read.
        ValueError: If its contents are invalid JSON or do not match the model.
    """
    return SchemaPatch.model_validate_json(path.read_text(encoding="utf-8"))


async def candidate_patch(
    graph_store: GraphStore,
    schema: GraphSchema,
    *,
    ids: Sequence[UUID] | None = None,
    now: datetime | None = None,
    type_descriptions: Mapping[str, Mapping[str, str]] | None = None,
) -> SchemaPatch:
    """Build a patch from approved candidate records in the graph.

    When ``ids`` is omitted, all approved candidates are selected. Supplied
    ids are loaded, then non-approved records and records with unresolved
    endpoints are excluded from the planned patch.

    Args:
        graph_store: Store containing candidates and endpoint entities.
        schema: Current schema used to plan additions.
        ids: Candidate ids to consider, or all approved ids when omitted.
        now: Patch creation time, or the current UTC time when omitted.
        type_descriptions: Descriptions keyed by entity or relation label.

    Returns:
        Deterministic patch based on the selected approved records.
    """
    if ids is None:
        selected = await graph_store.execute_read(
            select_candidate_ids_query(),
            {"kind": None, "label": None, "state": "approved", "min_count": 1},
        )
        ids = [UUID(str(row["id"])) for row in selected]
    loaded = await graph_store.execute_read(
        load_candidates_query(), {"ids": [str(value) for value in ids]}
    )
    records = [CandidateRecord.model_validate(row["candidate"]) for row in loaded]
    records = [record for record in records if record.state == "approved"]
    entity_ids = sorted(
        {
            str(value)
            for record in records
            for value in (record.source_entity_id, record.target_entity_id)
            if value is not None
        }
    )
    label_rows = (
        await graph_store.execute_read(entity_labels_query(), {"ids": entity_ids})
        if entity_ids
        else []
    )
    labels_by_entity = {str(row["id"]): list(row["labels"]) for row in label_rows}
    return plan_patch(
        records,
        schema=schema,
        labels_by_entity=labels_by_entity,
        base=PatchBase(
            name=schema.name,
            version=schema.version,
            fingerprint=schema_fingerprint(schema),
        ),
        created_at=now or datetime.now(UTC),
        type_descriptions=type_descriptions,
    )
