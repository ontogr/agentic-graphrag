"""Entity resolution stage of one ingestion batch.

The stage finds the persisted entity of each mention and groups the mentions
that share one raw entity. Its output feeds the merge stage.
"""

from dataclasses import dataclass

from agrag.common.data_models.extraction import ExtractedEntity
from agrag.ingestion._stage_context import StageContext
from agrag.ingestion.resolve import resolve_batch
from agrag.ingestion.resolve.resolution import BatchResolution
from agrag.ingestion.stats import ResolutionStats


@dataclass(frozen=True)
class ResolveStageResult:
    """The resolution output for one batch and the stats derived from it.

    Attributes:
        batch: The exact matches and groups the merge stage consumes.
        stats: The resolution counts reported in the AddResult.
    """

    batch: BatchResolution
    stats: ResolutionStats


async def resolve_stage(
    entities: list[ExtractedEntity],
    stage_context: StageContext,
) -> ResolveStageResult:
    """Find the batch's exact matches and count them.

    Args:
        entities: The mentions extracted from this batch's chunks.
        stage_context: The graph store that holds the persisted raw entities, the job
            and the tracer.

    Returns:
        The resolution output and its counts.
    """
    batch = await resolve_batch(
        entities,
        graph_store=stage_context.graph_store,
        tracer=stage_context.tracer,
        job_id=stage_context.job_id,
    )
    stats = ResolutionStats(exact_match_hits=len(batch.exact_matches))
    return ResolveStageResult(batch=batch, stats=stats)
