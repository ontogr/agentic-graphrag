"""Entity merge stage of one ingestion batch.

Mentions that the resolver grouped are merged into one survivor per entity.
Relations and MENTIONED_IN edges are then mapped onto those survivors and
deduplicated against the edges the graph already holds.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import ExtractedEntity, ExtractedRelation
from agrag.common.data_models.graph_record import RelationRecord
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.relation import Relation
from agrag.common.data_models.stage_failure import StageFailure, cap_failures
from agrag.cypher.entities import fetch_relations_between_query
from agrag.graphdb.base import GraphStore
from agrag.graphdb.errors import GraphStoreAliasConflictError
from agrag.ingestion._stage_context import StageContext
from agrag.ingestion.client_work.matches import (
    pairs_from_resolution,
    store_unverified_matches,
)
from agrag.ingestion.match_blocks import write_model_blocks
from agrag.ingestion.merge import (
    apply_merge,
    compute_merge,
    mentioned_in_id,
    pending_relation_id,
    relation_id,
)
from agrag.ingestion.resolve.resolution import BatchResolution
from agrag.ingestion.resolved_embeddings import embed_resolved_entities
from agrag.ingestion.resolved_entities import (
    _JOB_LEVEL_ERRORS,
    MatchComponent,
    decisions_by_component,
    write_matches_and_rebuild,
)
from agrag.ingestion.stats import MergeStats
from agrag.ingestion.stats.dropped import DroppedCount
from agrag.loaders.types import ErrorPolicy
from agrag.observability import record_stage_failure


@dataclass(frozen=True)
class MergeStageResult:
    """The entity and relation outcome of one batch.

    Attributes:
        stats: The merge counts and the capped merge failures.
        survivors: The merged entities this call wrote, keyed by id.
        created_entity_ids: The ids of survivors that no committed entity existed
            for, so this call created them.
        resolved_vector_failures: Failures from embedding resolved entities.
        refused_matches: Match decisions rejected by the admission check.
        relation_records: Domain relations between the batch's survivors, merged
            with the relations the graph already holds.
        mentioned_in_records: MENTIONED_IN edges from each real mention's chunk
            to the survivor it resolved to.
        mention_to_entity: The final entity id for each mention index.
    """

    stats: MergeStats
    survivors: dict[UUID, Entity]
    created_entity_ids: list[UUID]
    resolved_vector_failures: list[StageFailure]
    relation_records: list[RelationRecord]
    mentioned_in_records: list[RelationRecord]
    mention_to_entity: dict[int, UUID]
    refused_matches: int = 0


async def merge_stage(
    entities: list[ExtractedEntity],
    relations: list[ExtractedRelation],
    batch: BatchResolution,
    stage_context: StageContext,
    *,
    graph_schema: GraphSchema,
    rebuilt_components: list[MatchComponent] | None,
    llm_enabled: bool = True,
) -> MergeStageResult:
    """Merge resolved mentions into survivors and map relations onto them.

    Each group of mentions becomes one merged entity. Resolver components are
    then rebuilt around their members. Mentions and relations that point at
    no survivor are left out of the relation records.

    Args:
        entities: The mentions extracted from this batch's chunks.
        relations: The relations extracted from this batch's chunks.
        batch: The resolver output for the same mentions.
        stage_context: The store the merged entities are written to, the embedder, the
            error policy, the job and the tracer.
        graph_schema: The schema the merge and rebuild work against.
        rebuilt_components: When set, each rebuilt component is appended with
            its decisions and members.
        llm_enabled: Whether description conflicts may use a server-side LLM.

    Returns:
        The survivors, relation records, merge counts and mention-to-entity map.

    Raises:
        GraphStoreAliasConflictError: A merge found one of its names claimed by
            another entity, under every ``error_policy``.
        Exception: The first failed merge or rebuild, when ``error_policy`` is
            ``RAISE``.
        GraphStoreFenceError: The job no longer holds a live lease. Raised under
            every error policy.
        ResolvedEntityWriteError: A job's matches were written but its resolved
            entity was not. Raised under every error policy.
    """
    pending_job_id = (
        str(stage_context.job_id) if stage_context.job_id is not None else None
    )
    merge_failures: list[StageFailure] = list(batch.failures)
    (
        survivors,
        mention_to_entity,
        nodes_created,
        nodes_updated,
        conflicts_resolved,
        created_entity_ids,
    ) = await _merge_mention_groups(
        entities,
        batch,
        merge_failures,
        stage_context,
        graph_schema=graph_schema,
        llm_enabled=llm_enabled,
    )
    resolved_vector_failures, refused_matches = await _rebuild_components(
        batch,
        survivors,
        mention_to_entity,
        merge_failures,
        stage_context,
        graph_schema=graph_schema,
        pending_job_id=pending_job_id,
        rebuilt_components=rebuilt_components,
        llm_enabled=llm_enabled,
    )
    if not llm_enabled:
        await store_unverified_matches(
            stage_context.graph_store,
            pairs_from_resolution(batch, mention_to_entity),
            pending_job_id=pending_job_id,
        )
    relation_records, relations_dropped = await _domain_relation_records(
        relations,
        mention_to_entity,
        graph_store=stage_context.graph_store,
        pending_job_id=pending_job_id,
        error_policy=stage_context.error_policy,
        failures=merge_failures,
    )
    mentioned_in_records = await _mentioned_in_records(
        entities,
        mention_to_entity,
        graph_store=stage_context.graph_store,
        error_policy=stage_context.error_policy,
        failures=merge_failures,
    )
    merge_failures_capped = cap_failures(merge_failures)
    stats = MergeStats(
        nodes_created=nodes_created,
        nodes_updated=nodes_updated,
        conflicts_resolved=conflicts_resolved,
        dropped=relations_dropped,
        failures=merge_failures_capped.items,
        failures_total=merge_failures_capped.total,
        failures_truncated=merge_failures_capped.truncated,
    )
    return MergeStageResult(
        stats=stats,
        survivors=survivors,
        created_entity_ids=created_entity_ids,
        resolved_vector_failures=resolved_vector_failures,
        refused_matches=refused_matches,
        relation_records=relation_records,
        mentioned_in_records=mentioned_in_records,
        mention_to_entity=mention_to_entity,
    )


async def _merge_mention_groups(
    entities: list[ExtractedEntity],
    batch: BatchResolution,
    merge_failures: list[StageFailure],
    stage_context: StageContext,
    *,
    graph_schema: GraphSchema,
    llm_enabled: bool = True,
) -> tuple[dict[UUID, Entity], dict[int, UUID], int, int, int, list[UUID]]:
    """Merge each resolved group into a survivor and count the outcomes.

    Failed groups are appended to ``merge_failures`` and left out of the
    returned survivors. The returned counts are ``nodes_created``,
    ``nodes_updated`` and ``conflicts_resolved``. The returned
    ``created_entity_ids`` lists the survivors that had no existing entity.

    Raises:
        GraphStoreFenceError: The job no longer holds a live lease. Raised under
            every error policy.
    """
    pending_job_id = (
        str(stage_context.job_id) if stage_context.job_id is not None else None
    )
    resolved_tracer = stage_context.tracer
    survivors: dict[UUID, Entity] = {}
    mention_to_entity: dict[int, UUID] = {}
    created_entity_ids: list[UUID] = []
    nodes_created = 0
    nodes_updated = 0
    conflicts_resolved = 0
    for group in batch.groups:
        group_indices = [
            index
            for index in group.entity_indices
            if index not in batch.unresolved_indices
        ]
        if not group_indices:
            continue
        group_mentions = [entities[i] for i in group_indices]
        with resolved_tracer.start_as_current_span(
            "agrag.merge.merge_group",
            attributes={"agrag.mention_count": len(group_mentions)},
        ) as span:
            existing_for_group: list[Entity] = []
            seen_ids: set[UUID] = set()
            for mention_index in group_indices:
                existing_entity = batch.exact_matches.get(mention_index)
                if existing_entity is not None and existing_entity.id not in seen_ids:
                    seen_ids.add(existing_entity.id)
                    existing_for_group.append(existing_entity)

            try:
                plan, description_failures = await compute_merge(
                    existing_entities=existing_for_group,
                    mentions=group_mentions,
                    schema=graph_schema,
                    job_id=stage_context.job_id,
                    tracer=stage_context.tracer,
                    llm_enabled=llm_enabled,
                )
            except Exception as exc:  # noqa: BLE001
                if stage_context.error_policy is ErrorPolicy.RAISE:
                    raise
                trace_id, span_id = record_stage_failure(exc)
                merge_failures.append(
                    StageFailure(
                        item_id=",".join(str(entities[i].text) for i in group_indices),
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                        trace_id=trace_id,
                        span_id=span_id,
                    )
                )
                continue

            if description_failures:
                merge_failures.extend(description_failures)
            try:
                await apply_merge(
                    plan,
                    graph_store=stage_context.graph_store,
                    schema=graph_schema,
                    pending_job_id=pending_job_id,
                    deferred=stage_context.deferred,
                )
            except Exception as exc:  # noqa: BLE001
                # The document's whole job is retried on a name conflict, so it
                # must fail the job under every policy instead of being skipped.
                if stage_context.error_policy is ErrorPolicy.RAISE or isinstance(
                    exc, (*_JOB_LEVEL_ERRORS, GraphStoreAliasConflictError)
                ):
                    raise
                trace_id, span_id = record_stage_failure(exc)
                merge_failures.append(
                    StageFailure(
                        item_id=str(plan.survivor.id),
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                        trace_id=trace_id,
                        span_id=span_id,
                    )
                )
                continue

            conflicts_resolved += len(plan.conflicts)
            if not existing_for_group:
                nodes_created += 1
                created_entity_ids.append(plan.survivor.id)
            else:
                nodes_updated += 1
            span.set_attribute("agrag.conflicts_resolved", len(plan.conflicts))
            survivors[plan.survivor.id] = plan.survivor
            for mention_index in group_indices:
                mention_to_entity[mention_index] = plan.survivor.id
    return (
        survivors,
        mention_to_entity,
        nodes_created,
        nodes_updated,
        conflicts_resolved,
        created_entity_ids,
    )


async def _rebuild_components(
    batch: BatchResolution,
    survivors: dict[UUID, Entity],
    mention_to_entity: dict[int, UUID],
    merge_failures: list[StageFailure],
    stage_context: StageContext,
    *,
    graph_schema: GraphSchema,
    pending_job_id: str | None,
    rebuilt_components: list[MatchComponent] | None,
    llm_enabled: bool,
) -> tuple[list[StageFailure], int]:
    """Rebuild each resolver component around its merged members.

    Components that raise are appended to ``merge_failures``. Returns the
    resolved-entity embedding failures and the number of refused decisions.

    Raises:
        GraphStoreFenceError: The job no longer holds a live lease. Raised under
            every error policy.
        ResolvedEntityWriteError: A job's matches were written but its resolved
            entity was not. Raised under every error policy.
    """
    if batch.result is None:
        return [], 0
    resolved_tracer = stage_context.tracer
    resolved_vector_failures: list[StageFailure] = []
    refused_matches = 0
    mention_to_entity.update(batch.persisted_ids)
    model_blocks = [
        (mention_to_entity[left], mention_to_entity[right])
        for left, right in batch.result.no_match_pairs
        if left in mention_to_entity and right in mention_to_entity
    ]
    components = decisions_by_component(batch.result.matches, mention_to_entity)
    if model_blocks and not components:
        await write_model_blocks(
            stage_context.graph_store, model_blocks, pending_job_id=pending_job_id
        )
    for decisions in components:
        member_ids = {decision.entity_a_id for decision in decisions} | {
            decision.entity_b_id for decision in decisions
        }
        members = [
            survivors.get(member_id) or batch.candidate_entities[member_id]
            for member_id in member_ids
        ]
        with resolved_tracer.start_as_current_span(
            "agrag.merge.rebuild_component",
            attributes={"agrag.member_count": len(members)},
        ):
            try:
                rebuild = await write_matches_and_rebuild(
                    decisions,
                    graph_store=stage_context.graph_store,
                    schema=graph_schema,
                    members=members,
                    pending_job_id=pending_job_id,
                    deferred=stage_context.deferred,
                    tracer=stage_context.tracer,
                    model_blocks=model_blocks,
                    llm_enabled=llm_enabled,
                )
            except Exception as exc:  # noqa: BLE001
                if stage_context.error_policy is ErrorPolicy.RAISE or isinstance(
                    exc, _JOB_LEVEL_ERRORS
                ):
                    raise
                trace_id, span_id = record_stage_failure(exc)
                merge_failures.append(
                    StageFailure(
                        item_id=",".join(str(member_id) for member_id in member_ids),
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                        trace_id=trace_id,
                        span_id=span_id,
                    )
                )
                continue
            if rebuilt_components is not None:
                rebuilt_components.append((decisions, members))
            # Embedded per component, not batched after the loop, so a later
            # component's failure under ErrorPolicy.RAISE does not skip the
            # embeddings of components already committed above.
            resolved_vector_failures.extend(
                await embed_resolved_entities(
                    rebuild.resolved_entities,
                    embedder=stage_context.embedder,
                    graph_store=stage_context.graph_store,
                    error_policy=stage_context.error_policy,
                    pending_job_id=stage_context.job_id,
                    deferred=stage_context.deferred,
                    vector_sync=stage_context.vector_sync,
                )
            )
            refused_matches += len(rebuild.refused_decisions)
    return resolved_vector_failures, refused_matches


async def _domain_relation_records(
    relations: list[ExtractedRelation],
    mention_to_entity: dict[int, UUID],
    *,
    graph_store: GraphStore,
    pending_job_id: str | None,
    error_policy: ErrorPolicy,
    failures: list[StageFailure],
) -> tuple[list[RelationRecord], list[DroppedCount]]:
    """Map relations onto survivors and merge them with stored relations.

    A failed lookup is appended to ``failures`` and its triples are treated as
    having no stored relation, unless ``error_policy`` is ``RAISE``.

    Returns:
        Relation records and counts of relations with missing endpoints or
        endpoints that became one entity.
    """
    # Domain relation triples: (src_id, tgt_id, label) with the chunks that
    # asserted them, unioned within this call.
    triple_to_chunk_ids: dict[tuple[UUID, UUID, str], list[UUID]] = {}
    # The highest confidence among the mentions of a triple. Mentions without
    # a confidence do not lower it, and a triple with none has no entry.
    triple_confidence: dict[tuple[UUID, UUID, str], float] = {}
    triple_extractors: dict[tuple[UUID, UUID, str], set[str]] = {}
    unmapped: Counter[str] = Counter()
    self_loops: Counter[str] = Counter()
    for rel in relations:
        src_id = mention_to_entity.get(rel.source_index)
        tgt_id = mention_to_entity.get(rel.target_index)
        if src_id is None or tgt_id is None:
            unmapped[rel.label] += 1
            continue
        if src_id == tgt_id:
            self_loops[rel.label] += 1
            continue
        key = (src_id, tgt_id, rel.label)
        chunk_id_list = triple_to_chunk_ids.setdefault(key, [])
        if rel.chunk_id not in chunk_id_list:
            chunk_id_list.append(rel.chunk_id)
        if rel.confidence is not None:
            prior = triple_confidence.get(key)
            triple_confidence[key] = (
                rel.confidence if prior is None else max(prior, rel.confidence)
            )
        triple_extractors.setdefault(key, set()).update(rel.extractors)

    existing_relations = await _global_relation_lookup(
        list(triple_to_chunk_ids.keys()),
        graph_store=graph_store,
        job_id=pending_job_id,
        error_policy=error_policy,
        failures=failures,
    )

    relation_records: list[RelationRecord] = []
    for (src_id, tgt_id, rel_type), chunk_ids in triple_to_chunk_ids.items():
        existing = existing_relations.get((src_id, tgt_id, rel_type))
        if existing is not None:
            existing_id, existing_source_chunk_ids = existing
            union_ids = list(dict.fromkeys([*existing_source_chunk_ids, *chunk_ids]))
            rel_id = existing_id
            canonical_id = None
        else:
            # A new relation is written under a job-scoped id; the commit folds
            # it into the canonical id.
            canonical_id = relation_id(src_id, tgt_id, rel_type)
            rel_id = (
                pending_relation_id(UUID(pending_job_id), canonical_id)
                if pending_job_id is not None
                else canonical_id
            )
            union_ids = list(dict.fromkeys(chunk_ids))

        key = (src_id, tgt_id, rel_type)
        properties: dict[str, object] = {}
        if (confidence := triple_confidence.get(key)) is not None:
            properties["confidence"] = confidence
        if extractors := sorted(triple_extractors.get(key, ())):
            properties["extractors"] = extractors
        relation = Relation(
            id=rel_id,
            type=rel_type,
            source_id=src_id,
            target_id=tgt_id,
            properties=properties,
            source_chunk_ids=union_ids,
        )
        record = relation.to_relation_record()
        if canonical_id is not None and pending_job_id is not None:
            record.properties["_canonical_id"] = str(canonical_id)
        relation_records.append(record)
    dropped = [
        *(
            DroppedCount(
                kind="relation", label=label, reason="unmapped_endpoint", count=count
            )
            for label, count in sorted(unmapped.items())
        ),
        *(
            DroppedCount(
                kind="relation", label=label, reason="merged_self_loop", count=count
            )
            for label, count in sorted(self_loops.items())
        ),
    ]
    return relation_records, dropped


async def _mentioned_in_records(
    entities: list[ExtractedEntity],
    mention_to_entity: dict[int, UUID],
    *,
    graph_store: GraphStore,
    error_policy: ErrorPolicy,
    failures: list[StageFailure],
) -> list[RelationRecord]:
    """Build one MENTIONED_IN edge per real mention, reusing stored edge ids."""
    # One edge per (chunk, entity) pair, for real mentions only. Synthetic
    # persisted-candidate indices (>= len(entities)) carry no chunk evidence
    # from this call: their chunks were never written.
    mentioned_pairs: set[tuple[UUID, UUID]] = set()
    for mention_index, entity_id in mention_to_entity.items():
        if mention_index >= len(entities):
            continue
        mentioned_pairs.add((entities[mention_index].chunk_id, entity_id))

    # Look up by endpoint rather than trusting mentioned_in_id() alone,
    # so an edge whose stored id differs from the recomputed one is
    # found instead of duplicated on re-ingest.
    existing_mentioned_map = await _global_relation_lookup(
        [
            (chunk_id, entity_id, "MENTIONED_IN")
            for chunk_id, entity_id in mentioned_pairs
        ],
        graph_store=graph_store,
        error_policy=error_policy,
        failures=failures,
    )

    mentioned_in_records: list[RelationRecord] = []
    for chunk_id, entity_id in mentioned_pairs:
        existing = existing_mentioned_map.get((chunk_id, entity_id, "MENTIONED_IN"))
        edge_id = (
            existing[0]
            if existing is not None
            else mentioned_in_id(chunk_id, entity_id)
        )
        mentioned_in_records.append(
            RelationRecord(
                id=edge_id,
                type="MENTIONED_IN",
                start_id=chunk_id,
                end_id=entity_id,
                properties={"created_at": datetime.now().isoformat()},
            )
        )
    return mentioned_in_records


async def _global_relation_lookup(
    triples: list[tuple[UUID, UUID, str]],
    *,
    graph_store: GraphStore,
    error_policy: ErrorPolicy,
    failures: list[StageFailure],
    job_id: UUID | str | None = None,
) -> dict[tuple[UUID, UUID, str], tuple[UUID, list[UUID]]]:
    """Return each triple's already-persisted relation id and source_chunk_ids.

    One batched read per distinct relation type present in triples. When a
    type's read or row parsing fails, the failure is appended to ``failures``
    and that type's triples are left out of the result, so they are treated as
    new relations.

    Args:
        triples: The (source_id, target_id, type) triples to look up.
        graph_store: Where the lookup runs.
        error_policy: ``RAISE`` propagates a failed read or parse. Any other
            policy records it and continues.
        failures: Receives one failure per relation type whose lookup failed.
        job_id: The active job whose pending relations are visible.

    Returns:
        A map from triple to its existing relation's (id, source_chunk_ids).
    """
    if not triples:
        return {}
    by_type: dict[str, list[tuple[UUID, UUID]]] = defaultdict(list)
    for src, tgt, triple_type in triples:
        by_type[triple_type].append((src, tgt))

    existing_by_triple: dict[tuple[UUID, UUID, str], tuple[UUID, list[UUID]]] = {}
    for rel_type, pairs in by_type.items():
        unique_pairs = list(dict.fromkeys(pairs))
        pair_params = [
            {"source_id": str(s), "target_id": str(t)} for s, t in unique_pairs
        ]
        query = fetch_relations_between_query(
            rel_type, job_id="job_id" if job_id is not None else None
        )
        read_params: dict[str, object] = {"pairs": pair_params}
        if job_id is not None:
            read_params["job_id"] = str(job_id)
        try:
            rows = await graph_store.execute_read(query, read_params)
            type_relations: dict[tuple[UUID, UUID, str], tuple[UUID, list[UUID]]] = {}
            for row in rows:
                src = UUID(str(row["source_id"]))
                tgt = UUID(str(row["target_id"]))
                rel_id = UUID(str(row["id"]))
                raw_source_chunk_ids = row.get("source_chunk_ids") or []
                source_chunk_ids = [UUID(str(x)) for x in raw_source_chunk_ids]
                type_relations[(src, tgt, rel_type)] = (rel_id, source_chunk_ids)
        except Exception as exc:  # noqa: BLE001
            if error_policy is ErrorPolicy.RAISE:
                raise
            trace_id, span_id = record_stage_failure(exc)
            failures.append(
                StageFailure(
                    item_id=rel_type,
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    trace_id=trace_id,
                    span_id=span_id,
                )
            )
            continue
        existing_by_triple.update(type_relations)
    return existing_by_triple
