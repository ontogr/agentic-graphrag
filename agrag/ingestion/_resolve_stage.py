"""Entity resolution stage of one ingestion batch.

The stage matches the batch's mentions against each other and against the
entities already in the graph. Its output feeds the merge stage.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.extraction import ExtractedEntity, ExtractedRelation
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.ingestion._stage_context import StageContext
from agrag.ingestion.reports import AddResult
from agrag.ingestion.resolve import resolve_batch
from agrag.ingestion.resolve.resolution import BatchResolution
from agrag.ingestion.resolve.zone_classifier import DEFAULT_LLM_CONCURRENCY
from agrag.ingestion.stats import ResolutionStats


logger = logging.getLogger(__name__)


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
    relations: list[ExtractedRelation],
    chunks: list[Chunk],
    stage_context: StageContext,
    *,
    graph_schema: GraphSchema,
    max_llm_pairs: int,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    on_progress: Callable[[AddResult], None] | None = None,
    llm_enabled: bool = True,
) -> ResolveStageResult:
    """Resolve the batch's mentions and count what the resolver decided.

    Args:
        entities: The mentions extracted from this batch's chunks.
        relations: The relations extracted from this batch's chunks.
        chunks: The chunks of this batch, used as context for the resolver.
        stage_context: The store that holds persisted candidates, the embedder, the
            error policy, the job and the tracer.
        graph_schema: The schema whose entity labels scope the resolver.
        max_llm_pairs: The cap on LLM verifications for this batch.
        llm_concurrency: Maximum concurrent LLM verification requests.
        on_progress: Receives resolver progress as partial AddResults.
        llm_enabled: Whether ambiguous pairs may use a server-side LLM.

    Returns:
        The resolver output and its counts.
    """
    chunks_by_id = {chunk.id: chunk for chunk in chunks if chunk.id is not None}
    progress = ResolutionStats()

    def _report_progress(done: int, total: int, elapsed: float) -> None:
        nonlocal progress
        progress = progress.model_copy(
            update={
                "batches_done": done,
                "batches_total": total,
                "elapsed_seconds": elapsed,
            }
        )
        if on_progress is not None:
            try:
                on_progress(AddResult(resolution=progress))
            except Exception:  # noqa: BLE001
                logger.warning("Resolution progress callback failed", exc_info=True)

    batch = await resolve_batch(
        entities,
        relations,
        chunks_by_id,
        graph_store=stage_context.graph_store,
        embedder=stage_context.embedder,
        vector_store=stage_context.vector_store,
        entity_labels=[entity.label for entity in graph_schema.entities],
        schema=graph_schema,
        tracer=stage_context.tracer,
        max_llm_pairs=max_llm_pairs,
        llm_concurrency=llm_concurrency,
        error_policy=stage_context.error_policy,
        job_id=stage_context.job_id,
        on_progress=_report_progress,
        llm_enabled=llm_enabled,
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
        ambiguous_count=resolver_result.ambiguous_count
        if resolver_result is not None
        else 0,
        failed_llm_requests=resolver_result.failed_llm_requests
        if resolver_result is not None
        else 0,
        cap_truncated_pairs=resolver_result.cap_truncated_pairs
        if resolver_result is not None
        else 0,
        llm_unavailable_pairs=(
            resolver_result.llm_unavailable_pairs if resolver_result is not None else 0
        ),
        batches_done=progress.batches_done,
        batches_total=progress.batches_total,
        elapsed_seconds=progress.elapsed_seconds,
    )
    return ResolveStageResult(batch=batch, stats=stats)
