"""The post-commit work of a Cutover Job.

``finish_job`` is the one definition of what a job does after it commits. The
live calls run it right after the commit and crash recovery runs it for a
job that died after its commit, so both leave the same graph.
"""

from uuid import UUID

from opentelemetry.trace import Tracer

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.data_models.vector_record import (
    VectorKind,
    VectorTarget,
    VectorWork,
)
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion._relation_vectors import (
    PartialRelationWriteError,
    delete_unlisted_relation_texts,
    mark_relation_texts_outdated,
    refresh_relation_vectors,
)
from agrag.ingestion._resolution_maintenance import advance_matching
from agrag.ingestion.match_questions import DEFAULT_LLM_CONCURRENCY
from agrag.ingestion.resolved_entities import (
    prune_orphaned_entities,
    rebuild_resolved_entities,
)
from agrag.ingestion.vector_sync import VectorSync
from agrag.loaders.types import ErrorPolicy
from agrag.observability import record_stage_failure
from agrag.vectordb.base import VectorStore


async def finish_job(
    affected_entity_ids: list[UUID],
    component_seed_ids: list[UUID],
    created_entity_ids: list[UUID],
    vector_work: VectorWork,
    *,
    graph_store: GraphStore,
    schema: GraphSchema,
    embedder: Embedder,
    tracer: Tracer,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    error_policy: ErrorPolicy = ErrorPolicy.RAISE,
    vector_store: VectorStore | None = None,
    vector_sync: VectorSync | None = None,
    llm_enabled: bool = True,
) -> list[StageFailure]:
    """Run the cleanup phase of one committed Cutover Job.

    A pending job never deletes the resolved entity it supersedes, so
    after the commit this prunes the entities that lost their last evidence,
    then rebuilds the resolved entity of each group the pruned entities left
    behind, together with any seeds an earlier attempt recorded. It removes
    the vectors of what it deleted, writes the vectors of the committed
    records, and then asks the match questions that the created and
    affected entities make possible (see ``advance_matching``). Pruned
    entities are gone before the candidate search, so they cannot take
    candidate slots from live ones. Then it stores the texts of the
    relationships that need them (see ``refresh_relation_vectors``), and
    deletes the external relation texts that the job captured and no
    relationship lists now. When the refresh failed, those texts are marked
    out of date first, so their vectors are removed although the embedder is
    down. The live calls and crash recovery both run it, with the lists the
    job recorded. Running it again changes nothing.

    Args:
        affected_entity_ids: Entities that may have lost their last
            evidence; the only ones pruning may remove.
        component_seed_ids: One member id per group to rebuild, as recorded on
            the job by an earlier attempt. A live run passes none.
        created_entity_ids: Entities the job created. Their questions are
            asked against the committed graph. A failure here is recorded,
            never raised.
        vector_work: Vector writes and deletes recorded by the commit plan.
        graph_store: The store the job wrote to.
        schema: The graph schema.
        embedder: Embeds entity names for the match candidate search.
        tracer: A tracer to record spans.
        llm_concurrency: Maximum concurrent server LLM calls.
        error_policy: RAISE propagates the first failure; any other
            policy records it and continues. Recovery uses RAISE, so a
            failure leaves the job in ``cleaning`` for a later open.
        vector_store: External vector index for resolution candidates, or None.
        vector_sync: Synchronizes vectors after graph cleanup completes.
        llm_enabled: Whether a model may verify ambiguous pairs during
            cleanup. False keeps cleanup free of resolution LLM calls.

    Returns:
        The failures recorded while rebuilding and reconciling.
    """
    pruned = await prune_orphaned_entities(affected_entity_ids, graph_store=graph_store)
    failures = await rebuild_seeded_components(
        list(dict.fromkeys([*component_seed_ids, *pruned.seed_ids])),
        graph_store=graph_store,
        schema=schema,
        tracer=tracer,
        error_policy=error_policy,
    )
    if vector_sync is not None:
        deletes: dict[VectorKind, list[UUID]] = {}
        for target in vector_work.deletes:
            if target.kind is not VectorKind.RELATION:
                deletes.setdefault(target.kind, []).append(target.id)
        if affected_entity_ids:
            deletes.setdefault(VectorKind.ENTITY, []).extend(affected_entity_ids)
        for kind, ids in deletes.items():
            try:
                await vector_sync.delete_absent(kind, list(dict.fromkeys(ids)))
            except Exception as exc:  # noqa: BLE001
                failures.append(
                    _vector_failure(
                        exc,
                        [VectorTarget(kind=kind, id=vector_id) for vector_id in ids],
                    )
                )
    if vector_sync is not None:
        try:
            failures.extend(await vector_sync.sync_committed(vector_work.targets))
        except Exception as exc:  # noqa: BLE001
            failures.append(_vector_failure(exc, vector_work.targets))
    failures.extend(
        await advance_matching(
            [*created_entity_ids, *affected_entity_ids],
            schema=schema,
            graph_store=graph_store,
            embedder=embedder,
            tracer=tracer,
            llm_concurrency=llm_concurrency,
            vector_store=vector_store,
            llm_enabled=llm_enabled,
        )
    )
    refresh_error = await refresh_relation_vectors(
        graph_store,
        embedder,
        schema,
        vector_store=vector_store,
        entity_ids=[
            *created_entity_ids,
            *affected_entity_ids,
            *component_seed_ids,
            *pruned.seed_ids,
        ],
    )
    if isinstance(refresh_error, PartialRelationWriteError):
        failures.append(
            _vector_failure(
                refresh_error,
                [
                    VectorTarget(kind=VectorKind.RELATION, id=text_id)
                    for text_id in refresh_error.text_ids
                ],
            )
        )
    relation_texts = [
        target.id
        for target in vector_work.deletes
        if target.kind is VectorKind.RELATION
    ]
    if vector_store is not None and relation_texts:
        try:
            if refresh_error is not None:
                await mark_relation_texts_outdated(graph_store, relation_texts)
            await delete_unlisted_relation_texts(
                graph_store, vector_store, relation_texts
            )
        except Exception as exc:  # noqa: BLE001
            failures.append(
                _vector_failure(
                    exc,
                    [
                        VectorTarget(kind=VectorKind.RELATION, id=text_id)
                        for text_id in relation_texts
                    ],
                )
            )
    return failures


