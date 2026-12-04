"""Merge mechanics: how a resolved group of mentions and entities combine.

This module is storage-agnostic. It decides what a merge must look like,
but it never touches GraphStore itself. Applying a computed MergePlan is a
separate step.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, cast
from uuid import NAMESPACE_OID, UUID, uuid4, uuid5

from opentelemetry.trace import Tracer
from pydantic import BaseModel

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    SchemaTypeDescription,
)
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.data_models.structure import HAS_PART
from agrag.common.text import normalize_text
from agrag.observability import get_tracer, record_stage_failure


if TYPE_CHECKING:
    from baml_py import ClientRegistry

    from agrag.common.data_models.graph_record import DeferredWrites
    from agrag.graphdb.base import GraphStore, GraphStoreTransaction
    from agrag.llm.baml_client.runtime import BamlCallOptions
    from agrag.llm.baml_client.types import SchemaTypeInput


_NO_LLM_DESCRIPTIONS: ContextVar[bool] = ContextVar(
    "agrag_no_llm_descriptions", default=False
)


@contextmanager
def no_llm_descriptions() -> Generator[None]:
    """Keep description merges inside this context free of provider calls.

    Conflicting descriptions are joined instead of sent to a summarization
    model. The setting follows the current async task, so jobs and their
    post-commit cleanup inherit it.
    """
    token = _NO_LLM_DESCRIPTIONS.set(True)
    try:
        yield
    finally:
        _NO_LLM_DESCRIPTIONS.reset(token)


class PropertyStrategy(StrEnum):
    """Fallback rule for a property with no entry in PropertyRules."""

    KEEP_FIRST = "keep_first"
    KEEP_LAST = "keep_last"
    MERGE_ALL = "merge_all"


PropertyRule = Callable[[list[object]], object]
"""Per-property conflict resolver.

