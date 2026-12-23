"""The bodies of the ``Graph`` document operations.

Each call runs one Cutover Job per document. The job's post-commit work
arrives as ``cleanup``, so the live calls and crash recovery run the same
definition.
"""

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from typing import TypeVar
from uuid import UUID

from opentelemetry.trace import Tracer

from agrag.chunking import Chunker
from agrag.chunking.chunker import ChunkedDocument, ChunkPlacement
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import ChunkLlmWork
from agrag.common.data_models.decision import SourceHeaderChanges
from agrag.common.data_models.document import (
    Document,
    SourceFormat,
)
from agrag.common.data_models.document_run import DocumentRunState
from agrag.common.data_models.dropped import DroppedCount
from agrag.common.data_models.extraction import (
    ExtractedClaim,
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_record import DeferredWrites
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.stage_failure import StageFailure, cap_failures
from agrag.common.data_models.structure import version_id
from agrag.common.data_models.update_decision import UpdateDecision
from agrag.common.data_models.vector_record import VectorWork
from agrag.common.schema_fingerprint import RunRecord
from agrag.cypher.client_work import chunk_client_results_query
from agrag.cypher.cutover_job_write import job_owner_live_query
from agrag.cypher.documents import (
    document_cited_relation_endpoints_query,
    document_cited_relation_ids_query,
    document_content_ids_query,
    document_mentioned_entities_query,
    flag_decisions_for_header_change_query,
    update_document_metadata_query,
)
from agrag.cypher.relations import entities_in_documents_query
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.errors import GraphStoreAliasConflictError
from agrag.ingestion._cutover import (
    CutoverJobLeaseError,
    InPlaceRefresh,
    run_cutover_job,
)
from agrag.ingestion._derived_facts import validate_derived_facts_settings
from agrag.ingestion._document_lifecycle import (
    DocumentChange,
    find_document,
)
from agrag.ingestion._document_runs import (
    RunKind,
    RunUnitState,
    StoredRun,
    committed_chunk_exists,
    committed_chunk_ids,
    create_run,
    delete_run,
    read_run,
    record_run_failure,
    refuse_unfinished_run,
    set_run_state,
    write_unit,
)
from agrag.ingestion._ingest_pipeline import (
    ExtractionBatch,
    extract_chunks,
    ingest_chunks,
)
from agrag.ingestion._mentions import source_name as build_source_name
from agrag.ingestion._structure import placement_map
from agrag.ingestion._walk import SourcesType, chunk_documents, iter_document_batches
from agrag.ingestion.client_work.extraction import (
    attach_llm_work,
    unknown_type_errors,
    validate_extraction_reply,
)
from agrag.ingestion.extract import Extractor, LLMExtractor, convert_reply
from agrag.ingestion.reports import AddResult, EscalationReport, UpdateResult
from agrag.ingestion.resolved_entities import MatchComponent
from agrag.ingestion.settings import CutoverJobSettings, ExtractionSettings
from agrag.ingestion.stats import (
    ChunkingStats,
    ExtractionStats,
    IngestStats,
    MergeStats,
    ResolutionStats,
    StorageStats,
)
from agrag.ingestion.stats.dropped import sum_dropped
from agrag.ingestion.vector_sync import VectorSync
from agrag.loaders.base import Loader
from agrag.loaders.common import build_prose_document, text_sections
from agrag.loaders.loader_registry import LoaderRegistry
from agrag.loaders.types import ErrorPolicy, LoadStats, ReadOptions, SourceRef
from agrag.loaders.walk import normalize_inline_text
from agrag.observability import record_stage_failure
from agrag.schema.stored import stored_schema_fingerprint
from agrag.vectordb.base import VectorStore


logger = logging.getLogger(__name__)
_PURGE_RECORD_LIMIT = 10_000
_ALIAS_RETRY_WINDOW_SECONDS = 300
_ALIAS_RETRY_POLL_SECONDS = 1.0
_T = TypeVar("_T")

CleanupStep = Callable[
    [list[UUID], list[UUID], list[UUID], VectorWork], Awaitable[list[StageFailure]]
]


def _placements_of(
    chunked_documents: Iterable[ChunkedDocument],
) -> dict[UUID, ChunkPlacement]:
    """Return the placement of every chunk across the chunked documents."""
    return {
        chunk_id: placement
        for chunked in chunked_documents
        for chunk_id, placement in placement_map(chunked).items()
    }


async def _any_job_pending(graph_store: GraphStore, job_ids: Iterable[UUID]) -> bool:
    """Return whether any of the jobs may still commit or roll back its rows.

    A job id with no job node counts as finished: a later job for the same
    document takes over the node under a new id. A job whose lease has expired
    also counts as finished, because it can no longer commit or roll back. Its
    rows stay until ``Graph.open`` recovers the job.
    """
    for job_id in job_ids:
        rows = await graph_store.execute_read(
            job_owner_live_query(), {"job_id": str(job_id)}
        )
        if rows and rows[0].get("live") is True:
            return True
    return False


async def _retry_on_alias_conflict(
    graph_store: GraphStore,
    attempt: Callable[[], Awaitable[_T]],
    *,
    document_key: str,
    expected_content_hash: str | None,
) -> _T:
    """Run one document's Cutover Job, again while another job holds a name it needs.

    Each call of ``attempt`` must build its job state from scratch, because a
    failed attempt has rolled its job back. The retry window starts at the first
    conflict. A retry does not run when the document's content hash changed
    while the call waited, because the state the attempt was built from is then
    stale.

    Args:
        graph_store: The store the job writes to.
        attempt: Runs the job once.
        document_key: The document the job writes.
        expected_content_hash: The content hash the document had when the
            attempt's state was read, or ``None`` for a new document.

    Raises:
        GraphStoreAliasConflictError: The conflict was still there when the
            retry window ran out, it cannot clear by waiting, or the document
            changed while the call waited.
    """
    deadline: float | None = None
    retried_without_wait = False
    while True:
        try:
            return await attempt()
        except GraphStoreAliasConflictError as conflict:
            # Another document's job claimed one of this document's names. Once
            # that job leaves pending, a new attempt resolves onto its entity.
            # A conflict with no pending owner gets one immediate retry, for an
            # owner that committed after this attempt looked the name up. A
            # second one cannot clear by waiting, so it is raised.
            if deadline is None:
                deadline = time.monotonic() + _ALIAS_RETRY_WINDOW_SECONDS
            waited = False
            while await _any_job_pending(graph_store, conflict.owner_job_ids):
                if time.monotonic() >= deadline:
                    raise
                waited = True
                await asyncio.sleep(_ALIAS_RETRY_POLL_SECONDS)
            if time.monotonic() >= deadline or (retried_without_wait and not waited):
                raise
            current = await find_document(graph_store, document_key=document_key)
            current_hash = current.current_content_hash if current else None
            if current_hash != expected_content_hash:
                raise
            retried_without_wait = not waited


def _alias_conflict_failure(
    item_id: str, exc: GraphStoreAliasConflictError
) -> StageFailure:
    """Return the failure that reports a document left unwritten on a name clash.

    Call from inside the ``except`` block that caught ``exc``.
    """
    trace_id, span_id = record_stage_failure(exc)
    return StageFailure(
        item_id=item_id,
        error_type=type(exc).__name__,
        error_message=str(exc),
        trace_id=trace_id,
        span_id=span_id,
    )


async def _no_pending_write(job_id: UUID) -> None:
    """Pending-write step for delete_document, which writes nothing new."""


def _with_cleanup_failures(
    add_result: AddResult, failures: list[StageFailure]
) -> AddResult:
    """Record post-commit rebuild failures in the storage stats.

    Args:
        add_result: The pending-write result of one document job.
        failures: Failures the cleanup phase recorded under a non-RAISE policy.

    Returns:
        The result with ``failures`` appended under the per-stage cap, or the
        same result when there are none.
    """
    if not failures:
        return add_result
    capped = cap_failures([*add_result.storage.failures, *failures])
    storage = add_result.storage.model_copy(
        update={
            "failures": capped.items,
            "failures_total": add_result.storage.failures_total + len(failures),
            "failures_truncated": add_result.storage.failures_truncated
            or capped.truncated,
        }
    )
    return add_result.model_copy(update={"storage": storage})


def _without_extraction_stamps(
    chunks: list[Chunk], documents: list[Document]
) -> tuple[list[Chunk], list[Document]]:
    """Copy chunks and documents with the extraction stamp cleared.

    A version with a failed extraction must not read as current. Without the
    stamp, the next update sees a missing fingerprint and extracts the document
    again.

    Args:
        chunks: The chunks of the version whose extraction failed.
        documents: The documents of the same version.

    Returns:
        Copies of the chunks and the documents with no extraction fingerprint.
    """
    return (
        [chunk.model_copy(update={"extraction_fingerprint": None}) for chunk in chunks],
        [
            document.model_copy(update={"extraction_fingerprint": None})
            for document in documents
        ],
    )


def _group_by_document(  # noqa: PLR0912,PLR0917
    chunks: list[Chunk],
    documents: list[Document],
    entities: list[ExtractedEntity],
    relations: list[ExtractedRelation],
    claims: Sequence[ExtractedClaim],
    extraction_failures: list[StageFailure],
    dropped: Sequence[DroppedCount] = (),
) -> list[
    tuple[
        str,
        list[Chunk],
        list[Document],
        list[ExtractedEntity],
        list[ExtractedRelation],
        list[ExtractedClaim],
        list[StageFailure],
        list[DroppedCount],
    ]
]:
    ordered_keys: list[str] = []
    for document in documents:
        key = document.resolved_document_key
        if key not in ordered_keys:
            ordered_keys.append(key)
    if not ordered_keys and chunks:
        first_document_id = chunks[0].document_node_id
        ordered_keys = [str(first_document_id)]
    key_by_node_id = {
        Document.node_id_for(document_key=key): key for key in ordered_keys
    }

    def _key_or_first_slice(found: str | None, *, kind: str) -> str:
        if found is None:
            logger.warning(
                "%s maps to no listed document; joining the first slice.", kind
            )
            return ordered_keys[0]
        return found

    chunks_by_key: dict[str, list[Chunk]] = {key: [] for key in ordered_keys}
    for chunk in chunks:
        chunks_by_key.setdefault(
            _key_or_first_slice(
                key_by_node_id.get(chunk.document_node_id), kind=f"Chunk {chunk.id}"
            ),
            [],
        ).append(chunk)
    chunk_ids_by_key = {
        key: {chunk.id for chunk in group if chunk.id is not None}
        for key, group in chunks_by_key.items()
    }
    key_by_chunk_id: dict[UUID, str] = {}
    for key, chunk_ids in chunk_ids_by_key.items():
        for chunk_id in chunk_ids:
            key_by_chunk_id[chunk_id] = key
    entities_by_key: dict[str, list[ExtractedEntity]] = {
        key: [] for key in ordered_keys
    }
    slice_position: list[tuple[str, int]] = []
    for entity in entities:
        entity_key = _key_or_first_slice(
            key_by_chunk_id.get(entity.chunk_id),
            kind=f"Mention of chunk {entity.chunk_id}",
        )
        group = entities_by_key.setdefault(entity_key, [])
        slice_position.append((entity_key, len(group)))
        group.append(entity)
    relations_by_key: dict[str, list[ExtractedRelation]] = {
        key: [] for key in ordered_keys
    }
    for relation in relations:
        source_key, source_index = slice_position[relation.source_index]
        target_key, target_index = slice_position[relation.target_index]
        if source_key != target_key:
            logger.warning(
                "Dropping relation %r across slices %r and %r.",
                relation.label,
                source_key,
                target_key,
            )
            continue
        relations_by_key[source_key].append(
            relation.model_copy(
                update={"source_index": source_index, "target_index": target_index}
            )
        )
    claims_by_key: dict[str, list[ExtractedClaim]] = {key: [] for key in ordered_keys}
    for claim in claims:
        owner_key, _ = slice_position[claim.about_indexes[0]]
        holder = claim.holder_index
        indexes = [*claim.about_indexes, *([] if holder is None else [holder])]
        if any(slice_position[index][0] != owner_key for index in indexes):
            logger.warning("Dropping claim across slices %r.", owner_key)
            continue
        claims_by_key[owner_key].append(
            claim.model_copy(
                update={
                    "about_indexes": sorted(
                        slice_position[index][1] for index in claim.about_indexes
                    ),
                    "holder_index": (
                        None if holder is None else slice_position[holder][1]
                    ),
                }
            )
        )
    failures_by_key: dict[str, list[StageFailure]] = {key: [] for key in ordered_keys}
    for failure in extraction_failures:
        try:
            failure_key = key_by_chunk_id.get(UUID(str(failure.item_id)))
        except ValueError:
            failure_key = None
        failures_by_key.setdefault(
            _key_or_first_slice(failure_key, kind=f"Failure {failure.item_id}"), []
        ).append(failure)
    dropped_by_key: dict[str, list[DroppedCount]] = {key: [] for key in ordered_keys}
    for dropped_count in dropped:
        owner_key = _key_or_first_slice(
            key_by_chunk_id.get(dropped_count.chunk_id)
            if dropped_count.chunk_id is not None
            else None,
            kind=f"Dropped {dropped_count.kind} {dropped_count.label}",
        )
        dropped_by_key.setdefault(owner_key, []).append(dropped_count)
    documents_by_key: dict[str, list[Document]] = {key: [] for key in ordered_keys}
    for document in documents:
        documents_by_key[document.resolved_document_key].append(document)
    return [
        (
            key,
            chunks_by_key[key],
            documents_by_key[key],
            entities_by_key[key],
            relations_by_key[key],
            claims_by_key[key],
            failures_by_key[key],
            dropped_by_key[key],
        )
        for key in ordered_keys
    ]


def _sum_chunking(parts: Sequence[ChunkingStats]) -> ChunkingStats:
    """Add the chunking summaries of several parts of one call."""
    return ChunkingStats(
        chunks=sum(part.chunks for part in parts),
        sections=sum(part.sections for part in parts),
        tables=sum(part.tables for part in parts),
        figures=sum(part.figures for part in parts),
    )


def _merge_add_results(
    results: list[AddResult],
    *,
    ingestion: IngestStats,
    chunking: ChunkingStats,
    escalation: EscalationReport,
) -> AddResult:
    """Combine per-document job results into one call-level summary.

    Each document in an add() call commits as its own Cutover Job. The
    caller still gets a single AddResult shaped exactly like a one-job
    call. Counters sum, failure lists concatenate re-capped against the
    per-stage cap with true totals preserved, and chunks concatenate in
    job order. The call-level ingestion and chunking summaries passed in replace
    the per-slice placeholders.

    Args:
        results: One AddResult per document job, in job order.
        ingestion: The call-level ingestion summary from the walk.
        chunking: The call-level chunking summary.
        escalation: The call-level escalation report, merged across the
            extraction batches. Escalation runs before the per-document jobs,
            so the per-job results carry none.

    Returns:
        The merged summary, or a zero-stage summary when no job ran.
    """

    def _combine(
        item_lists: list[list[StageFailure]],
        totals: list[int],
        truncated_flags: list[bool],
    ) -> tuple[list[StageFailure], int, bool]:
        combined = [failure for items in item_lists for failure in items]
        capped = cap_failures(combined)
        return capped.items, sum(totals), any(truncated_flags) or capped.truncated

    if not results:
        return AddResult(
            ingestion=ingestion,
            chunking=chunking,
            extraction=ExtractionStats(),
            resolution=ResolutionStats(),
            merge=MergeStats(),
            storage=StorageStats(),
            chunks=[],
            escalation=escalation,
        )
    if len(results) == 1:
        return results[0].model_copy(
            update={
                "ingestion": ingestion,
                "chunking": chunking,
                "escalation": escalation,
            }
        )
    extraction_items, extraction_total, extraction_truncated = _combine(
        [result.extraction.failures for result in results],
        [result.extraction.failures_total for result in results],
        [result.extraction.failures_truncated for result in results],
    )
    merge_items, merge_total, merge_truncated = _combine(
        [result.merge.failures for result in results],
        [result.merge.failures_total for result in results],
        [result.merge.failures_truncated for result in results],
    )
    storage_items, storage_total, storage_truncated = _combine(
        [result.storage.failures for result in results],
        [result.storage.failures_total for result in results],
        [result.storage.failures_truncated for result in results],
    )
    return AddResult(
        ingestion=ingestion,
        chunking=chunking,
        extraction=ExtractionStats(
            chunks_processed=sum(
                result.extraction.chunks_processed for result in results
            ),
            entities_extracted=sum(
                result.extraction.entities_extracted for result in results
            ),
            relations_extracted=sum(
                result.extraction.relations_extracted for result in results
            ),
            claims_extracted=sum(
                result.extraction.claims_extracted for result in results
            ),
            dropped=sum_dropped(result.extraction.dropped for result in results),
            failures=extraction_items,
            failures_total=extraction_total,
            failures_truncated=extraction_truncated,
        ),
        resolution=ResolutionStats(
            exact_match_hits=sum(
                result.resolution.exact_match_hits for result in results
            ),
            in_batch_groups=sum(
                result.resolution.in_batch_groups for result in results
            ),
        ),
        merge=MergeStats(
            nodes_created=sum(result.merge.nodes_created for result in results),
            nodes_updated=sum(result.merge.nodes_updated for result in results),
            conflicts_resolved=sum(
                result.merge.conflicts_resolved for result in results
            ),
            dropped=sum_dropped(result.merge.dropped for result in results),
            failures=merge_items,
            failures_total=merge_total,
            failures_truncated=merge_truncated,
        ),
        storage=StorageStats(
            nodes_written=sum(result.storage.nodes_written for result in results),
            relationships_written=sum(
                result.storage.relationships_written for result in results
            ),
            failures=storage_items,
            failures_total=storage_total,
            failures_truncated=storage_truncated,
        ),
        chunks=[chunk for result in results for chunk in result.chunks],
        escalation=escalation,
    )


async def document_entity_candidates(
    graph_store: GraphStore, document_node_id: UUID
) -> list[UUID]:
    """Return live entity ids mentioned by a document's open chunks.

    Args:
        graph_store: The store to read from.
        document_node_id: The persisted Document node's id.

    Returns:
        The mentioned entity ids in first-seen order.
    """
    rows = await graph_store.execute_read(
        entities_in_documents_query(),
        {
            "document_ids": [str(document_node_id)],
            "job_id": None,
        },
    )
    candidates: list[UUID] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            candidate = UUID(str(row["id"]))
        except (KeyError, TypeError, ValueError):
            continue
        if candidate not in candidates:
            candidates.append(candidate)
    return candidates


async def _commit_batch(  # noqa: PLR0913
    batch_chunks: list[Chunk],
    batch_documents: list[Document],
    extracted: ExtractionBatch,
    *,
    graph_store: GraphStore,
    embedder: Embedder,
    schema: GraphSchema,
    cutover_settings: CutoverJobSettings,
    error_policy: ErrorPolicy,
    return_chunks: bool,
    placements_by_id: dict[UUID, ChunkPlacement],
    tracer: Tracer,
    embed_heading_path: bool,
    cleanup: CleanupStep,
    previous_hashes: Mapping[str, str | None],
    first_unit: bool,
    vector_store: VectorStore | None = None,
    vector_sync: VectorSync | None = None,
    previous_chunk: Chunk | None = None,
    next_chunk: Chunk | None = None,
) -> list[AddResult]:
    """Write one extracted walk batch as one Cutover Job per document.

    Args:
        batch_chunks: The chunks of the walk batch.
        batch_documents: The stamped documents of the walk batch.
        extracted: The extraction output for ``batch_chunks``. Its relation
            indices are positions within its own entity list.
        graph_store: The store that receives the graph writes.
        embedder: The embedder for chunk and entity vectors.
        schema: The graph schema the entities are written against.
        cutover_settings: The settings for each Cutover Job.
        error_policy: How a failed write or embedding is treated.
        return_chunks: Whether each result carries its chunks.
        placements_by_id: The chunk placements, keyed by chunk id.
        tracer: The tracer for the write spans.
        embed_heading_path: Whether chunk vectors include the heading path.
        cleanup: The post-commit cleanup step of each Cutover Job.
        previous_hashes: The content hash each key held before this call, for
            keys that have a stored Document node. Keys missing from the
            mapping are first adds.
        first_unit: Whether this job starts the document's version. Only the
            first job writes the version activation. Later jobs add chunks to
            the same version.
        vector_store: External vector index for resolution candidates, or None.
        vector_sync: Synchronizes external vectors through cutover and cleanup.
        previous_chunk: The chunk before ``flat_batch`` in reading order, when
            an earlier job committed it.
        next_chunk: The chunk after ``flat_batch`` in reading order, when an
            earlier job committed it.

    Returns:
        One AddResult per document, in document order.
    """

    async def _add_one(
        document_key: str,
        added: Document,
        document_slice: tuple[
            list[Chunk],
            list[Document],
            list[ExtractedEntity],
            list[ExtractedRelation],
            list[ExtractedClaim],
            list[StageFailure],
            list[DroppedCount],
        ],
    ) -> tuple[AddResult, list[StageFailure], int]:
        (
            slice_chunks,
            slice_documents,
            slice_entities,
            slice_relations,
            slice_claims,
            slice_failures,
            slice_dropped,
        ) = document_slice
        components: list[MatchComponent] = []
        deferred = DeferredWrites()
        created_entity_ids: list[UUID] = []

        async def _pending_write(job_id: UUID) -> AddResult:
            ingested = await ingest_chunks(
                slice_chunks,
                slice_documents,
                slice_entities,
                slice_relations,
                slice_failures,
                graph_store=graph_store,
                embedder=embedder,
                graph_schema=schema,
                error_policy=error_policy,
                ingestion=IngestStats(documents=1),
                return_chunks=return_chunks,
                job_id=job_id,
                rebuilt_components=components,
                placements=placements_by_id,
                tracer=tracer,
                embed_heading_path=embed_heading_path,
                dropped=slice_dropped,
                claims=slice_claims,
                deferred=deferred,
                vector_store=vector_store,
                vector_sync=vector_sync,
                previous_chunk=previous_chunk,
                next_chunk=next_chunk,
            )
            created_entity_ids.extend(ingested.created_entity_ids)
            return ingested.add_result

        document_node_id = Document.node_id_for(document_key=document_key)
        return await run_cutover_job(
            verb="add",
            document_key=document_key,
            affected_entity_ids=[],
            graph_store=graph_store,
            settings=cutover_settings,
            pending_write=_pending_write,
            cleanup=cleanup,
            components=components,
            deferred=deferred,
            created_entity_ids=created_entity_ids,
            change=(
                DocumentChange(
                    document_node_id=document_node_id,
                    document_key=document_key,
                    verb="add",
                    content_hash=added.content_hash,
                    previous_content_hash=previous_hashes.get(document_key),
                    version_id=version_id(added),
                )
                if first_unit
                else None
            ),
            tracer=tracer,
            vector_sync=vector_sync,
            expected_schema_fingerprint=stored_schema_fingerprint(schema),
        )

    partials: list[AddResult] = []
    for (
        document_key,
        document_chunks,
        document_documents,
        document_entities,
        document_relations,
        document_claims,
        document_failures,
        document_dropped,
    ) in _group_by_document(
        batch_chunks,
        batch_documents,
        extracted.entities,
        extracted.relations,
        extracted.claims,
        extracted.failures,
        extracted.dropped,
    ):
        written_chunks, written_documents = (
            _without_extraction_stamps(document_chunks, document_documents)
            if document_failures
            else (document_chunks, document_documents)
        )
        try:
            partial_result, cleanup_failures, _ = await _retry_on_alias_conflict(
                graph_store,
                partial(
                    _add_one,
                    document_key,
                    document_documents[0],
                    (
                        written_chunks,
                        written_documents,
                        document_entities,
                        document_relations,
                        document_claims,
                        document_failures,
                        document_dropped,
                    ),
                ),
                document_key=document_key,
                expected_content_hash=previous_hashes.get(document_key),
            )
        except GraphStoreAliasConflictError as conflict:
            if error_policy is ErrorPolicy.RAISE:
                raise
            failure = _alias_conflict_failure(document_key, conflict)
            partials.append(
                AddResult(storage=StorageStats(failures=[failure], failures_total=1))
            )
            continue
        partials.append(_with_cleanup_failures(partial_result, cleanup_failures))
    return partials


@dataclass(frozen=True)
class SaveContext:
    """The dependencies that save a document's chunks one unit at a time.

    Attributes:
        schema: The graph schema the extraction and writes use.
        graph_store: The store that holds the run record and the graph.
        embedder: The embedder for chunk and entity vectors.
        extractor: The local extraction slot.
        llm_extractor: The LLM extraction slot.
        extraction_settings: The extraction settings of the graph.
        cutover_settings: The settings of each Cutover Job.
        error_policy: How a failed extraction or write is reported.
        return_chunks: Whether each unit result carries its chunks.
        embed_heading_path: Whether chunk vectors include the heading path.
        cleanup: The post-commit cleanup step of each Cutover Job.
        tracer: The tracer for the write spans.
        vector_store: External vector index for resolution candidates, or None.
        vector_sync: Synchronizes external vectors through cutover and cleanup.
    """

    schema: GraphSchema
    graph_store: GraphStore
    embedder: Embedder
    extractor: Extractor | LLMExtractor | None
    llm_extractor: LLMExtractor | None
    extraction_settings: ExtractionSettings
    cutover_settings: CutoverJobSettings
    error_policy: ErrorPolicy
    return_chunks: bool
    embed_heading_path: bool
    cleanup: CleanupStep
    tracer: Tracer
    vector_store: VectorStore | None
    vector_sync: VectorSync | None


def _is_unsaved(unit_result: AddResult) -> bool:
    """Return whether a unit's result reports its chunk as left unwritten."""
    return any(
        failure.error_type == GraphStoreAliasConflictError.__name__
        for failure in unit_result.storage.failures
    )


def _committed_chunk_at(
    chunks: Sequence[Chunk], position: int, committed: set[UUID]
) -> Chunk | None:
    """Return the chunk at ``position`` when it is committed, else None.

    A position outside the document, such as before the first chunk, has no
    chunk.
    """
    if not 0 <= position < len(chunks):
        return None
    neighbor = chunks[position]
    return neighbor if neighbor.id in committed else None


def _chunk_slice(
    extracted: ExtractionBatch,
    chunk_id: UUID,
    *,
    batch_chunk_ids: Sequence[UUID],
) -> ExtractionBatch:
    """Return the part of a walk batch's extraction that belongs to one chunk.

    Failures and dropped counts that name no chunk of the batch go to the first
    chunk of the batch, so each is reported once. The escalation report goes to
    that chunk too. Relations are kept only when both mentions belong to the
    chunk, and their indices are renumbered within the slice.

    Args:
        extracted: The extraction of the whole walk batch.
        chunk_id: The chunk whose slice is built.
        batch_chunk_ids: Every chunk of the walk batch, in extraction order.
    """
    carries_unassigned = chunk_id == batch_chunk_ids[0]
    positions: dict[int, int] = {}
    entities: list[ExtractedEntity] = []
    for index, entity in enumerate(extracted.entities):
        if entity.chunk_id == chunk_id:
            positions[index] = len(entities)
            entities.append(entity)
    relations = [
        relation.model_copy(
            update={
                "source_index": positions[relation.source_index],
                "target_index": positions[relation.target_index],
            }
        )
        for relation in extracted.relations
        if relation.source_index in positions and relation.target_index in positions
    ]
    claims = [
        claim.model_copy(
            update={
                "about_indexes": sorted(
                    positions[index] for index in claim.about_indexes
                ),
                "holder_index": (
                    None
                    if claim.holder_index is None
                    else positions[claim.holder_index]
                ),
            }
        )
        for claim in extracted.claims
        if all(index in positions for index in claim.about_indexes)
        and (claim.holder_index is None or claim.holder_index in positions)
    ]
    batch_ids = {str(batch_chunk) for batch_chunk in batch_chunk_ids}
    return ExtractionBatch(
        entities=entities,
        relations=relations,
        claims=claims,
        failures=[
            failure
            for failure in extracted.failures
            if str(failure.item_id) == str(chunk_id)
            or (carries_unassigned and str(failure.item_id) not in batch_ids)
        ],
        report=extracted.report
        if carries_unassigned
        else EscalationReport(mode=extracted.report.mode),
        dropped=[
            dropped_count
            for dropped_count in extracted.dropped
            if dropped_count.chunk_id == chunk_id
            or (carries_unassigned and dropped_count.chunk_id not in batch_chunk_ids)
        ],
        llm_work={
            key: work for key, work in extracted.llm_work.items() if key == chunk_id
        },
    )


async def publish_units(  # noqa: PLR0912
    record: StoredRun,
    *,
    chunked: ChunkedDocument,
    extracted: ExtractionBatch,
    batch_chunk_ids: Sequence[UUID],
    previous_content_hash: str | None,
    context: SaveContext,
) -> list[AddResult]:
    """Publish the pending chunks of an add run, one Cutover Job per chunk.

    A unit whose chunk is already committed is marked done without another
    write, so a unit interrupted after its commit is not published twice. A
    unit's NEXT_CHUNK edges to a neighbor are written by whichever of the two
    commits second. The run stops early when it is no longer running. A unit
    that raises keeps its attempt and error on the run, and the exception
    propagates. When every unit is done, the run becomes complete. Then the
    cleanup runs once more, so the questions that waited for the document
    can be asked. Its failures are added to the last result.

    Args:
        record: The stored add run. Its stamped document is the one chunked.
        chunked: The chunks of the stored document, in reading order.
        extracted: The extraction of the walk batch that holds the chunks. Each
            unit takes its chunk's part of it.
        batch_chunk_ids: Every chunk of that walk batch, in extraction order.
        previous_content_hash: The content hash the key held before the run
            started, or None when the key had no current version.
        context: The dependencies of the publish.

    Returns:
        One AddResult per unit that was attempted.
    """
    key = record.document_key
    document = record.document()
    placements = placement_map(chunked)
    chunks_by_id = {chunk.id: chunk for chunk in chunked.chunks}
    committed = await committed_chunk_ids(context.graph_store, key)
    results: list[AddResult] = []
    if not record.units:
        results.append(
            await _publish_unit(
                document,
                [],
                extracted,
                first_unit=True,
                previous_content_hash=previous_content_hash,
                placements=placements,
                context=context,
            )
        )
    for unit in record.pending_units():
        if unit.chunk_id in committed:
            await write_unit(
                context.graph_store,
                key,
                replace(unit, state=RunUnitState.DONE, error=None),
            )
            continue
        current = await read_run(context.graph_store, key)
        if current is None or current.state is not DocumentRunState.RUNNING:
            break
        attempted = replace(unit, attempts=unit.attempts + 1)
        await write_unit(context.graph_store, key, attempted)
        chunk = chunks_by_id[attempted.chunk_id]
        previous_chunk = _committed_chunk_at(
            chunked.chunks, attempted.position - 1, committed
        )
        next_chunk = _committed_chunk_at(
            chunked.chunks, attempted.position + 1, committed
        )
        try:
            unit_result = await _publish_unit(
                document,
                [chunk],
                _chunk_slice(
                    extracted, attempted.chunk_id, batch_chunk_ids=batch_chunk_ids
                ),
                first_unit=attempted.position == 0,
                previous_content_hash=previous_content_hash,
                placements=placements,
                context=context,
                previous_chunk=previous_chunk,
                next_chunk=next_chunk,
            )
        except CutoverJobLeaseError:
            # A live worker owns the document, so this attempt does not count.
            await write_unit(context.graph_store, key, unit)
            raise
        except Exception as exc:
            await write_unit(
                context.graph_store,
                key,
                replace(attempted, error=str(exc)),
            )
            raise
        results.append(unit_result)
        if _is_unsaved(unit_result):
            await write_unit(
                context.graph_store,
                key,
                replace(attempted, error="chunk left unwritten on a name clash"),
            )
            continue
        await write_unit(
            context.graph_store,
            key,
            replace(attempted, state=RunUnitState.DONE, error=None),
        )
        if await committed_chunk_exists(context.graph_store, key, attempted.chunk_id):
            committed.add(attempted.chunk_id)
        else:
            committed.discard(attempted.chunk_id)
        if current.attempts:
            await set_run_state(
                context.graph_store,
                current,
                state=DocumentRunState.RUNNING,
                cause=None,
                attempts=0,
            )
    final = await read_run(context.graph_store, key)
    if (
        final is not None
        and final.state is DocumentRunState.RUNNING
        and not final.pending_units()
    ):
        await set_run_state(
            context.graph_store, final, state=DocumentRunState.COMPLETE, cause=None
        )
        # The document counts as waiting until its run is complete, so the
        # questions about its names can only be asked now.
        failures = await context.cleanup([], [], [], VectorWork())
        if failures:
            if results:
                results[-1] = _with_cleanup_failures(results[-1], failures)
            else:
                results.append(_with_cleanup_failures(AddResult(), failures))
    return results


async def _publish_unit(
    document: Document,
    chunks: list[Chunk],
    extracted: ExtractionBatch,
    *,
    first_unit: bool,
    previous_content_hash: str | None,
    placements: Mapping[UUID, ChunkPlacement],
    context: SaveContext,
    previous_chunk: Chunk | None = None,
    next_chunk: Chunk | None = None,
) -> AddResult:
    """Commit a list of chunks, with their extraction, as one Cutover Job.

    A unit commits one chunk. A document without chunks commits its Document
    and Section nodes through an empty list. ``previous_chunk`` and
    ``next_chunk`` are the committed chunks on either side of this unit's
    chunk. This job writes their NEXT_CHUNK edges to it.
    """
    unit_chunks = list(chunks)
    if extracted.llm_work:
        unit_chunks = attach_llm_work(unit_chunks, extracted.llm_work)
    document_key = document.resolved_document_key
    # Later units expect the content hash the first unit stored, so the
    # alias-conflict retry sees the document as unchanged.
    expected_hash = previous_content_hash if first_unit else document.content_hash
    partials = await _commit_batch(
        unit_chunks,
        [document],
        extracted,
        graph_store=context.graph_store,
        embedder=context.embedder,
        schema=context.schema,
        cutover_settings=context.cutover_settings,
        error_policy=context.error_policy,
        return_chunks=context.return_chunks,
        placements_by_id=dict(placements),
        tracer=context.tracer,
        embed_heading_path=context.embed_heading_path,
        cleanup=context.cleanup,
        previous_hashes={document_key: expected_hash},
        first_unit=first_unit,
        vector_store=context.vector_store,
        vector_sync=context.vector_sync,
        previous_chunk=previous_chunk,
        next_chunk=next_chunk,
    )
    return partials[0]


def combine_extractions(batches: Sequence[ExtractionBatch]) -> ExtractionBatch:
    """Join per-chunk extraction outputs into one batch, in chunk order.

    Each batch's relation indices point into its own entity list, so they are
    shifted by the number of entities that came before the batch.
    """
    entities: list[ExtractedEntity] = []
    relations: list[ExtractedRelation] = []
    claims: list[ExtractedClaim] = []
    failures: list[StageFailure] = []
    reports: list[EscalationReport] = []
    dropped: list[DroppedCount] = []
    llm_work: dict[UUID, ChunkLlmWork] = {}
    for batch in batches:
        offset = len(entities)
        entities.extend(batch.entities)
        relations.extend(
            relation.model_copy(
                update={
                    "source_index": relation.source_index + offset,
                    "target_index": relation.target_index + offset,
                }
            )
            for relation in batch.relations
        )
        claims.extend(
            claim.model_copy(
                update={
                    "about_indexes": [index + offset for index in claim.about_indexes],
                    "holder_index": (
                        None
                        if claim.holder_index is None
                        else claim.holder_index + offset
                    ),
                }
            )
            for claim in batch.claims
        )
        failures.extend(batch.failures)
        reports.append(batch.report)
        dropped.extend(batch.dropped)
        llm_work.update(batch.llm_work)
    return ExtractionBatch(
        entities=entities,
        relations=relations,
        claims=claims,
        failures=failures,
        report=EscalationReport.merge(reports),
        dropped=dropped,
        llm_work=llm_work,
    )


async def stage_update_extraction(
    record: StoredRun,
    chunks: Sequence[Chunk],
    *,
    extract: Callable[[], Awaitable[ExtractionBatch]],
    context: SaveContext,
) -> ExtractionBatch | None:
    """Extract an update's document once, and stage each chunk's output on its unit.

    When every unit already holds its staged output, that output is reused and
    nothing is extracted again. Returns None when the run was paused before the
    output was staged; nothing is written to the live version in that case.

    Args:
        record: The update run that stages the document.
        chunks: The chunks of the document, in order.
        extract: Extracts the whole document. Called only when the output is
            not staged yet.
        context: The dependencies of the staging.
    """
    key = record.document_key
    chunk_ids = [chunk.id for chunk in chunks if chunk.id is not None]
    units = {unit.chunk_id: unit for unit in record.units}
    staged_jsons = [
        units[chunk_id].staged_json
        if chunk_id in units and units[chunk_id].state is RunUnitState.DONE
        else None
        for chunk_id in chunk_ids
    ]
    if all(staged_json is not None for staged_json in staged_jsons):
        return combine_extractions(
            [
                ExtractionBatch.model_validate_json(staged_json)
                for staged_json in staged_jsons
                if staged_json is not None
            ]
        )
    current = await read_run(context.graph_store, key)
    if current is None or current.state is not DocumentRunState.RUNNING:
        return None
    attempted = {
        chunk_id: replace(units[chunk_id], attempts=units[chunk_id].attempts + 1)
        for chunk_id in chunk_ids
    }
    for unit in attempted.values():
        await write_unit(context.graph_store, key, unit)
    try:
        extracted = await extract()
    except Exception as exc:
        for unit in attempted.values():
            await write_unit(context.graph_store, key, replace(unit, error=str(exc)))
        raise
    slices = {
        chunk_id: _chunk_slice(extracted, chunk_id, batch_chunk_ids=chunk_ids)
        for chunk_id in chunk_ids
    }
    for chunk_id in chunk_ids:
        await write_unit(
            context.graph_store,
            key,
            replace(
                attempted[chunk_id],
                state=RunUnitState.DONE,
                error=None,
                staged_json=slices[chunk_id].model_dump_json(),
            ),
        )
    return combine_extractions([slices[chunk_id] for chunk_id in chunk_ids])


async def add_documents(  # noqa: PLR0912,PLR0915,PLR0913
    sources: SourcesType | None,
    *,
    text: str | None,
    documents: Sequence[Document] | None,
    loader: Loader | None,
    error_policy: ErrorPolicy,
    on_progress: Callable[[AddResult], None] | None,
    return_chunks: bool,
    read_options: ReadOptions | None,
    schema: GraphSchema,
    run: RunRecord,
    graph_store: GraphStore,
    embedder: Embedder,
    extractor: Extractor | LLMExtractor | None,
    llm_extractor: LLMExtractor | None,
    extraction_settings: ExtractionSettings,
    cutover_settings: CutoverJobSettings,
    chunker: Chunker,
    registry: LoaderRegistry,
    embed_heading_path: bool,
    cleanup: CleanupStep,
    tracer: Tracer,
    vector_store: VectorStore | None = None,
    vector_sync: VectorSync | None = None,
) -> AddResult:
    """Add content to the graph. ``Graph.add`` documents the arguments."""
    with tracer.start_as_current_span("agrag.ingestion.add"):
        resolved_read_options = read_options or ReadOptions()
        provided_count = sum(x is not None for x in (sources, text, documents))
        if provided_count != 1:
            raise ValueError(
                "Provide exactly one of 'sources', 'text', or 'documents'; "
                f"got {provided_count}."
            )
        if loader is not None and sources is None:
            raise ValueError(
                "A loader override requires 'sources'; it has no effect on "
                "'text' or 'documents'."
            )

        chunks: list[Chunk] = []
        documents_seen: list[Document] = []
        document_keys_seen: set[str] = set()
        escalation_reports: list[EscalationReport] = []
        partials: list[AddResult] = []
        routed_chunking: list[ChunkingStats] = []
        unchanged_documents = 0

        def _chunking_summary() -> ChunkingStats:
            return _sum_chunking(
                [ChunkingStats.from_documents(documents_seen, chunks), *routed_chunking]
            )

        def _record_document_keys(batch: Sequence[Document]) -> None:
            for document in batch:
                document_key = document.resolved_document_key
                if document_key in document_keys_seen:
                    raise ValueError(
                        "Each add call requires distinct document keys; "
                        f"duplicate: {document_key!r}."
                    )
                document_keys_seen.add(document_key)

        save_context = SaveContext(
            schema=schema,
            graph_store=graph_store,
            embedder=embedder,
            extractor=extractor,
            llm_extractor=llm_extractor,
            extraction_settings=extraction_settings,
            cutover_settings=cutover_settings,
            error_policy=error_policy,
            return_chunks=return_chunks,
            embed_heading_path=embed_heading_path,
            cleanup=cleanup,
            tracer=tracer,
            vector_store=vector_store,
            vector_sync=vector_sync,
        )

        # For ingestion stats accumulation
        final_stats = LoadStats()

        # For on_progress partial result helper
        def _build_partial_add_result() -> AddResult:
            ingestion_stats = IngestStats(
                documents=final_stats.documents,
                sources=final_stats.sources,
                skipped=final_stats.skipped,
                unchanged=unchanged_documents,
                quarantined=final_stats.quarantined,
                quarantined_items=list(final_stats.quarantined_items),
            )
            return _merge_add_results(
                partials,
                ingestion=ingestion_stats,
                chunking=_chunking_summary(),
                escalation=EscalationReport.merge(escalation_reports),
            )

        async for loaded_batch, stats in iter_document_batches(
            sources=sources,
            text=text,
            documents=documents,
            registry=registry,
            read_options=resolved_read_options,
            error_policy=error_policy,
            loader=loader,
            tracer=tracer,
        ):
            _record_document_keys(loaded_batch)
            final_stats.documents = stats.documents
            final_stats.sources = stats.sources
            final_stats.skipped = stats.skipped
            final_stats.quarantined = stats.quarantined
            final_stats.quarantined_items = list(stats.quarantined_items)
            # A key that already has a current version is an update, so the
            # decision the update path makes decides whether anything is written.
            previous_hashes: dict[str, str | None] = {}
            new_documents: list[Document] = []
            for document in loaded_batch:
                document_key = document.resolved_document_key
                await refuse_unfinished_run(graph_store, document_key)
                found = await find_document(graph_store, document_key=document_key)
                if found is None:
                    new_documents.append(document)
                    continue
                previous_hashes[document_key] = found.current_content_hash
                if not found.has_open_chunks:
                    new_documents.append(document)
                    continue
                updated = await update_document(
                    document_key,
                    text=None,
                    sources=None,
                    document=document,
                    loader=None,
                    error_policy=error_policy,
                    read_options=read_options,
                    force=False,
                    schema=schema,
                    run=run,
                    graph_store=graph_store,
                    embedder=embedder,
                    extractor=extractor,
                    llm_extractor=llm_extractor,
                    extraction_settings=extraction_settings,
                    cutover_settings=cutover_settings,
                    chunker=chunker,
                    registry=registry,
                    embed_heading_path=embed_heading_path,
                    cleanup=cleanup,
                    tracer=tracer,
                    vector_sync=vector_sync,
                    vector_store=vector_store,
                )
                if updated.no_op:
                    unchanged_documents += 1
                if updated.add_result is not None:
                    partials.append(updated.add_result)
                    routed_chunking.append(updated.add_result.chunking)
                    escalation_reports.append(updated.add_result.escalation)
            if new_documents:
                await validate_derived_facts_settings(
                    graph_store, cutover_settings.derived_facts
                )
            # Stamp before chunking: the schema fingerprint is part of the version id.
            stamped_documents = [run.stamp(document) for document in new_documents]
            chunk_batch = await asyncio.to_thread(
                chunk_documents, stamped_documents, chunker=chunker, tracer=tracer
            )
            documents_seen.extend(stamped_documents)
            # Each new document is saved as a run, one chunk at a time. Every
            # chunk is its own Cutover Job, so the chunks saved before an
            # interruption stay in the graph.
            new_chunks = [chunk for chunked in chunk_batch for chunk in chunked.chunks]
            chunks.extend(new_chunks)
            extracted_new = await extract_chunks(
                new_chunks,
                start_index=0,
                extractor=extractor,
                schema=schema,
                error_policy=error_policy,
                settings=extraction_settings,
                llm_extractor=llm_extractor,
                source_names={
                    document.id: build_source_name(
                        document.title,
                        document.uri,
                        document.resolved_document_key,
                    )
                    for document in stamped_documents
                },
                tracer=tracer,
            )
            escalation_reports.append(extracted_new.report)
            for document, chunked in zip(stamped_documents, chunk_batch, strict=True):
                saved = await create_run(
                    graph_store,
                    document=document,
                    kind=RunKind.ADD,
                    chunk_ids=[chunk.id for chunk in chunked.chunks if chunk.id],
                )
                partials.extend(
                    await publish_units(
                        saved,
                        chunked=chunked,
                        extracted=extracted_new,
                        batch_chunk_ids=[
                            chunk.id for chunk in new_chunks if chunk.id is not None
                        ],
                        previous_content_hash=previous_hashes.get(
                            document.resolved_document_key
                        ),
                        context=save_context,
                    )
                )

            if on_progress is not None:
                with contextlib.suppress(Exception):
                    on_progress(_build_partial_add_result())

        # Assemble the ingestion summary from this call's own walk.
        ingestion = IngestStats(
            documents=final_stats.documents,
            sources=final_stats.sources,
            skipped=final_stats.skipped,
            unchanged=unchanged_documents,
            quarantined=final_stats.quarantined,
            quarantined_items=list(final_stats.quarantined_items),
        )
        add_result = _merge_add_results(
            partials,
            ingestion=ingestion,
            chunking=_chunking_summary(),
            escalation=EscalationReport.merge(escalation_reports),
        )

        if on_progress is not None:
            with contextlib.suppress(Exception):
                on_progress(add_result)

        return add_result


async def _discard_run(graph_store: GraphStore, document_key: str) -> None:
    """Delete the key's run when it exists, so a key without one writes nothing."""
    if await read_run(graph_store, document_key) is not None:
        await delete_run(graph_store, document_key)


async def _open_update_run(
    graph_store: GraphStore, document: Document, chunks: Sequence[Chunk]
) -> StoredRun:
    """Return the run that stages this version, reusing one that already started.

    A running update run for the same version is reused, so its staged chunks
    are not extracted again. Any other run of the key is replaced.
    """
    key = document.resolved_document_key
    existing = await read_run(graph_store, key)
    if (
        existing is not None
        and existing.kind is RunKind.UPDATE
        and existing.state is DocumentRunState.RUNNING
        and version_id(existing.document()) == version_id(document)
    ):
        return existing
    return await create_run(
        graph_store,
        document=document,
        kind=RunKind.UPDATE,
        chunk_ids=[chunk.id for chunk in chunks if chunk.id],
    )


async def update_document(  # noqa: PLR0912,PLR0913,PLR0915
    document_key: str,
    *,
    text: str | None,
    sources: SourcesType | None,
    document: Document | None,
    loader: Loader | None,
    error_policy: ErrorPolicy,
    read_options: ReadOptions | None,
    force: bool,
    schema: GraphSchema,
    run: RunRecord,
    graph_store: GraphStore,
    embedder: Embedder,
    extractor: Extractor | LLMExtractor | None,
    llm_extractor: LLMExtractor | None,
    extraction_settings: ExtractionSettings,
    cutover_settings: CutoverJobSettings,
    chunker: Chunker,
    registry: LoaderRegistry,
    embed_heading_path: bool,
    cleanup: CleanupStep,
    tracer: Tracer,
    vector_store: VectorStore | None = None,
    vector_sync: VectorSync | None = None,
) -> UpdateResult:
    """Replace one document version. ``Graph.update`` documents the arguments."""
    with tracer.start_as_current_span("agrag.ingestion.update"):
        provided_count = sum(x is not None for x in (text, sources, document))
        if provided_count != 1:
            raise ValueError(
                "Provide exactly one of 'text', 'sources', or 'document'; "
                f"got {provided_count}."
            )

        resolved_read_options = read_options or ReadOptions()
        if document is not None:
            if document.resolved_document_key != document_key:
                raise ValueError(
                    f"The document key {document.resolved_document_key!r} does not "
                    f"match the update key {document_key!r}."
                )
        elif text is not None:
            normalized, normalization = normalize_inline_text(
                text, resolved_read_options
            )
            document = build_prose_document(
                source=SourceRef(uri=document_key, extension=".txt"),
                text=normalized,
                encoding="utf-8",
                source_format=SourceFormat.TXT,
                loader_name="inline",
                read_options=resolved_read_options,
                title="inline",
                sections=text_sections(normalized),
            ).model_copy(
                update={
                    "normalization": normalization,
                    "uri": f"inline://{document_key}",
                }
            )
        else:
            documents_from_source: list[Document] = []
            async for batch, _stats in iter_document_batches(
                sources=sources,
                registry=registry,
                read_options=resolved_read_options,
                error_policy=error_policy,
                loader=loader,
                tracer=tracer,
            ):
                documents_from_source.extend(batch)
            if len(documents_from_source) != 1:
                raise ValueError("The source must produce exactly one document.")
            document = documents_from_source[0].model_copy(
                update={
                    "document_key": document_key,
                    "id": Document.node_id_for(document_key=document_key),
                }
            )
        document = run.stamp(document)
        found = await find_document(graph_store, document_key=document_key)
        if text is not None and found is not None:
            document = document.model_copy(
                update={"title": found.current_title, "uri": found.current_uri}
            )
        document_source_name = build_source_name(
            document.title, document.uri, document.resolved_document_key
        )
        header_title = None if text is not None else document.title
        source_name_changed = (
            found is not None
            and text is None
            and extraction_settings.mode != "gliner"
            and document_source_name
            != build_source_name(found.current_title, found.current_uri, document_key)
        )
        decision = (
            UpdateDecision.NEW_VERSION
            if found is None
            else found.decide(
                content_hash=document.content_hash,
                version_id=version_id(document),
                chunker_hash=chunker.fingerprint,
                run=run,
                force=force or source_name_changed,
                title=header_title,
                metadata=document.metadata,
                published_at=document.published_at,
                content_date=document.content_date,
            )
        )
        if found is not None and decision is UpdateDecision.NO_OP:
            return UpdateResult(
                document_key=document_key,
                no_op=True,
                previous_content_hash=found.current_content_hash,
                new_content_hash=document.content_hash,
                decision=decision,
            )
        review_header_changes = None
        if found is not None and (
            decision is UpdateDecision.METADATA_ONLY
            or (decision is UpdateDecision.IN_PLACE and source_name_changed)
        ):
            changes = found.header_changes(
                title=header_title,
                metadata=document.metadata,
                published_at=document.published_at,
                content_date=document.content_date,
                file_name=(
                    document_source_name.file_name if document_source_name else None
                ),
            )
            if changes:
                review_header_changes = SourceHeaderChanges(
                    document_key=document_key, changes=changes
                ).model_dump_json()

        if found is not None and decision is UpdateDecision.METADATA_ONLY:

            async def write_metadata(transaction: GraphStoreTransaction) -> None:
                await transaction.execute_write(
                    update_document_metadata_query(),
                    {
                        "document_node_id": str(found.document_node_id),
                        "title": (
                            found.current_title
                            if header_title is None
                            else document.title
                        ),
                        "metadata": json.dumps(document.metadata),
                        "published_at": (
                            document.published_at.isoformat()
                            if document.published_at is not None
                            else None
                        ),
                        "content_date": (
                            document.content_date.isoformat()
                            if document.content_date is not None
                            else None
                        ),
                        "updated_at": datetime.now(UTC).isoformat(),
                    },
                )
                await transaction.execute_write(
                    flag_decisions_for_header_change_query(),
                    {
                        "document_node_id": str(found.document_node_id),
                        "review_header_changes": review_header_changes,
                    },
                )

            await graph_store.run_in_transaction(write_metadata)
            return UpdateResult(
                document_key=document_key,
                no_op=False,
                previous_content_hash=found.current_content_hash,
                new_content_hash=document.content_hash,
                decision=decision,
            )
        await validate_derived_facts_settings(
            graph_store, cutover_settings.derived_facts
        )
        in_place = decision is UpdateDecision.IN_PLACE

        candidates: list[UUID] = []
        if found is not None:
            candidates = await document_entity_candidates(
                graph_store, found.document_node_id
            )
        chunked = await asyncio.to_thread(
            chunk_documents, [document], chunker=chunker, tracer=tracer
        )
        chunks = [
            chunk for chunked_document in chunked for chunk in chunked_document.chunks
        ]
        placements = _placements_of(chunked)
        client_results: dict[UUID, ExtractionResult] = {}
        client_work: dict[UUID, ChunkLlmWork] = {}
        if (
            in_place
            and found is not None
            and extraction_settings.client_work
            and not source_name_changed
        ):
            rows = await graph_store.execute_read(
                chunk_client_results_query(),
                {"document_node_id": str(found.document_node_id)},
            )
            for row in rows:
                chunk_id = UUID(str(row["chunk_id"]))
                chunk = next((item for item in chunks if item.id == chunk_id), None)
                if chunk is not None and row["content_hash"] == chunk.content_hash:
                    stored_reply = json.loads(row["client_result"])
                    reply, reply_errors = validate_extraction_reply(stored_reply)
                    if reply is None:
                        raise ValueError(
                            f"stored extraction reply is invalid: {reply_errors}"
                        )
                    # A stored reply that names a type the current schema lacks is
                    # not reused. The passage goes back to pending work instead.
                    if unknown_type_errors(reply, schema):
                        continue
                    client_results[chunk_id] = convert_reply(
                        reply,
                        chunk,
                        schema,
                        source_name=document_source_name,
                    )
                    client_work[chunk_id] = ChunkLlmWork(
                        chunk_id=chunk_id,
                        state="applied",
                        rank_group=row["rank_group"],
                        rank_score=row["rank_score"],
                        local_result=row["local_result"],
                        client_result=row["client_result"],
                        client_model=row["client_model"],
                        client_prompt=row["client_prompt"],
                    )
        save_context = SaveContext(
            schema=schema,
            graph_store=graph_store,
            embedder=embedder,
            extractor=extractor,
            llm_extractor=llm_extractor,
            extraction_settings=extraction_settings,
            cutover_settings=cutover_settings,
            error_policy=error_policy,
            return_chunks=False,
            embed_heading_path=embed_heading_path,
            cleanup=cleanup,
            tracer=tracer,
            vector_store=vector_store,
            vector_sync=vector_sync,
        )
        staging: StoredRun | None = None
        if found is not None and not in_place:
            staging = await _open_update_run(graph_store, document, chunks)

            async def _extract_document() -> ExtractionBatch:
                return await extract_chunks(
                    chunks,
                    start_index=0,
                    extractor=extractor,
                    schema=schema,
                    error_policy=error_policy,
                    settings=extraction_settings,
                    llm_extractor=llm_extractor,
                    source_names={document.id: document_source_name},
                    tracer=tracer,
                )

            staged = await stage_update_extraction(
                staging,
                chunks,
                extract=_extract_document,
                context=save_context,
            )
            if staged is None:
                return UpdateResult(
                    document_key=document_key,
                    no_op=False,
                    previous_content_hash=found.current_content_hash,
                    new_content_hash=None,
                    decision=decision,
                )
            extracted = staged
        else:
            extracted = await extract_chunks(
                chunks,
                start_index=0,
                extractor=extractor,
                schema=schema,
                error_policy=error_policy,
                settings=extraction_settings,
                llm_extractor=llm_extractor,
                client_results=client_results,
                client_work=client_work,
                source_names={document.id: document_source_name},
                tracer=tracer,
            )
        entities = extracted.entities
        relations = extracted.relations
        extraction_failures = extracted.failures
        # A version with a failed chunk must not read as current. Dropping the
        # stamps makes the next update extract the document again instead of
        # returning a no-op.
        failed_chunk_ids = {failure.item_id for failure in extraction_failures}
        if failed_chunk_ids:
            chunks, [document] = _without_extraction_stamps(chunks, [document])
        if extraction_settings.client_work and not in_place:
            chunks = attach_llm_work(chunks, extracted.llm_work)

        change = (
            None
            if in_place
            else DocumentChange(
                document_node_id=Document.node_id_for(document_key=document_key),
                document_key=document_key,
                verb="add" if found is None else "update",
                content_hash=document.content_hash,
                previous_content_hash=(
                    found.current_content_hash if found is not None else None
                ),
                version_id=version_id(document),
            )
        )
        in_place_refresh = (
            InPlaceRefresh(
                document_node_id=found.document_node_id,
                chunk_ids=[
                    chunk.id
                    for chunk in chunks
                    if chunk.id is not None and str(chunk.id) not in failed_chunk_ids
                ],
                extraction_fingerprint=(
                    run.extraction_fingerprint if not failed_chunk_ids else None
                ),
                clear_missing_llm_work=extraction_settings.client_work,
                review_header_changes=review_header_changes,
                llm_work=(
                    list(extracted.llm_work.values())
                    if extraction_settings.client_work
                    else []
                ),
            )
            if in_place and found is not None
            else None
        )

        async def _attempt() -> tuple[AddResult, list[StageFailure], int]:
            components: list[MatchComponent] = []
            deferred = DeferredWrites()
            # The pending write fills the structure ids, and run_cutover_job reads
            # them only after that write, so the list is shared rather than copied.
            keep_node_ids: list[UUID] = [
                chunk.id for chunk in chunks if chunk.id is not None
            ]
            created_entity_ids: list[UUID] = []

            async def _pending_write(job_id: UUID) -> AddResult:
                ingested = await ingest_chunks(
                    chunks,
                    [document],
                    entities,
                    relations,
                    extraction_failures,
                    graph_store=graph_store,
                    embedder=embedder,
                    graph_schema=schema,
                    error_policy=error_policy,
                    ingestion=IngestStats(documents=1),
                    return_chunks=False,
                    job_id=job_id,
                    rebuilt_components=components,
                    placements=placements,
                    tracer=tracer,
                    embed_heading_path=embed_heading_path,
                    dropped=extracted.dropped,
                    claims=extracted.claims,
                    deferred=deferred,
                    reuse_chunks=in_place,
                    vector_store=vector_store,
                    vector_sync=vector_sync,
                )
                keep_node_ids.extend(ingested.structure_node_ids)
                created_entity_ids.extend(ingested.created_entity_ids)
                return ingested.add_result

            return await run_cutover_job(
                verb="update",
                document_key=document_key,
                affected_entity_ids=candidates,
                graph_store=graph_store,
                settings=cutover_settings,
                pending_write=_pending_write,
                cleanup=cleanup,
                components=components,
                deferred=deferred,
                # The node id depends on the key only, so the close also reaches a
                # version that a racing writer committed after the lookup above.
                close_document_node_id=(
                    None
                    if in_place
                    else Document.node_id_for(document_key=document_key)
                ),
                keep_node_ids=keep_node_ids,
                created_entity_ids=created_entity_ids,
                tracer=tracer,
                in_place=in_place_refresh,
                change=change,
                vector_sync=vector_sync,
                expected_schema_fingerprint=stored_schema_fingerprint(schema),
            )

        try:
            add_result, cleanup_failures, parts_closed = await _retry_on_alias_conflict(
                graph_store,
                _attempt,
                document_key=document_key,
                expected_content_hash=(
                    found.current_content_hash if found is not None else None
                ),
            )
        except GraphStoreAliasConflictError as conflict:
            if staging is not None:
                await record_run_failure(graph_store, staging, str(conflict))
            if error_policy is ErrorPolicy.RAISE:
                raise
            failure = _alias_conflict_failure(document_key, conflict)
            return UpdateResult(
                document_key=document_key,
                no_op=False,
                previous_content_hash=(found.current_content_hash if found else None),
                new_content_hash=None,
                decision=decision,
                add_result=AddResult(
                    storage=StorageStats(failures=[failure], failures_total=1)
                ),
            )
        except CutoverJobLeaseError:
            raise
        except Exception as exc:
            if staging is not None:
                await record_run_failure(graph_store, staging, str(exc))
            raise
        completed_failures: list[StageFailure] = []
        if staging is not None:
            await set_run_state(
                graph_store, staging, state=DocumentRunState.COMPLETE, cause=None
            )
            # The job's cleanup ran while the document still counted as waiting.
            completed_failures = await cleanup([], [], [], VectorWork())
        return UpdateResult(
            document_key=document_key,
            no_op=False,
            previous_content_hash=(found.current_content_hash if found else None),
            new_content_hash=document.content_hash,
            parts_closed=parts_closed,
            decision=decision,
            add_result=_with_cleanup_failures(
                add_result, [*cleanup_failures, *completed_failures]
            ).model_copy(
                update={
                    "chunking": ChunkingStats.from_documents([document], chunks),
                    "escalation": extracted.report,
                }
            ),
        )


async def delete_document(  # noqa: PLR0913
    document_key: str,
    *,
    graph_store: GraphStore,
    cutover_settings: CutoverJobSettings,
    cleanup: CleanupStep,
    tracer: Tracer,
    vector_sync: VectorSync | None = None,
) -> UpdateResult:
    """Soft-delete one document. ``Graph.delete_document`` documents the arguments."""
    with tracer.start_as_current_span("agrag.ingestion.delete_document"):
        await _discard_run(graph_store, document_key)
        found = await find_document(graph_store, document_key=document_key)
        if found is None:
            return UpdateResult(document_key=document_key, no_op=True)
        candidates = await document_entity_candidates(
            graph_store, found.document_node_id
        )

        change = (
            DocumentChange(
                document_node_id=found.document_node_id,
                document_key=document_key,
                verb="delete",
                content_hash=None,
                previous_content_hash=found.current_content_hash,
                version_id=None,
            )
            if found.has_open_chunks
            else None
        )
        _, _, parts_closed = await run_cutover_job(
            verb="delete_document",
            document_key=document_key,
            affected_entity_ids=candidates,
            graph_store=graph_store,
            settings=cutover_settings,
            pending_write=_no_pending_write,
            cleanup=cleanup,
            deferred=DeferredWrites(),
            created_entity_ids=[],
            close_document_node_id=found.document_node_id,
            change=change,
            tracer=tracer,
            vector_sync=vector_sync,
        )
        return UpdateResult(
            document_key=document_key,
            no_op=False,
            previous_content_hash=found.current_content_hash,
            parts_closed=parts_closed,
        )


async def purge_document(  # noqa: PLR0913
    document_key: str,
    *,
    graph_store: GraphStore,
    cutover_settings: CutoverJobSettings,
    cleanup: CleanupStep,
    tracer: Tracer,
    vector_sync: VectorSync | None = None,
) -> UpdateResult:
    """Hard-delete one document. ``Graph.purge_document`` documents the arguments."""
    with tracer.start_as_current_span("agrag.ingestion.purge_document"):
        await _discard_run(graph_store, document_key)
        found = await find_document(graph_store, document_key=document_key)
        if found is None:
            return UpdateResult(document_key=document_key, no_op=True)
        document_params = {"document_node_id": str(found.document_node_id)}
        bounded_params = {
            **document_params,
            "limit": _PURGE_RECORD_LIMIT + 1,
        }
        content_ids = await graph_store.execute_read(
            document_content_ids_query(), bounded_params
        )
        if not content_ids:
            return UpdateResult(document_key=document_key, no_op=True)
        if len(content_ids) > _PURGE_RECORD_LIMIT:
            raise ValueError(
                f"Cannot purge document {document_key!r}: it exceeds the "
                f"safe limit of {_PURGE_RECORD_LIMIT} content records."
            )
        relations = await graph_store.execute_read(
            document_cited_relation_ids_query(), bounded_params
        )
        if len(relations) > _PURGE_RECORD_LIMIT:
            raise ValueError(
                f"Cannot purge document {document_key!r}: it exceeds the "
                f"safe limit of {_PURGE_RECORD_LIMIT} cited relations."
            )
        mentioned = await graph_store.execute_read(
            document_mentioned_entities_query(), bounded_params
        )
        if len(mentioned) > _PURGE_RECORD_LIMIT:
            raise ValueError(
                f"Cannot purge document {document_key!r}: affected-entity "
                f"tracking exceeds the safe limit of {_PURGE_RECORD_LIMIT} records."
            )
        cited_limit = _PURGE_RECORD_LIMIT + 1 - len(mentioned)
        cited = await graph_store.execute_read(
            document_cited_relation_endpoints_query(),
            {**document_params, "limit": cited_limit},
        )
        if len(mentioned) + len(cited) > _PURGE_RECORD_LIMIT:
            raise ValueError(
                f"Cannot purge document {document_key!r}: affected-entity "
                f"tracking exceeds the safe limit of {_PURGE_RECORD_LIMIT} records."
            )
        affected = list(
            dict.fromkeys(UUID(str(row["id"])) for row in [*mentioned, *cited])
        )
        change = DocumentChange(
            document_node_id=found.document_node_id,
            document_key=document_key,
            verb="purge",
            content_hash=None,
            previous_content_hash=found.current_content_hash,
            version_id=None,
        )
        _, _, parts_closed = await run_cutover_job(
            verb="purge_document",
            document_key=document_key,
            affected_entity_ids=affected,
            graph_store=graph_store,
            settings=cutover_settings,
            pending_write=_no_pending_write,
            cleanup=cleanup,
            deferred=DeferredWrites(),
            created_entity_ids=[],
            close_document_node_id=found.document_node_id,
            change=change,
            tracer=tracer,
            vector_sync=vector_sync,
        )
        return UpdateResult(
            document_key=document_key,
            no_op=False,
            previous_content_hash=found.current_content_hash,
            parts_closed=parts_closed,
        )
