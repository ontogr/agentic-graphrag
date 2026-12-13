"""Entity resolution stage of one ingestion batch.

The stage matches the batch's mentions against each other and against the
entities already in the graph. Its output feeds the merge stage.
"""

from dataclasses import dataclass

from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.ingestion._stage_context import StageContext
from agrag.ingestion.resolve import resolve_batch
from agrag.ingestion.resolve.resolution import BatchResolution
from agrag.ingestion.stats import ResolutionStats


@dataclass(frozen=True)
class ResolveStageResult:
    """The resolver output for one batch and the stats derived from it.

    Attributes:
        batch: The matches, groups and failures the merge stage consumes.
        stats: The resolution counts reported in the AddResult.
    """

    batch: BatchResolution
    stats: ResolutionStats


async def resolve_stage(
    entities: list[ExtractedEntity],
    stage_context: StageContext,
    *,
    graph_schema: GraphSchema,
) -> ResolveStageResult:
    """Resolve the batch's mentions and count what the resolver decided.

    Args:
        entities: The mentions extracted from this batch's chunks.
        stage_context: The store that holds persisted candidates, the embedder, the
            error policy, the job and the tracer.
        graph_schema: The schema whose entity labels scope the resolver.

    Returns:
        The resolver output and its counts.
    """
    batch = await resolve_batch(
        entities,
        graph_store=stage_context.graph_store,
        embedder=stage_context.embedder,
        vector_store=stage_context.vector_store,
        entity_labels=[entity.label for entity in graph_schema.entities],
        tracer=stage_context.tracer,
        error_policy=stage_context.error_policy,
        job_id=stage_context.job_id,
    )
    resolver_result = batch.result
    in_batch_groups = (
        sum(
            1
            for group in resolver_result.groups
            if sum(index < len(entities) for index in group.entity_indices) >= 2
        )
        if resolver_result is not None
        else 0
    )
    stats = ResolutionStats(
        exact_match_hits=len(batch.exact_matches),
        in_batch_groups=in_batch_groups,
    )
    return ResolveStageResult(batch=batch, stats=stats)