def _vector_failure(error: Exception, targets: list[VectorTarget]) -> StageFailure:
    """Convert a vector cleanup error to the shared stage-failure shape."""
    trace_id, span_id = record_stage_failure(error)
    return StageFailure(
        item_id=",".join(str(target.id) for target in targets),
        error_type=type(error).__name__,
        error_message=str(error),
        trace_id=trace_id,
        span_id=span_id,
    )


async def rebuild_seeded_components(
    component_seed_ids: list[UUID],
    *,
    graph_store: GraphStore,
    schema: GraphSchema,
    tracer: Tracer,
    error_policy: ErrorPolicy,
) -> list[StageFailure]:
    """Rebuild the resolved entity of each committed component.

    Args:
        component_seed_ids: One member id per component to rebuild.
        graph_store: The store the job wrote to.
        schema: The graph schema.
        tracer: A tracer to record spans.
        error_policy: RAISE propagates the first failure; any other
            policy records it and continues.

    Returns:
        The recorded failures.
    """
    with tracer.start_as_current_span(
        "agrag.merge.rebuild_components",
        attributes={"agrag.component_count": len(component_seed_ids)},
    ):
        failures: list[StageFailure] = []
        for seed_id in component_seed_ids:
            with tracer.start_as_current_span("agrag.merge.rebuild_component") as span:
                try:
                    results = await rebuild_resolved_entities(
                        [seed_id],
                        graph_store=graph_store,
                        schema=schema,
                    )
                except Exception as exc:  # noqa: BLE001
                    if error_policy is ErrorPolicy.RAISE:
                        raise
                    trace_id, span_id = record_stage_failure(exc)
                    failures.append(
                        StageFailure(
                            item_id=str(seed_id),
                            error_type=type(exc).__name__,
                            error_message=str(exc),
                            trace_id=trace_id,
                            span_id=span_id,
                        )
                    )
                    continue
                for result in results:
                    for resolved in result.resolved_entities:
                        span.set_attribute(
                            "agrag.member_count", len(resolved.member_ids)
                        )
        return failures