Takes every candidate value for one property, in encounter order, already
filtered to exclude None, and returns the resolved value.
"""


@dataclass
class PropertyRules:
    """Per-property conflict resolution, with a default for unlisted properties.

    Attributes:
        rules: Property name to resolver, for properties needing a specific rule.
        default: Strategy applied to a property with no entry in rules.
    """

    rules: dict[str, PropertyRule] = field(default_factory=dict)
    default: PropertyStrategy = PropertyStrategy.KEEP_FIRST


class ConflictRecord(BaseModel):
    """One property that had more than one candidate value.

    Attributes:
        field: The property name.
        candidates: Every distinct candidate value seen, in encounter order.
        resolved: The value compute_merge chose.
    """

    field: str
    candidates: list[object]
    resolved: object


class MergePlan(BaseModel):
    """Computed result of merging zero or more entities and mentions.

    Attributes:
        survivor: The resulting Entity. Its merge_count and
            source_chunk_ids are this call's best local computation, for
            reporting. apply_merge writes new_source_chunk_ids and
            merge_count_delta atomically instead, so a concurrent writer's
            own contribution to the same node is never overwritten.
        conflicts: Every field that had more than one candidate value.
        accepted_merge_keys: Every normalized merge_key this merge
            accepted, from existing_entities and mentions alike, not only
            the survivor's own chosen name. A later mention of any
            accepted name resolves back to this entity instead of creating
            a duplicate.
        new_source_chunk_ids: The chunk ids this call's mentions contribute,
            applied as an atomic union against whatever the survivor's node
            currently has.
        merge_count_delta: The amount to atomically add to whatever
            merge_count the survivor's node currently has.
    """

    survivor: Entity
    conflicts: list[ConflictRecord] = []
    accepted_merge_keys: list[str] = []
    new_source_chunk_ids: list[UUID] = []
    merge_count_delta: int = 0


def select_canonical(
    entities: list[Entity], entity_type: EntityType | None
) -> tuple[Entity, list[Entity]]:
    """Return the canonical entity and the rest, from two or more entities.

    Schema-completeness (fewest missing declared fields) first, then earliest
    created_at, then lexicographically smallest id.

    Args:
        entities: The entities to choose from.
        entity_type: The schema type for this label, if declared.

    Returns:
        The canonical entity and the other entities.
    """
    declared_fields = set(entity_type.properties) if entity_type is not None else set()

    def missing_count(entity: Entity) -> int:
        return len(declared_fields - entity.properties.keys())

    ranked = sorted(entities, key=lambda e: (missing_count(e), e.created_at, str(e.id)))
    return ranked[0], ranked[1:]


def _dedupe_preserve_order(candidates: Sequence[object]) -> list[object]:
    """Deduplicate values by equality, preserving first-occurrence order.

    Unlike ``dict.fromkeys``, this accepts unhashable values such as list- or
    dict-valued properties, for example a prior ``PropertyStrategy.MERGE_ALL``
    result being merged again on a later ingest.

    Args:
        candidates: Candidate values in encounter order.

    Returns:
        The distinct values, first-occurrence order.
    """
    distinct: list[object] = []
    for candidate in candidates:
        if candidate not in distinct:
            distinct.append(candidate)
    return distinct


def _resolve_property(
    field_name: str, candidates: list[object], rules: PropertyRules
) -> tuple[object, bool]:
    """Return the resolved value for one property and whether it conflicted.

    Args:
        field_name: The property name.
        candidates: Candidate values in encounter order, already filtered for
            None.
        rules: The per-property rule table.

    Returns:
        The resolved value and True if more than one distinct value was seen.
    """
    distinct = _dedupe_preserve_order(candidates)
    if len(distinct) <= 1:
        return (distinct[0] if distinct else None), False

    if field_name in rules.rules:
        return rules.rules[field_name](distinct), True

    if rules.default is PropertyStrategy.KEEP_FIRST:
        return distinct[0], True
    if rules.default is PropertyStrategy.KEEP_LAST:
        return distinct[-1], True
    return distinct, True  # MERGE_ALL


async def resolve_description(
    candidates: list[object],
    *,
    settings: Any | None = None,
    client: Any | None = None,
    tracer: Tracer | None = None,
    type_descriptions: Sequence[SchemaTypeDescription] | None = None,
    llm_enabled: bool = True,
) -> tuple[object, bool, StageFailure | None]:
    """Resolve a description field, trying LLM summarization.

    A single distinct candidate needs no LLM call. Multiple candidates try
    LLM summarization. On failure, fall back to concatenation. Inside
    ``no_llm_descriptions()``, multiple candidates join without a call.

    Args:
        candidates: Candidate values in encounter order.
        settings: LLM settings for summarization. When omitted, load them from
            the environment. With no configured endpoint, join the descriptions
            and report a stage failure.
        client: An already-built BAML client for tests.
        tracer: Opens the ``agrag.merge.resolve_description`` span and the
            LLM call spans below it.
        type_descriptions: Declared entity types for this batch, with their
            descriptions. Passed to the model as data.
        llm_enabled: Whether a model may summarize. False joins the distinct
            values without loading LLM settings or calling a model.

    Returns:
        The resolved value, whether it conflicted, and an optional failure.
    """
    distinct = _dedupe_preserve_order(candidates)
    if len(distinct) <= 1:
        return (distinct[0] if distinct else None), False, None
    if not llm_enabled or _NO_LLM_DESCRIPTIONS.get():
        return " | ".join(str(candidate) for candidate in distinct), True, None

    with get_tracer(tracer).start_as_current_span(
        "agrag.merge.resolve_description",
        attributes={"agrag.description_count": len(distinct)},
    ) as span:
        # Try LLM summarization.
        try:
            from agrag.ingestion.extract import (  # noqa: PLC0415
                load_extraction_llm_settings,
            )
            from agrag.llm.client_registry import build_client_registry  # noqa: PLC0415
            from agrag.llm.retry import NO_RETRY, call_with_retry  # noqa: PLC0415

            baml_options: BamlCallOptions = {}
            if client is not None:
                retry = NO_RETRY
                active_client = client
            else:
                active_settings = settings or load_extraction_llm_settings()
                if active_settings is None:
                    raise RuntimeError(
                        "Description merging needs LLM settings: set "
                        "EXTRACTION_LLM_CLIENTS, or LLM_BASE_URL and LLM_MODEL_NAME."
                    )
                configured_retry = active_settings.retry
                registry = build_client_registry(
                    active_settings.clients,
                    strategy=active_settings.strategy,
                    request_timeout_ms=configured_retry.request_timeout_ms,
                )
                baml_options["client_registry"] = cast("ClientRegistry", registry)
                from agrag.llm.baml_client import (  # noqa: PLC0415
                    b as default_client,
                )

                active_client = default_client
                retry = configured_retry if configured_retry is not None else NO_RETRY

            descriptions = [str(candidate) for candidate in distinct]
            type_inputs = cast("list[SchemaTypeInput]", list(type_descriptions or []))
            result = await call_with_retry(
                lambda options: active_client.SummarizeDescriptions(
                    descriptions,
                    type_inputs,
                    cast("BamlCallOptions", options),
                ),
                retry,
                options=baml_options,
                tracer=tracer,
                function="SummarizeDescriptions",
            )
            span.set_attribute("agrag.summarized", True)
            return result, True, None
        except Exception as exc:  # noqa: BLE001
            fallback = " | ".join(str(candidate) for candidate in distinct)
            trace_id, span_id = record_stage_failure(exc)
            span.set_attribute("agrag.summarized", False)
            failure = StageFailure(
                item_id="description",
                error_type=type(exc).__name__,
                error_message=str(exc),
                trace_id=trace_id,
                span_id=span_id,
            )
            return fallback, True, failure


async def merge_properties(
    property_sources: list[dict[str, object]],
    rules: PropertyRules,
    *,
    description_settings: Any | None = None,
    description_client: Any | None = None,
    tracer: Tracer | None = None,
    type_descriptions: Sequence[SchemaTypeDescription] | None = None,
    llm_enabled: bool = True,
) -> tuple[dict[str, object], list[ConflictRecord], list[StageFailure]]:
    """Return field-resolved properties and records of every real conflict.

    Args:
        property_sources: One dict per source entity/mention, keyed by field.
        rules: The per-property rule table.
        description_settings: LLM settings for description summarization.
        description_client: Injected LLM client for tests.
        tracer: Passed to description summarization.
        type_descriptions: Declared entity types for this batch, with their
            descriptions. Passed to description summarization.
        llm_enabled: Whether a model may summarize descriptions.

    Returns:
        The resolved properties, conflict records, and optional stage failures.
    """
    fields = {key for source in property_sources for key in source}
    resolved: dict[str, object] = {}
    conflicts: list[ConflictRecord] = []
    failures: list[StageFailure] = []
    for field_name in fields:
        candidates = [
            source[field_name]
            for source in property_sources
            if source.get(field_name) is not None
        ]
        if field_name == "description":
            value, conflicted, failure = await resolve_description(
                candidates,
                settings=description_settings,
                client=description_client,
                tracer=tracer,
                type_descriptions=type_descriptions,
                llm_enabled=llm_enabled,
            )
            resolved[field_name] = value
            if conflicted:
                conflicts.append(
                    ConflictRecord(
                        field=field_name, candidates=candidates, resolved=value
                    )
                )
            if failure is not None:
                failures.append(failure)
        else:
            value, conflicted = _resolve_property(field_name, candidates, rules)
            resolved[field_name] = value
            if conflicted:
                conflicts.append(
                    ConflictRecord(
                        field=field_name, candidates=candidates, resolved=value
                    )
                )
    return resolved, conflicts, failures


def _stored_labels(schema: GraphSchema, label: str) -> list[str]:
    """Return the labels a node of ``label`` is stored with, leaf first.

    A label the schema does not declare has no ancestors, so it is stored
    alone.
    """
    if any(entity.label == label for entity in schema.entities):
        return schema.node_labels(label)
    return [label]


def _new_survivor_id(label: str, name: str, job_id: UUID | str | None) -> UUID:
    """Return the id for a brand-new merge survivor.

    Inside a Cutover Job the id derives from (job_id, merge_key), so
    replaying the job after a crash reproduces the same id instead of
    minting a duplicate. Outside a job it stays random.

    Args:
        label: The survivor's entity label.
        name: The survivor's resolved name.
        job_id: The Cutover Job id, or None outside a job.

    Returns:
        The survivor id.
    """
    if job_id is None:
        return uuid4()
    merge_key = f"{label}:{normalize_text(name)}"
    return uuid5(NAMESPACE_OID, f"CutoverJob:{job_id}:{merge_key}")


async def compute_merge(  # noqa: PLR0912, PLR0915
    *,
    existing_entities: list[Entity],
    mentions: list[ExtractedEntity],
    schema: GraphSchema,
    rules: PropertyRules | None = None,
    description_settings: Any | None = None,
    description_client: Any | None = None,
    job_id: UUID | str | None = None,
    tracer: Tracer | None = None,
    llm_enabled: bool = True,
) -> tuple[MergePlan, list[StageFailure]]:
    """Compute how existing_entities and mentions combine into one Entity.

    No storage is touched. Zero existing entities produces a brand-new Entity.
    One produces an updated copy folding in the mentions. Two or more picks a
    canonical entity for the survivor identity. The others contribute
    property values and accepted merge-key aliases.

    Args:
        existing_entities: Already-persisted entities this call reconciles.
        mentions: Fresh ExtractedEntity mentions to fold in.
        schema: Used to look up the entity type's declared properties for the
            canonical-id schema-completeness check.
        rules: Per-property conflict resolution. Defaults to keep_first. The
            name is always a single string: under merge_all it takes the
            canonical entity's name, or the first mention's when none exists.
        description_settings: LLM settings for description summarization.
        description_client: Injected LLM client for tests.
        job_id: The Cutover Job this merge runs under. A brand-new entity
            derives its id from (job_id, merge_key) instead of uuid4, so
            replaying the job after a crash reproduces the same id. None
            keeps today's random-id behavior for callers outside a job.
        tracer: Passed to description summarization.
        llm_enabled: Whether a model may summarize descriptions. False keeps
            the joined value and records its sources as pending work.

    Returns:
        The computed MergePlan and any description-LLM failures.

    Raises:
        ValueError: existing_entities and mentions are both empty, or their
            labels disagree.
    """
    if not existing_entities and not mentions:
        raise ValueError("compute_merge needs at least one entity or mention.")

    label = existing_entities[0].label if existing_entities else mentions[0].label
    if any(entity.label != label for entity in existing_entities) or any(
        mention.label != label for mention in mentions
    ):
        raise ValueError("compute_merge requires every input to share one label.")

    rules = rules or PropertyRules()
    entity_type = next(
        (
            declared_type
            for declared_type in schema.entities
            if declared_type.label == label
        ),
        None,
    )

    if len(existing_entities) >= 2:
        survivor_base, _ = select_canonical(existing_entities, entity_type)
    elif existing_entities:
        survivor_base = existing_entities[0]
    else:
        survivor_base = None

    field_sources: list[dict[str, object]] = []
    pending_sources: list[str] = []
    for entity in existing_entities:
        record: dict[str, object] = {**entity.properties, "name": entity.name}
        if entity.description_state == "pending" and entity.description_sources:
            record.pop("description", None)
            pending_sources.extend(entity.description_sources)
            field_sources.extend(
                {"description": source} for source in entity.description_sources
            )
        field_sources.append(record)
    field_sources.extend(
        {**mention.properties, "name": mention.text} for mention in mentions
    )
    description_candidates: list[str] = []
    for source in field_sources:
        candidate = source.get("description")
        if isinstance(candidate, str) and candidate.strip():
            description_candidates.append(candidate)

    if "name" not in rules.rules and rules.default is PropertyStrategy.MERGE_ALL:
        canonical_name = survivor_base.name if survivor_base is not None else None
        rules = PropertyRules(
            rules={
                **rules.rules,
                "name": lambda names: (
                    canonical_name if canonical_name is not None else names[0]
                ),
            },
            default=rules.default,
        )

    resolved_fields, conflicts, description_failures = await merge_properties(
        field_sources,
        rules,
        description_settings=description_settings,
        description_client=description_client,
        tracer=tracer,
        type_descriptions=schema.type_descriptions([label]),
        llm_enabled=llm_enabled,
    )
    name = resolved_fields.pop("name")
    properties = resolved_fields
    if pending_sources and not llm_enabled:
        properties["description"] = " | ".join(
            str(value) for value in _dedupe_preserve_order(description_candidates)
        )

    if not isinstance(name, str):
        raise ValueError(f"Resolved name must be str, got {type(name)}")

    survivor_id = (
        survivor_base.id
        if survivor_base is not None
        else _new_survivor_id(label, name, job_id)
    )
    base_merge_count = survivor_base.merge_count if survivor_base is not None else 0
    merge_count = base_merge_count + len(mentions)
    # Ensure at least 1.
    merge_count = max(merge_count, 1)

    source_ids: list[UUID] = []
    if survivor_base is not None:
        source_ids.extend(survivor_base.source_chunk_ids)
    for mention in mentions:
        source_ids.append(mention.chunk_id)
    source_chunk_ids = list(dict.fromkeys(source_ids))

    # This call's own contribution, as opposed to source_chunk_ids above
    # (the full local union, kept on the Entity for reporting): apply_merge
    # writes this atomically against whatever the node currently has, so a
    # concurrent writer's own contribution is never lost to a full
    # overwrite from a snapshot taken before either write landed.
    new_source_chunk_ids = list(dict.fromkeys(mention.chunk_id for mention in mentions))
    merge_count_delta = len(mentions)

    accepted_merge_keys = list(
        dict.fromkeys(
            [entity.merge_key for entity in existing_entities]
            + [f"{label}:{normalize_text(mention.text)}" for mention in mentions]
        )
    )

    # Preserve created_at from survivor_base if exists.
    created_at = survivor_base.created_at if survivor_base is not None else None
    if created_at is not None:
        survivor = Entity(
            id=survivor_id,
            created_at=created_at,
            label=label,
            name=name,
            properties=properties,
            merge_count=merge_count,
            source_chunk_ids=source_chunk_ids,
        )
    else:
        survivor = Entity(
            id=survivor_id,
            label=label,
            name=name,
            properties=properties,
            merge_count=merge_count,
            source_chunk_ids=source_chunk_ids,
        )

    distinct_descriptions = _dedupe_preserve_order(description_candidates)
    if not llm_enabled and len(distinct_descriptions) > 1:
        survivor.description_sources = [str(value) for value in distinct_descriptions]
        survivor.description_state = "pending"
    elif pending_sources and llm_enabled:
        survivor.description_state = "summarized"

    plan = MergePlan(
        survivor=survivor,
        conflicts=conflicts,
        accepted_merge_keys=accepted_merge_keys,
        new_source_chunk_ids=new_source_chunk_ids,
        merge_count_delta=merge_count_delta,
    )
    return plan, description_failures


def relation_id(source_id: UUID, target_id: UUID, relationship_type: str) -> UUID:
    """Return the committed id for a domain relationship triple.

    This is the identity a relation has once committed. While a Cutover Job is
    pending, the job creates the relation under ``pending_relation_id`` and the
    commit folds it into this id.

    Args:
        source_id: The relationship's source Entity id.
        target_id: The relationship's target Entity id.
        relationship_type: The relationship's type.

    Returns:
        The relationship id. Same triple always returns the same id.
    """
    return uuid5(NAMESPACE_OID, f"{relationship_type}:{source_id}:{target_id}")


def pending_relation_id(job_id: UUID, canonical_id: UUID) -> UUID:
    """Return the id a Cutover Job gives a relation it creates.

    Two jobs that create the same relation must not address one row. The job
    writes the relation under this id, and the commit folds it into the
    canonical id.

    Args:
        job_id: The in-flight job's id.
        canonical_id: The id ``relation_id`` gives the same triple.

    Returns:
        The job-scoped relation id.
    """
    return uuid5(NAMESPACE_OID, f"PendingRelation:{job_id}:{canonical_id}")


def part_edge_id(document_node_id: UUID, node_id: UUID, version_id: UUID | str) -> UUID:
    """Return the id for one versioned edge from a Document node to a part.

    Args:
        document_node_id: The id of the Document graph node.
        node_id: The id of the Chunk, Section, Table or Figure.
        version_id: The identifier for this document version.

    Returns:
        The edge id. Each document version gets a separate relationship id.
    """
    return uuid5(NAMESPACE_OID, f"{HAS_PART}:{document_node_id}:{node_id}:{version_id}")


def child_edge_id(parent_id: UUID, child_id: UUID, version_id: UUID | str) -> UUID:
    """Return the id for one versioned parent -[:HAS_CHILD]-> child edge.

    Args:
        parent_id: The id of the parent node (document, section, or table).
        child_id: The id of the child node.
        version_id: The identifier for this document version.

    Returns:
        The edge id. Each document version gets separate edge ids, so an
        identical re-ingest rebuilds the same ids and converges while a new
        version shares no edge with the one it supersedes.
    """
    return uuid5(NAMESPACE_OID, f"HAS_CHILD:{parent_id}:{child_id}:{version_id}")


def next_chunk_id(from_chunk_id: UUID, to_chunk_id: UUID) -> UUID:
    """Return the deterministic id for a Chunk -[:NEXT_CHUNK]-> Chunk edge.

    Args:
        from_chunk_id: The id of the earlier chunk in sequence.
        to_chunk_id: The id of the chunk that follows it.

    Returns:
        The edge id. Same pair always returns the same id.
    """
    return uuid5(NAMESPACE_OID, f"NEXT_CHUNK:{from_chunk_id}:{to_chunk_id}")


async def apply_merge(
    plan: MergePlan,
    *,
    graph_store: GraphStore,
    schema: GraphSchema,
    pending_job_id: str | None = None,
    deferred: DeferredWrites | None = None,
) -> None:
    """Write a computed MergePlan to storage.

    Every call runs inside one GraphStore transaction. It upserts the
    survivor and records a merge-key alias for its current name. A
    failure partway through leaves no half-written state. No survivor
    without its alias remains.

    Args:
        plan: The merge to write.
        graph_store: Where the merge is written.
        schema: The schema the survivor's label belongs to. Its hierarchy
            decides the ancestor labels the node is stored with.
        pending_job_id: The in-flight Cutover Job's id, tagging the
            survivor node and its aliases until that job commits. It also
            fences the alias and survivor writes, so they run only while the
            job is pending with a live lease. None writes untagged and
            unfenced, for callers outside a job.
        deferred: Receives the survivor write when it reaches a committed
            entity. Required when ``pending_job_id`` is set.

    Raises:
        ValueError: ``pending_job_id`` is set and ``deferred`` is None.
        GraphStoreAliasConflictError: An accepted merge_key is already owned
            by a live entity outside this merge's own survivor id -- a
            concurrent writer accepted that name as an alias of, or
            created it as the canonical name of, a different entity.
        GraphStoreFenceError: ``pending_job_id`` is set and the job is no
            longer pending with a live lease.
    """
    from agrag.common.data_models.graph_record import NodeRecord  # noqa: PLC0415
    from agrag.cypher.entities import (  # noqa: PLC0415
        upsert_merge_alias_query,
        upsert_survivor_query,
        validate_identifier,
    )
    from agrag.graphdb.errors import GraphStoreAliasConflictError  # noqa: PLC0415
    from agrag.graphdb.serialize import node_params  # noqa: PLC0415
    from agrag.ingestion._deferred import run_staged_transaction  # noqa: PLC0415

    if pending_job_id is not None and deferred is None:
        raise ValueError("deferred is required when pending_job_id is set")
    stored_labels = _stored_labels(schema, plan.survivor.label)
    for stored_label in stored_labels:
        validate_identifier(stored_label)
    survivor_id = str(plan.survivor.id)
    merge_write_id = str(uuid4())
    survivor_query = upsert_survivor_query(
        stored_labels, extra_set=graph_store.node_write_extra_set()
    )

    async def write_aliases_and_survivor(
        txn: GraphStoreTransaction, staged: DeferredWrites | None
    ) -> None:
        # Everything except source_chunk_ids/merge_count is applied as-is;
        # those two go through upsert_survivor_query's atomic accumulation
        # instead, using node_params only to get their driver-safe encoding,
        # not their values.
        record = plan.survivor.to_node_record(ancestor_labels=stored_labels[1:])
        survivor_properties = dict(record.properties)
        survivor_properties.pop("source_chunk_ids", None)
        survivor_properties.pop("merge_count", None)
        params = node_params(
            NodeRecord(
                id=record.id, labels=record.labels, properties=survivor_properties
            ),
            pending_job_id=UUID(pending_job_id) if pending_job_id else None,
        )
        params["new_source_chunk_ids"] = [str(cid) for cid in plan.new_source_chunk_ids]
        params["merge_count_delta"] = plan.merge_count_delta
        params["merge_write_id"] = merge_write_id
        accepted_merge_keys = plan.accepted_merge_keys or [plan.survivor.merge_key]
        # The alias claim runs first: a conflicting claim then stops the merge
        # before any survivor row is written, even on a backend that cannot undo
        # the statements that ran before a failure.
        alias_rows = await txn.execute_write(
            upsert_merge_alias_query(),
            {
                "merge_keys": accepted_merge_keys,
                "entity_id": survivor_id,
                "pending_job_id": pending_job_id,
            },
        )
        conflict_rows = [
            row
            for row in alias_rows
            if isinstance(row, dict) and row.get("entity_id") != survivor_id
        ]
        if conflict_rows:
            raise GraphStoreAliasConflictError(
                {row["merge_key"]: row["entity_id"] for row in conflict_rows},
                frozenset(
                    UUID(str(row["owner_job_id"]))
                    for row in conflict_rows
                    if row.get("owner_job_id") is not None
                ),
            )
        rows = await txn.execute_write(
            survivor_query, {"records": [params], "pending_job_id": pending_job_id}
        )
        if staged is not None:
            staged.add_unwritten(survivor_query, [params], rows)

    await run_staged_transaction(
        graph_store, write_aliases_and_survivor, deferred=deferred
    )


def mentioned_in_id(chunk_id: UUID, entity_id: UUID) -> UUID:
    """Return the deterministic id for a new Chunk MENTIONED_IN Entity edge.

    Only a fresh id for a pair with no persisted edge yet is guaranteed to equal
    this. A caller writing to an already-persisted pair should look up the
    edge by its endpoints first and fall back to this id only when none is
    found.

    Args:
        chunk_id: The Chunk's id.
        entity_id: The Entity's id.

    Returns:
        The edge id. Deterministic: same pair always returns same id.
    """
    return uuid5(NAMESPACE_OID, f"MENTIONED_IN:{chunk_id}:{entity_id}")
