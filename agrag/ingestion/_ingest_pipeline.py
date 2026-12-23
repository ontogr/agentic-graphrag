"""Shared per-batch ingestion core for ``Graph.add()`` and ``Graph.update()``.

This module is internal. It owns the extract-resolve-merge-write pipeline
that runs over already-chunked input, with every dependency passed
explicitly rather than read from ``Graph``. ``Graph.add()`` calls
``ingest_chunks`` once per call after its own walk/chunk loop;
``Graph.update()`` calls it directly for the fresh-content case. This
module has no ``Graph`` import and cannot reach into ``Graph``'s private
state.
"""

import asyncio
import contextlib
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from opentelemetry.trace import Tracer
from pydantic import BaseModel, ConfigDict, Field

from agrag.chunking.chunker import ChunkPlacement
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.claim import CLAIM_LABEL, Claim
from agrag.common.data_models.client_work import ChunkLlmWork
from agrag.common.data_models.document import Document, SourceName
from agrag.common.data_models.dropped import DroppedCount, sum_dropped
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import (
    ExtractedClaim,
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_record import DeferredWrites
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.stage_failure import StageFailure, cap_failures
from agrag.common.data_models.vector_record import VectorKind
from agrag.common.graph_rows import node_properties, row_node
from agrag.cypher.entities import (
    clear_chunk_embedding_query,
    clear_property_query,
    load_chunks_by_id_query,
    set_chunk_embedding_query,
    set_embedding_query,
)
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion._deferred import write_or_defer
from agrag.ingestion._escalation import (
    accept_escalated,
    combine_results,
    keep_primary,
    kept_entities,
    labels_with_properties,
    plan_escalation,
)
from agrag.ingestion._merge_stage import MergeStageResult, merge_stage
from agrag.ingestion._resolve_stage import resolve_stage
from agrag.ingestion._stage_context import StageContext
from agrag.ingestion._storage import (
    WriteOutcome,
    write_claims_stage,
    write_nodes_stage,
    write_relations_stage,
)
from agrag.ingestion.extract import (
    Extractor,
    LLMExtractor,
    validate_extraction,
    with_extraction_id,
)
from agrag.ingestion.reports import AddResult
from agrag.ingestion.reports.escalation_report import EscalationReport
from agrag.ingestion.resolved_entities import _JOB_LEVEL_ERRORS, MatchComponent
from agrag.ingestion.settings import (
    CLIENT_EXTRACTION_PROMPT_ID,
    ExtractionSettings,
    effective_mode,
)
from agrag.ingestion.stats import (
    ExtractionStats,
    IngestStats,
    MergeStats,
    ResolutionStats,
    StorageStats,
)
from agrag.ingestion.vector_sync import VectorSync
from agrag.loaders.types import ErrorPolicy
from agrag.observability import (
    get_tracer,
    record_stage_failure,
)
from agrag.vectordb.base import VectorStore


# Names this long are usually whole sentences that cannot match other mentions.
_LONG_ENTITY_NAME_CHARS = 120


async def _run_extractor(
    chunks: Sequence[Chunk],
    *,
    extractor: Extractor | LLMExtractor,
    schema: GraphSchema,
    raise_errors: bool,
    tracer: Tracer,
    phase: str,
    candidates: Sequence[Sequence[ExtractedEntity]] | None = None,
    source_names: Mapping[UUID, SourceName | None] | None = None,
) -> list[ExtractionResult | StageFailure]:
    """Run one extractor over chunks, keeping its own concurrency limit.

    Args:
        chunks: The chunks to read.
        extractor: The extractor to call. The first phase passes an
            ``Extractor``. The LLM phase passes an ``LLMExtractor``. Its
            ``max_concurrency`` sets the semaphore, so a phase never runs more
            calls than its extractor allows.
        schema: The schema to extract against.
        raise_errors: ``True`` raises the first error and cancels the other
            calls. ``False`` turns each error into a ``StageFailure``.
        tracer: The tracer for the per-chunk spans.
        phase: ``"primary"`` or ``"escalation"``, recorded on each span.
        candidates: For the escalation phase, the kept first-phase entities of
            each chunk, in the order of ``chunks``. Only an ``LLMExtractor``
            receives them. ``None`` leaves the model without candidates.
        source_names: Source names keyed by document node id. Only an
            ``LLMExtractor`` receives the matching source name.

    Returns:
        One result or failure per chunk, in the order of ``chunks``.
    """
    semaphore = asyncio.Semaphore(extractor.max_concurrency or 8)

    async def _extract_one(
        chunk: Chunk, position: int
    ) -> ExtractionResult | StageFailure:
        async with semaphore:
            with tracer.start_as_current_span(
                "agrag.extraction.extract_chunk",
                attributes={
                    "agrag.chunk_id": str(chunk.id),
                    "agrag.extraction.phase": phase,
                },
            ) as span:
                try:
                    if isinstance(extractor, LLMExtractor):
                        result = await extractor.extract(
                            chunk,
                            schema,
                            candidates=(
                                candidates[position] if candidates is not None else None
                            ),
                            source_name=(
                                source_names.get(chunk.document_node_id)
                                if source_names is not None
                                else None
                            ),
                        )
                    else:
                        result = await extractor.extract(chunk, schema)
                    # Every extractor goes through the schema check, so an LLM
                    # label the schema does not declare never reaches the graph.
                    result = validate_extraction(result, schema)
                except Exception as exc:
                    if raise_errors:
                        raise
                    trace_id, span_id = record_stage_failure(exc)
                    return StageFailure(
                        item_id=str(chunk.id),
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                        trace_id=trace_id,
                        span_id=span_id,
                    )
                span.set_attribute("agrag.entities_extracted", len(result.entities))
                span.set_attribute("agrag.relations_extracted", len(result.relations))
                span.set_attribute(
                    "agrag.dropped_extracted", sum(d.count for d in result.dropped)
                )
                span.set_attribute(
                    "agrag.long_entity_names",
                    sum(
                        len(entity.text) > _LONG_ENTITY_NAME_CHARS
                        for entity in result.entities
                    ),
                )
                return result

    tasks = [
        asyncio.ensure_future(_extract_one(chunk, position))
        for position, chunk in enumerate(chunks)
    ]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


async def _escalate(
    chunks: list[Chunk],
    outcomes: list[ExtractionResult | StageFailure],
    *,
    llm_extractor: LLMExtractor,
    schema: GraphSchema,
    settings: ExtractionSettings,
    tracer: Tracer,
    source_names: Mapping[UUID, SourceName | None] | None = None,
) -> tuple[list[ExtractionResult | StageFailure], list[StageFailure], EscalationReport]:
    """Run the LLM extractor on the weakest eligible chunks of a batch.

    The LLM extractor gets the kept entities of the first result as candidates.
    Used in ``hybrid`` only. An error in an LLM call never raises out of this
    function, whatever the error policy: the chunk already has a good first
    result, and one failed call must not discard the paid results of the other
    chunks. A chunk whose call raised, or whose answer parsed to no entities
    while the first result had some, keeps its first result and counts in
    ``failed``.

    Args:
        chunks: The chunks of the batch.
        outcomes: The first extractor's result or failure for each chunk.
        llm_extractor: The LLM extractor.
        schema: The schema to extract against.
        settings: The thresholds and the budget.
        tracer: The tracer for the batch span and the per-chunk spans.
        source_names: Source names keyed by document node id.

    Returns:
        The outcomes with each accepted LLM result combined in, the failures of
        the LLM calls, and the batch report (``primary_seconds`` is left for
        the caller).
    """
    results = [
        outcome if isinstance(outcome, ExtractionResult) else None
        for outcome in outcomes
    ]
    with tracer.start_as_current_span("agrag.extraction.escalate") as span:
        plan = plan_escalation(
            results,
            settings,
            chunks=chunks,
            property_labels=labels_with_properties(schema),
        )
        report = plan.report(len(chunks))
        span.set_attribute("agrag.chunks_total", report.total)
        span.set_attribute("agrag.chunks_eligible", report.eligible)
        span.set_attribute("agrag.chunks_escalated", report.escalated)
        span.set_attribute("agrag.chunks_zero_relation", plan.zero_relation)
        if not plan.selected:
            return outcomes, [], report
        # Weakest first: with a limit below the batch size the weakest chunks
        # start first, so an interrupted run has spent its calls where they
        # matter most.
        started = time.perf_counter()
        escalated = await _run_extractor(
            [chunks[position] for position in plan.selected],
            extractor=llm_extractor,
            schema=schema,
            raise_errors=False,
            tracer=tracer,
            phase="escalation",
            candidates=[
                kept_entities(first, settings)
                if (first := results[position]) is not None
                else []
                for position in plan.selected
            ],
            source_names=source_names,
        )
        seconds = time.perf_counter() - started
        merged = list(outcomes)
        failures: list[StageFailure] = []
        failed = 0
        for position, outcome in zip(plan.selected, escalated, strict=True):
            first = results[position]
            if isinstance(outcome, StageFailure):
                failures.append(outcome)
                failed += 1
            elif first is not None:
                if accept_escalated(first, outcome):
                    merged[position] = validate_extraction(
                        combine_results(first, outcome), schema
                    )
                else:
                    merged[position] = validate_extraction(
                        keep_primary(first, outcome), schema
                    )
                    failed += 1
        span.set_attribute("agrag.chunks_failed", failed)
    report = report.model_copy(update={"failed": failed, "escalation_seconds": seconds})
    return merged, failures, report


async def _extract_llm_only(
    chunks: list[Chunk],
    *,
    schema: GraphSchema,
    error_policy: ErrorPolicy,
    llm_extractor: LLMExtractor,
    tracer: Tracer,
    source_names: Mapping[UUID, SourceName | None] | None = None,
) -> tuple[list[ExtractionResult | StageFailure], list[StageFailure], EscalationReport]:
    """Run the LLM extractor on every chunk, with no candidates.

    A failed call follows ``error_policy``. Under ``RAISE`` the error stops the
    batch. Under ``SKIP`` and ``QUARANTINE`` it becomes a ``StageFailure`` and
    counts in ``failed``. A parsed empty answer is a valid empty result.

    Args:
        chunks: The chunks of the batch.
        schema: The schema to extract against.
        error_policy: The run's error policy.
        llm_extractor: The LLM extractor.
        source_names: Source names keyed by document node id.
        tracer: The tracer for the per-chunk spans.

    Returns:
        One outcome per chunk in order, the failures of the LLM calls, and the
        batch report (``primary_seconds`` is left for the caller).
    """
    started = time.perf_counter()
    answers = await _run_extractor(
        chunks,
        extractor=llm_extractor,
        schema=schema,
        raise_errors=error_policy is ErrorPolicy.RAISE,
        tracer=tracer,
        phase="escalation",
        source_names=source_names,
    )
    seconds = time.perf_counter() - started
    failures = [answer for answer in answers if isinstance(answer, StageFailure)]
    report = EscalationReport(
        mode="llm",
        total=len(chunks),
        escalated=len(chunks),
        failed=len(failures),
        escalation_seconds=seconds,
    )
    return answers, failures, report


class ExtractionBatch(BaseModel):
    """What the extractors found in one batch of chunks.

    Attributes:
        entities: The mentions of every chunk that extracted, in chunk order.
        relations: The relations, with indices shifted by the batch offset.
        claims: The claims, with indices shifted by the batch offset.
        failures: One StageFailure per chunk, escalation call or relation that
            failed. The first extractor's failures come first.
        report: How the escalation tier treated the batch.
        dropped: Discards kept for statistics.
        llm_work: Client-mode work keyed by chunk id, in the order chunks are
            listed back to the client. Empty in other modes.
    """

    model_config = ConfigDict(frozen=True)

    entities: list[ExtractedEntity]
    relations: list[ExtractedRelation]
    claims: list[ExtractedClaim] = Field(default_factory=list)
    failures: list[StageFailure]
    report: EscalationReport
    dropped: list[DroppedCount] = Field(default_factory=list)
    llm_work: dict[UUID, ChunkLlmWork] = Field(default_factory=dict)


async def extract_chunks(  # noqa: PLR0912, PLR0915
    chunks: list[Chunk],
    *,
    start_index: int,
    extractor: Extractor | LLMExtractor | None,
    schema: GraphSchema,
    error_policy: ErrorPolicy,
    settings: ExtractionSettings,
    llm_extractor: LLMExtractor | None = None,
    client_results: Mapping[UUID, ExtractionResult] | None = None,
    client_work: Mapping[UUID, ChunkLlmWork] | None = None,
    source_names: Mapping[UUID, SourceName | None] | None = None,
    tracer: Tracer | None = None,
) -> ExtractionBatch:
    """Extract a batch in the mode that the settings and the LLM slot resolve to.

    The mode comes from ``effective_mode``. In ``gliner`` the first extractor
    reads every chunk and nothing else runs. In ``hybrid`` the weakest eligible
    chunks then go to ``llm_extractor``, up to ``settings.escalation_budget`` of
    the batch, with the first result as candidates. In ``llm`` the first
    extractor is skipped, and every chunk goes to ``llm_extractor`` with no
    candidates. The budget and the threshold apply only in ``hybrid``.

    ``error_policy`` applies to the first extractor in ``gliner`` and
    ``hybrid``, and to the LLM extractor in ``llm``. In ``hybrid`` an error in
    the LLM extractor never raises: the chunk keeps its first result.

    The caller decides the batch: a walk batch for ``Graph.add`` and one
    document for ``Graph.update``.

    Args:
        chunks: The chunks of the batch.
        start_index: The entity index offset of this batch in the whole call.
        extractor: The first extractor, run on every chunk in ``gliner`` and
            ``hybrid``.
        schema: The schema to extract against.
        error_policy: How to treat a failed call of the extractor that the mode
            runs first (the first extractor, or the LLM extractor in ``llm``).
        settings: The mode, the escalation thresholds and the budget.
        llm_extractor: The LLM extractor, or ``None`` when the mode has no LLM.
        client_results: Previously accepted results keyed by chunk id. In
            client mode these are combined with the fresh local results so an
            in-place update keeps work the client already returned.
        client_work: The applied work records for those results, retained when
            the unchanged chunks are refreshed in place.
        source_names: Source names keyed by document node id for the LLM extractor.
        tracer: The tracer for the extraction spans.

    Returns:
        The batch: entities and relations in chunk order, the failures in phase
        order (first extractor, then LLM), and the report. The report names the
        effective mode and the time of each phase that ran.

    Raises:
        ValueError: If the settings mode is ``llm`` and ``llm_extractor`` is
            ``None``.
    """
    resolved_tracer = get_tracer(tracer)
    mode = effective_mode(settings)
    escalation_failures: list[StageFailure] = []
    llm_work: dict[UUID, ChunkLlmWork] = {}
    outcomes: list[ExtractionResult | StageFailure]
    if mode == "llm":
        if llm_extractor is None:
            raise ValueError("extraction mode 'llm' needs an llm_extractor")
        outcomes, escalation_failures, report = await _extract_llm_only(
            chunks,
            schema=schema,
            error_policy=error_policy,
            llm_extractor=llm_extractor,
            tracer=resolved_tracer,
            source_names=source_names,
        )
        primary_seconds = 0.0
    else:
        started = time.perf_counter()
        if mode == "client" and settings.mode == "llm":
            outcomes = [
                ExtractionResult(entities=[], relations=[], extractor_name="client")
                for _ in chunks
            ]
        else:
            if extractor is None:
                raise ValueError("local extraction requires an extractor")
            outcomes = await _run_extractor(
                chunks,
                extractor=extractor,
                schema=schema,
                raise_errors=error_policy is ErrorPolicy.RAISE,
                tracer=resolved_tracer,
                source_names=source_names,
                phase="primary",
            )
        primary_seconds = time.perf_counter() - started
        report = EscalationReport(total=len(chunks))
        if llm_extractor is not None and mode == "hybrid":
            outcomes, escalation_failures, report = await _escalate(
                chunks,
                outcomes,
                llm_extractor=llm_extractor,
                schema=schema,
                settings=settings,
                tracer=resolved_tracer,
                source_names=source_names,
            )
        elif mode == "client":
            client_settings = settings.model_copy(update={"escalation_budget": "all"})
            if settings.mode == "llm":
                ranked = list(range(len(chunks)))
                rank: dict[int, tuple[int, float]] = dict.fromkeys(ranked, (0, 0.0))
                report = EscalationReport(total=len(chunks), eligible=len(chunks))
            else:
                plan = plan_escalation(
                    [
                        outcome if isinstance(outcome, ExtractionResult) else None
                        for outcome in outcomes
                    ],
                    client_settings,
                    chunks=chunks,
                    property_labels=labels_with_properties(schema),
                )
                report = plan.report(len(chunks))
                ranked = plan.ranked
                rank = plan.rank
            for position in ranked:
                chunk = chunks[position]
                if chunk.id is None:
                    continue
                outcome = outcomes[position]
                if not isinstance(outcome, ExtractionResult):
                    continue
                rank_group, rank_score = rank[position]
                llm_work[chunk.id] = ChunkLlmWork(
                    chunk_id=chunk.id,
                    state="pending",
                    rank_group=rank_group,
                    rank_score=rank_score,
                    local_result=outcome.model_dump_json(),
                    client_prompt=CLIENT_EXTRACTION_PROMPT_ID,
                )
            if client_results:
                for position, chunk in enumerate(chunks):
                    if chunk.id is None or chunk.id not in client_results:
                        continue
                    first = outcomes[position]
                    if not isinstance(first, ExtractionResult):
                        continue
                    escalated = client_results[chunk.id]
                    if accept_escalated(first, escalated):
                        outcomes[position] = validate_extraction(
                            combine_results(first, escalated), schema
                        )
                    else:
                        outcomes[position] = validate_extraction(
                            keep_primary(first, escalated), schema
                        )
                    if client_work is not None and chunk.id in client_work:
                        llm_work[chunk.id] = client_work[chunk.id]
    report = report.model_copy(
        update={"mode": mode, "primary_seconds": primary_seconds}
    )
    entities: list[ExtractedEntity] = []
    relations: list[ExtractedRelation] = []
    claims: list[ExtractedClaim] = []
    failures: list[StageFailure] = []
    dropped: list[DroppedCount] = []
    for chunk, outcome in zip(chunks, outcomes, strict=True):
        if isinstance(outcome, StageFailure):
            if mode != "llm":
                failures.append(outcome)
            continue
        settled = with_extraction_id(outcome)
        offset = start_index + len(entities)
        entities.extend(settled.entities)
        dropped.extend(settled.dropped)
        for relation in settled.relations:
            try:
                shifted_relation = ExtractedRelation(
                    chunk_id=relation.chunk_id,
                    label=relation.label,
                    source_index=relation.source_index + offset,
                    target_index=relation.target_index + offset,
                    confidence=relation.confidence,
                    extractors=relation.extractors,
                    quote=relation.quote,
                )
            except Exception as exc:  # noqa: BLE001
                if error_policy is ErrorPolicy.RAISE:
                    raise
                with resolved_tracer.start_as_current_span(
                    "agrag.extraction.remap_relations",
                    attributes={"agrag.chunk_id": str(chunk.id)},
                ):
                    trace_id, span_id = record_stage_failure(exc)
                failures.append(
                    StageFailure(
                        item_id=str(chunk.id),
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                        trace_id=trace_id,
                        span_id=span_id,
                    )
                )
                continue
            relations.append(shifted_relation)
        for claim in settled.claims:
            try:
                shifted_claim = ExtractedClaim(
                    chunk_id=claim.chunk_id,
                    text=claim.text,
                    about_indexes=[index + offset for index in claim.about_indexes],
                    holder_index=(
                        None
                        if claim.holder_index is None
                        else claim.holder_index + offset
                    ),
                    polarity=claim.polarity,
                    modality=claim.modality,
                    spans=claim.spans,
                )
            except Exception as exc:  # noqa: BLE001
                if error_policy is ErrorPolicy.RAISE:
                    raise
                with resolved_tracer.start_as_current_span(
                    "agrag.extraction.remap_claims",
                    attributes={"agrag.chunk_id": str(chunk.id)},
                ):
                    trace_id, span_id = record_stage_failure(exc)
                failures.append(
                    StageFailure(
                        item_id=str(chunk.id),
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                        trace_id=trace_id,
                        span_id=span_id,
                    )
                )
                continue
            claims.append(shifted_claim)
    failures.extend(escalation_failures)
    return ExtractionBatch(
        entities=entities,
        relations=relations,
        claims=claims,
        failures=failures,
        report=report,
        dropped=dropped,
        llm_work=llm_work,
    )


@dataclass(frozen=True)
class EmbedStageResult:
    """The failures of one embedding stage.

    Attributes:
        failures: One StageFailure per embed or vector write that raised under
            an error policy other than RAISE.
    """

    failures: list[StageFailure]


@dataclass(frozen=True)
class BatchResult:
    """The stats of one batch and the structure nodes its write touched.

    Attributes:
        add_result: The stats of every stage of the batch.
        structure_node_ids: The Section, Table and Figure ids of the batch.
            A document update keeps these nodes when it closes the old version.
        created_entity_ids: The ids of the entities the batch created. The
            post-commit cleanup reconciles them against everything committed since.
    """

    add_result: AddResult
    structure_node_ids: list[UUID]
    created_entity_ids: list[UUID]


async def embed_chunks_stage(
    chunks: list[Chunk],
    chunk_ids: set[UUID],
    chunk_writes: WriteOutcome,
    stage_context: StageContext,
    *,
    embed_heading_path: bool,
) -> EmbedStageResult:
    """Embed the chunks of this batch that the graph holds, and write vectors.

    When the Chunk node write failed, upsert_nodes may still have committed its
    earlier batches. The stage then embeds whichever of this call's chunks the
    graph holds, so they do not stay unsearchable until the source is
    re-ingested.

    Args:
        chunks: The chunks of this batch.
        chunk_ids: The ids of the chunks this batch tried to write.
        chunk_writes: The outcome of the Chunk node write.
        stage_context: The stores, embedder, error policy, job and tracer.
        embed_heading_path: Whether the embedder gets each heading path above
            the chunk text.

    Returns:
        The failures of the lookup, embed and vector writes.

    Raises:
        Exception: The lookup, embed or a write failed and the error policy is
            ``RAISE``.
    """
    embeddable_ids = chunk_ids - chunk_writes.failed_ids
    failures: list[StageFailure] = []
    if not chunk_writes.wrote_any:
        embeddable_ids, lookup_failures = await _persisted_chunk_ids(
            stage_context, chunk_ids
        )
        failures.extend(lookup_failures)
    if not embeddable_ids:
        return EmbedStageResult(failures=failures)
    with stage_context.tracer.start_as_current_span(
        "agrag.storage.embed_chunks",
        attributes={"agrag.embedding.heading_context": embed_heading_path},
    ):
        embed_failures = await _embed_and_upsert_chunks(
            [chunk for chunk in chunks if chunk.id in embeddable_ids],
            embedder=stage_context.embedder,
            graph_store=stage_context.graph_store,
            error_policy=stage_context.error_policy,
            pending_job_id=stage_context.job_id,
            deferred=stage_context.deferred,
            vector_sync=stage_context.vector_sync,
            embed_heading_path=embed_heading_path,
        )
    return EmbedStageResult(failures=[*failures, *embed_failures])


async def embed_survivors_stage(
    survivors: dict[UUID, Entity],
    stage_context: StageContext,
) -> EmbedStageResult:
    """Refresh the embedding of each survivor that this batch merged.

    Args:
        survivors: The merged entities written by this call, keyed by id.
        stage_context: The stores, embedder, error policy, job and tracer. The tracer
            opens its span only when there are survivors.

    Returns:
        The failures of the embed and vector writes.

    Raises:
        Exception: The embed or a write failed and the error policy is
            ``RAISE``.
    """
    if not survivors:
        return EmbedStageResult(failures=[])
    with stage_context.tracer.start_as_current_span("agrag.storage.embed_survivors"):
        failures = await _embed_and_upsert_survivors(
            survivors,
            embedder=stage_context.embedder,
            graph_store=stage_context.graph_store,
            error_policy=stage_context.error_policy,
            pending_job_id=stage_context.job_id,
            deferred=stage_context.deferred,
            vector_sync=stage_context.vector_sync,
        )
    return EmbedStageResult(failures=failures)


async def _resolve_and_merge(
    entities: list[ExtractedEntity],
    relations: list[ExtractedRelation],
    chunks: list[Chunk],
    stage_context: StageContext,
    *,
    graph_schema: GraphSchema,
    rebuilt_components: list[MatchComponent] | None,
) -> tuple[ResolutionStats, MergeStageResult]:
    """Resolve and merge the mentions of a batch.

    A batch with no chunks has no mentions, so the resolver and the merge are
    skipped and their empty results are returned.
    """
    if not chunks:
        return ResolutionStats(), MergeStageResult(
            stats=MergeStats(),
            survivors={},
            created_entity_ids=[],
            resolved_vector_failures=[],
            relation_records=[],
            mentioned_in_records=[],
            mention_to_entity={},
        )
    resolution = await resolve_stage(entities, stage_context)
    merge = await merge_stage(
        entities,
        relations,
        resolution.batch,
        stage_context,
        graph_schema=graph_schema,
        rebuilt_components=rebuilt_components,
    )
    return resolution.stats, merge


async def ingest_chunks(
    chunks: list[Chunk],
    documents: list[Document],
    entities: list[ExtractedEntity],
    relations: list[ExtractedRelation],
    extraction_failures: list[StageFailure],
    *,
    graph_store: GraphStore,
    embedder: Embedder,
    graph_schema: GraphSchema,
    error_policy: ErrorPolicy,
    ingestion: IngestStats,
    placements: Mapping[UUID, ChunkPlacement],
    return_chunks: bool = False,
    job_id: UUID | str | None = None,
    rebuilt_components: list[MatchComponent] | None = None,
    tracer: Tracer | None = None,
    embed_heading_path: bool = True,
    dropped: Sequence[DroppedCount] = (),
    claims: Sequence[ExtractedClaim] = (),
    deferred: DeferredWrites | None = None,
    reuse_chunks: bool = False,
    vector_store: VectorStore | None = None,
    vector_sync: VectorSync | None = None,
    previous_chunk: Chunk | None = None,
    next_chunk: Chunk | None = None,
) -> BatchResult:
    """Resolve, merge, write and embed one batch of extracted chunks.

    With ``reuse_chunks`` the chunks already exist in the graph and stay as
    they are. Only the Document node, entities, relations and MENTIONED_IN
    edges are written, and the chunks are not embedded again.

    Args:
        chunks: The chunks of this batch.
        documents: The documents the chunks belong to.
        entities: The mentions extracted from the chunks.
        relations: The relations extracted from the chunks.
        dropped: Extractor discards for these chunks.
        claims: The claims extracted from the chunks, indexing into ``entities``.
        extraction_failures: Failures recorded before this stage.
        graph_store: The store every stage reads and writes.
        embedder: Embeds chunks, mentions and survivors.
        graph_schema: The schema the resolver and merge work against.
        error_policy: How a failed record, write or embed is reported.
        ingestion: The ingestion stats carried into the result.
        placements: Where each chunk sits in its document's structure.
        return_chunks: Whether the result carries the chunks.
        job_id: The in-flight cutover job, if any.
        rebuilt_components: When set, each rebuilt resolver component is
            appended with its decisions and members.
        tracer: Opens the spans. None disables them.
        embed_heading_path: Whether the chunk embedder gets each heading path.
        deferred: Receives the writes over committed rows that a job must not
            apply itself. Required when ``job_id`` is set; the caller replays
            it in the job's commit transaction.
        vector_store: External vector index for resolution candidates, or None.
        vector_sync: Mirrors graph-owned vectors to an external store when set.
        reuse_chunks: Whether the chunks already exist in the graph and keep
            their current nodes. The chunk and structure nodes are not written
            and the chunks are not embedded.
        previous_chunk: The chunk before ``chunks`` in reading order, committed
            by an earlier job. It gets a NEXT_CHUNK edge to the first chunk.
        next_chunk: The chunk after ``chunks`` in reading order, committed by an
            earlier job. The last chunk gets a NEXT_CHUNK edge to it.

    Returns:
        The stats of every stage, the chunks when ``return_chunks`` is set, the
        structure node ids the batch wrote, and the entity ids it created.

    Raises:
        ValueError: ``job_id`` is set and ``deferred`` is None.
        Exception: The first failure of any stage when ``error_policy`` is
            ``RAISE``.
    """
    if job_id is not None and deferred is None:
        raise ValueError("deferred is required when job_id is set")
    job_uuid = UUID(str(job_id)) if job_id is not None else None
    stage_context = StageContext(
        graph_store=graph_store,
        embedder=embedder,
        error_policy=error_policy,
        tracer=get_tracer(tracer),
        job_id=job_uuid,
        deferred=deferred,
        vector_store=vector_store,
        vector_sync=vector_sync,
    )
    with stage_context.tracer.start_as_current_span("agrag.ingestion.ingest_chunks"):
        resolution_stats, merge = await _resolve_and_merge(
            entities,
            relations,
            chunks,
            stage_context,
            graph_schema=graph_schema,
            rebuilt_components=rebuilt_components,
        )
        nodes = await write_nodes_stage(
            chunks,
            documents,
            placements,
            stage_context,
            document_only=reuse_chunks,
            previous_chunk=previous_chunk,
            next_chunk=next_chunk,
        )
        if reuse_chunks:
            chunk_embeds = EmbedStageResult(failures=[])
        else:
            chunk_embeds = await embed_chunks_stage(
                chunks,
                nodes.chunk_ids,
                nodes.chunk_writes,
                stage_context,
                embed_heading_path=embed_heading_path,
            )
        relation_writes = await write_relations_stage(
            [*merge.relation_records, *nodes.structure_relation_records],
            merge.mentioned_in_records,
            stage_context,
        )
        claim_lookup_failures: list[StageFailure] = []
        if reuse_chunks:
            written_chunk_ids = {chunk.id for chunk in chunks}
        elif nodes.chunk_writes.wrote_any:
            written_chunk_ids = nodes.chunk_ids - nodes.chunk_writes.failed_ids
        else:
            written_chunk_ids, claim_lookup_failures = await _persisted_chunk_ids(
                stage_context, nodes.chunk_ids
            )
        claim_list, claim_dropped = _claims_to_store(
            claims,
            chunks=chunks,
            written_chunk_ids=written_chunk_ids,
            mention_to_entity=merge.mention_to_entity,
        )
        claim_writes = await write_claims_stage(claim_list, stage_context)
        claim_embeds = await _embed_and_upsert_claims(
            [
                claim
                for claim in claim_list
                if claim.id not in claim_writes.nodes.failed_ids
            ],
            embedder=embedder,
            graph_store=graph_store,
            error_policy=error_policy,
            pending_job_id=job_uuid,
            deferred=deferred,
            vector_sync=vector_sync,
        )
        survivor_embeds = await embed_survivors_stage(
            merge.survivors,
            stage_context,
        )
        storage_capped = cap_failures(
            [
                *nodes.record_failures,
                *merge.resolved_vector_failures,
                *nodes.node_failures,
                *chunk_embeds.failures,
                *relation_writes.failures,
                *claim_lookup_failures,
                *claim_writes.nodes.failures,
                *claim_writes.relations.failures,
                *claim_embeds,
                *survivor_embeds.failures,
            ]
        )
        storage = StorageStats(
            nodes_written=(
                nodes.nodes_written + len(merge.survivors) + claim_writes.nodes.written
            ),
            relationships_written=(
                relation_writes.written + claim_writes.relations.written
            ),
            claims_written=claim_writes.nodes.written,
            failures=storage_capped.items,
            failures_total=storage_capped.total,
            failures_truncated=storage_capped.truncated,
        )

    extraction_failures_capped = cap_failures(list(extraction_failures))
    extraction = ExtractionStats(
        chunks_processed=len(chunks),
        entities_extracted=len(entities),
        relations_extracted=len(relations),
        claims_extracted=len(claims),
        dropped=sum_dropped([dropped, claim_dropped]),
        failures=extraction_failures_capped.items,
        failures_total=extraction_failures_capped.total,
        failures_truncated=extraction_failures_capped.truncated,
    )
    add_result = AddResult(
        ingestion=ingestion,
        extraction=extraction,
        resolution=resolution_stats,
        merge=merge.stats,
        storage=storage,
        chunks=list(chunks) if return_chunks else [],
        refused_matches=merge.refused_matches,
    )
    return BatchResult(
        add_result=add_result,
        structure_node_ids=nodes.structure_node_ids,
        created_entity_ids=merge.created_entity_ids,
    )


async def _persisted_chunk_ids(
    stage_context: StageContext, chunk_ids: set[UUID]
) -> tuple[set[UUID], list[StageFailure]]:
    """Return the subset of chunk_ids that exist as Chunk nodes.

    ``upsert_nodes`` writes its batches in sequence, so a failure partway
    through leaves the earlier batches committed. Embedding only the ids the
    graph really holds keeps those chunks searchable and keeps a chunk that
    never landed out of the vector index.

    Args:
        stage_context: Where the chunk nodes are read. The job id counts
            chunks this same job just wrote, which still carry its pending
            tag. With no job, only committed chunks are read.
        chunk_ids: The ids this call tried to write.

    Returns:
        The ids found, and one failure when the read fails under a policy
        other than RAISE. The found ids are empty after such a failure, so the
        caller skips the embedding stage.

    Raises:
        Exception: The read failed and the error policy is ``RAISE``.
    """
    if not chunk_ids:
        return set(), []
    try:
        rows = await stage_context.graph_store.execute_read(
            load_chunks_by_id_query(),
            {
                "ids": [str(cid) for cid in chunk_ids],
                "job_id": str(stage_context.job_id)
                if stage_context.job_id is not None
                else None,
            },
        )
    except Exception as exc:
        if stage_context.error_policy is ErrorPolicy.RAISE:
            raise
        trace_id, span_id = record_stage_failure(exc)
        return set(), [
            StageFailure(
                item_id="chunk_lookup",
                error_type=type(exc).__name__,
                error_message=str(exc),
                trace_id=trace_id,
                span_id=span_id,
            )
        ]
    found: set[UUID] = set()
    for row in rows:
        node_id = node_properties(row_node(row)).get("id")
        if node_id is not None:
            with contextlib.suppress(ValueError):
                found.add(UUID(str(node_id)))
    return found, []


def _embedding_guard_fields(entity: Entity) -> dict[str, str]:
    """Return the id/name/description fields the embedding writes guard on.

    set_embedding_query and clear_property_query only apply a record when a
    node's current name/description still match these values, so a slower
    call cannot overwrite or clear a newer call's vector for different text.
    Mirrors ``coalesce(n.description, '')`` on the Cypher side.
    """
    description = entity.properties.get("description")
    return {
        "id": str(entity.id),
        "expected_name": entity.name,
        "expected_description": str(description) if description else "",
    }


async def _embed_and_upsert_chunks(
    chunks: list[Chunk],
    *,
    embedder: Embedder,
    graph_store: GraphStore,
    error_policy: ErrorPolicy,
    pending_job_id: UUID | str | None = None,
    deferred: DeferredWrites | None = None,
    vector_sync: VectorSync | None = None,
    embed_heading_path: bool = False,
) -> list[StageFailure]:
    """Embed every chunk's text and write the vectors back onto their nodes.

    With ``embed_heading_path``, the embedder gets each chunk's heading path above
    its text. The stored text and the ``expected_text`` guard stay the raw chunk
    text.

    On failure, clears any embedding already written to the chunk nodes
    rather than leaving one computed for stale text in place: vector
    search must not keep ranking a chunk by outdated content just because
    this re-embed failed. The clear is guarded by ``expected_text`` the
    same way the write is, so a concurrent update that changed a chunk's
    text between this call's embed and its clear does not accidentally
    wipe a newer vector.

    Args:
        chunks: The chunks this call wrote to graph_store already.
        embedder: Produces one vector per chunk text.
        graph_store: Where the embedding, and on failure the cleared
            embedding property, are written.
        error_policy: RAISE propagates the failure after clearing; any
            other policy returns it instead. A fence error always propagates.
        pending_job_id: The in-flight job's id, written onto each chunk's
            embedding until that job commits. None writes untagged
            embeddings, for callers outside a job.
        deferred: Receives the vector writes over committed chunks. None
            outside a job.
        vector_sync: Mirrors the guarded chunk vectors to an external store.
        embed_heading_path: Whether the embedder gets each chunk's heading path
            above its text.

    Returns:
        One StageFailure per chunk whose embed or write step raised.

    Raises:
        Exception: Whatever embed() or the write raised, when
            error_policy is RAISE.
        GraphStoreFenceError: The job no longer holds a live lease. Raised under
            every error policy.
    """
    job_id_text = str(pending_job_id) if pending_job_id is not None else None
    try:
        texts = [
            chunk.contextual_text if embed_heading_path else chunk.text
            for chunk in chunks
        ]
        if vector_sync is not None:
            await vector_sync.upsert_owned(
                VectorKind.CHUNK,
                [
                    (
                        chunk.id,
                        ["Chunk"],
                        text,
                        {"expected_text": chunk.text},
                    )
                    for chunk, text in zip(chunks, texts, strict=True)
                    if chunk.id is not None
                ],
                job_id=pending_job_id,
                deferred=deferred,
            )
            return []
        vectors = await embedder.embed(texts)
        records = []
        for chunk, vector in zip(chunks, vectors, strict=True):
            chunk.embedding = vector
            records.append(
                {
                    "id": str(chunk.id),
                    "pending_job_id": job_id_text,
                    "vector": vector,
                    "expected_text": chunk.text,
                }
            )
        await write_or_defer(
            graph_store,
            set_chunk_embedding_query(
                "embedding", vector_value=graph_store.vector_value("record.vector")
            ),
            records,
            deferred=deferred,
            pending_job_id=job_id_text,
        )
    except Exception as exc:  # noqa: BLE001
        with contextlib.suppress(Exception):
            await graph_store.execute_write(
                clear_chunk_embedding_query("embedding"),
                {
                    "records": [
                        {
                            "id": str(chunk.id),
                            "pending_job_id": job_id_text,
                            "expected_text": chunk.text,
                        }
                        for chunk in chunks
                    ],
                    "pending_job_id": job_id_text,
                },
            )
        if error_policy is ErrorPolicy.RAISE or isinstance(exc, _JOB_LEVEL_ERRORS):
            raise
        trace_id, span_id = record_stage_failure(exc)
        return [
            StageFailure(
                item_id="chunk_embeddings",
                error_type=type(exc).__name__,
                error_message=str(exc),
                trace_id=trace_id,
                span_id=span_id,
            )
        ]
    return []


def _claims_to_store(
    claims: Sequence[ExtractedClaim],
    *,
    chunks: Sequence[Chunk],
    written_chunk_ids: set[UUID],
    mention_to_entity: Mapping[int, UUID],
) -> tuple[list[Claim], list[DroppedCount]]:
    """Return the stored claims of a batch and the count of those left out.

    A claim is kept when its chunk is in ``written_chunk_ids`` and every mention
    it names resolved to an entity. Claims that share an id are stored once.

    Args:
        claims: The extracted claims of the batch.
        chunks: The chunks of the batch, which give each claim's document.
        written_chunk_ids: The chunks whose claims may be stored.
        mention_to_entity: The entity id of each mention index.

    Returns:
        The distinct claims to store, and one ``dropped_entity`` count for the
        claims whose mentions did not resolve, when there are any.
    """
    document_ids = {
        chunk.id: chunk.document_node_id
        for chunk in chunks
        if chunk.id in written_chunk_ids
    }
    stored: dict[UUID, Claim] = {}
    unresolved = 0
    for extracted in claims:
        document_node_id = document_ids.get(extracted.chunk_id)
        if document_node_id is None:
            continue
        claim = Claim.from_extracted(
            extracted,
            document_node_id=document_node_id,
            entity_ids=mention_to_entity,
        )
        if claim is None:
            unresolved += 1
        else:
            stored.setdefault(claim.id, claim)
    dropped = (
        [
            DroppedCount(
                kind="claim", label="claim", reason="dropped_entity", count=unresolved
            )
        ]
        if unresolved
        else []
    )
    return list(stored.values()), dropped


async def _embed_and_upsert_claims(
    claims: list[Claim],
    *,
    embedder: Embedder,
    graph_store: GraphStore,
    error_policy: ErrorPolicy,
    pending_job_id: UUID | str | None = None,
    deferred: DeferredWrites | None = None,
    vector_sync: VectorSync | None = None,
) -> list[StageFailure]:
    """Embed each claim's text and write the vectors back onto the Claim nodes.

    On failure, clears any embedding already written to the claim nodes, guarded
    by ``expected_text`` the same way ``_embed_and_upsert_chunks`` does. The
    error policy and job-level error handling match the chunk path.

    Args:
        claims: The claims whose nodes this call wrote already.
        embedder: Produces one vector per claim text.
        graph_store: Where the embedding, and on failure the cleared
            embedding property, are written.
        error_policy: RAISE propagates the failure after clearing; any
            other policy returns it instead. A fence error always propagates.
        pending_job_id: The in-flight job's id, written onto each claim's
            embedding until that job commits. None writes untagged embeddings.
        deferred: Receives the vector writes over committed claims. None
            outside a job.
        vector_sync: Mirrors the guarded claim vectors to an external store.

    Returns:
        One StageFailure when the embed or write step raised, else an empty list.

    Raises:
        Exception: Whatever embed() or the write raised, when
            error_policy is RAISE.
        GraphStoreFenceError: The job no longer holds a live lease. Raised under
            every error policy.
    """
    if not claims:
        return []
    job_id_text = str(pending_job_id) if pending_job_id is not None else None
    try:
        if vector_sync is not None:
            await vector_sync.upsert_owned(
                VectorKind.CLAIM,
                [
                    (claim.id, [CLAIM_LABEL], claim.text, {"expected_text": claim.text})
                    for claim in claims
                ],
                job_id=pending_job_id,
                deferred=deferred,
            )
            return []
        vectors = await embedder.embed([claim.text for claim in claims])
        records = [
            {
                "id": str(claim.id),
                "pending_job_id": job_id_text,
                "vector": vector,
                "expected_text": claim.text,
            }
            for claim, vector in zip(claims, vectors, strict=True)
        ]
        await write_or_defer(
            graph_store,
            set_chunk_embedding_query(
                "embedding", vector_value=graph_store.vector_value("record.vector")
            ),
            records,
            deferred=deferred,
            pending_job_id=job_id_text,
        )
    except Exception as exc:  # noqa: BLE001
        with contextlib.suppress(Exception):
            await graph_store.execute_write(
                clear_chunk_embedding_query("embedding"),
                {
                    "records": [
                        {
                            "id": str(claim.id),
                            "pending_job_id": job_id_text,
                            "expected_text": claim.text,
                        }
                        for claim in claims
                    ],
                    "pending_job_id": job_id_text,
                },
            )
        if error_policy is ErrorPolicy.RAISE or isinstance(exc, _JOB_LEVEL_ERRORS):
            raise
        trace_id, span_id = record_stage_failure(exc)
        return [
            StageFailure(
                item_id="claim_embeddings",
                error_type=type(exc).__name__,
                error_message=str(exc),
                trace_id=trace_id,
                span_id=span_id,
            )
        ]
    return []


async def _embed_and_upsert_survivors(
    survivors: dict[UUID, Entity],
    *,
    embedder: Embedder,
    graph_store: GraphStore,
    error_policy: ErrorPolicy,
    pending_job_id: UUID | str | None = None,
    deferred: DeferredWrites | None = None,
    vector_sync: VectorSync | None = None,
) -> list[StageFailure]:
    """Embed every survivor's current text and write only the vector.

    Shared by add() and consolidate(apply=True): both write a survivor's
    node before this call, so its embedding must be refreshed for whatever
    text that write left it with. Writing only the embedding property
    (set_embedding_query), rather than a full node upsert from the in-memory
    Entity, matters here specifically: a concurrent writer could update this
    same entity's provenance or properties while this call's embed() is in
    flight, and a full overwrite from a snapshot taken before that update
    would discard it, not just deliver the new vector.

    Both the write and the failure-path clear below are guarded by
    _embedding_guard_fields: a record only applies when the node's current
    name/description still match what this call started with. Concurrent
    add() calls can interleave against the same entity, so without this
    guard an older, slower call's write or clear can land after a newer
    call's and leave a vector computed for stale text, or wipe a vector
    the newer call just wrote.

    On failure, clears any embedding already on the survivor nodes rather
    than leaving one computed for their prior text in place: vector search
    must not keep ranking an entity by outdated content just because this
    re-embed failed. ``zip(..., strict=True)`` turns an embedder returning
    too few vectors into the same failure path, rather than silently
    leaving the trailing entities' embeddings stale.

    Args:
        survivors: The entities to embed, keyed by id.
        embedder: Computes one vector per entity's embedding_text.
        graph_store: Where the embedding, and on failure the cleared
            embedding property, are written.
        error_policy: RAISE propagates the failure after clearing; any
            other policy returns it instead. A fence error always propagates.
        pending_job_id: The in-flight job's id, written onto each entity's
            embedding until that job commits. None writes untagged
            embeddings, for callers outside a job.
        deferred: Receives the vector writes over committed entities. None
            outside a job.
        vector_sync: Mirrors the guarded entity vectors to an external store.

    Returns:
        A single-item list with the failure, or empty on success.

    Raises:
        Exception: Whatever embed() or the write raised, when error_policy
            is RAISE.
        GraphStoreFenceError: The job no longer holds a live lease. Raised under
            every error policy.
    """
    job_id_text = str(pending_job_id) if pending_job_id is not None else None
    try:
        texts = [entity.embedding_text for entity in survivors.values()]
        if vector_sync is not None:
            await vector_sync.upsert_owned(
                VectorKind.ENTITY,
                [
                    (
                        entity.id,
                        [entity.label],
                        entity.embedding_text,
                        _embedding_guard_fields(entity),
                    )
                    for entity in survivors.values()
                ],
                job_id=pending_job_id,
                deferred=deferred,
            )
            return []
        vectors = await embedder.embed(texts)
        records = []
        for entity, vector in zip(survivors.values(), vectors, strict=True):
            entity.embedding = vector
            records.append(
                {
                    **_embedding_guard_fields(entity),
                    "pending_job_id": job_id_text,
                    "vector": vector,
                }
            )
        await write_or_defer(
            graph_store,
            set_embedding_query(
                "embedding", vector_value=graph_store.vector_value("record.vector")
            ),
            records,
            deferred=deferred,
            pending_job_id=job_id_text,
        )
    except Exception as exc:  # noqa: BLE001
        # Best-effort: a failure here must not mask error_policy.
        with contextlib.suppress(Exception):
            await graph_store.execute_write(
                clear_property_query("embedding"),
                {
                    "records": [
                        {
                            **_embedding_guard_fields(entity),
                            "pending_job_id": job_id_text,
                        }
                        for entity in survivors.values()
                    ],
                    "pending_job_id": job_id_text,
                },
            )
        if error_policy is ErrorPolicy.RAISE or isinstance(exc, _JOB_LEVEL_ERRORS):
            raise
        trace_id, span_id = record_stage_failure(exc)
        return [
            StageFailure(
                item_id="embeddings",
                error_type=type(exc).__name__,
                error_message=str(exc),
                trace_id=trace_id,
                span_id=span_id,
            )
        ]
    return []
