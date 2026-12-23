"""Continues the runs that an interruption left unfinished.

``Graph.open`` resumes every running run. An explicit call can also resume a
paused or failed run, which starts its attempts again. A run gets three
attempts for a chunk, counted across restarts, with a backoff between attempts
within one call. Then it is marked failed with the cause.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace

from opentelemetry.trace import Tracer

from agrag.chunking import Chunker
from agrag.common.data_models.document import Document
from agrag.common.data_models.document_run import (
    MAX_UNIT_ATTEMPTS,
    DocumentRunState,
    DocumentRunStatus,
)
from agrag.common.data_models.vector_record import VectorWork
from agrag.cypher.document_runs import runs_in_state_query
from agrag.graphdb.base import GraphStore
from agrag.ingestion._cutover import CutoverJobLeaseError
from agrag.ingestion._document_lifecycle import find_document
from agrag.ingestion._document_runs import (
    WAITING_FOR_WRITER,
    RunKind,
    RunUnitState,
    StoredRun,
    read_run,
    record_run_failure,
    set_run_state,
    status_of,
    write_unit,
)
from agrag.ingestion._ingest import SaveContext, publish_units
from agrag.ingestion._ingest_pipeline import extract_chunks
from agrag.ingestion._mentions import source_name as build_source_name
from agrag.ingestion._walk import chunk_documents
from agrag.ingestion.reports import UpdateResult


async def resume_document_runs(
    graph_store: GraphStore,
    *,
    document_key: str | None,
    context: SaveContext,
    resume_update: Callable[[Document], Awaitable[UpdateResult]],
    chunker: Chunker,
    backoff_seconds: float,
    tracer: Tracer,
) -> list[DocumentRunStatus]:
    """Continue the runs of one key, or every running run when no key is given.

    Args:
        graph_store: The store that holds the runs.
        document_key: The key to resume. It resumes a paused or failed run as
            well as a running one. None resumes only running runs.
        context: The dependencies that publish add runs.
        resume_update: Runs the update of a stored document again. It stages
            the chunks that are not staged and then replaces the current version.
        chunker: Splits the stored document into the same chunks as before.
        backoff_seconds: The wait before the second attempt in one call. Each
            later attempt in the call waits twice as long.
        tracer: Opens the chunking spans.

    Returns:
        The status of each run that was resumed, in key order.
    """
    if document_key is None:
        rows = await graph_store.execute_read(
            runs_in_state_query(), {"state": str(DocumentRunState.RUNNING)}
        )
        keys = [str(row["document_key"]) for row in rows]
    else:
        keys = [document_key]
    statuses: list[DocumentRunStatus] = []
    for key in keys:
        record = await read_run(graph_store, key)
        if record is None:
            continue
        if document_key is not None and record.state is not DocumentRunState.COMPLETE:
            record = await _restart_attempts(graph_store, record)
        record = await _drive(
            graph_store,
            record,
            context=context,
            resume_update=resume_update,
            chunker=chunker,
            backoff_seconds=backoff_seconds,
            tracer=tracer,
        )
        if record is not None:
            statuses.append(status_of(record))
    return statuses


async def _restart_attempts(graph_store: GraphStore, record: StoredRun) -> StoredRun:
    """Mark an explicitly resumed run running with fresh attempts."""
    restarted = await set_run_state(
        graph_store,
        record,
        state=DocumentRunState.RUNNING,
        cause=None,
        attempts=0,
    )
    for unit in restarted.units:
        if unit.state is RunUnitState.PENDING and unit.attempts >= MAX_UNIT_ATTEMPTS:
            await write_unit(
                graph_store,
                record.document_key,
                replace(unit, attempts=0, error=None),
            )
    refreshed = await read_run(graph_store, record.document_key)
    return refreshed if refreshed is not None else restarted


def _exhausted_cause(record: StoredRun) -> str | None:
    """Return the cause when the run has used up its attempts, else None."""
    for unit in record.units:
        if unit.failed():
            return unit.error or record.cause or "attempts exhausted"
    if record.attempts >= MAX_UNIT_ATTEMPTS:
        return record.cause or "attempts exhausted"
    return None


logger = logging.getLogger(__name__)


async def _complete(
    graph_store: GraphStore, record: StoredRun, *, context: SaveContext
) -> StoredRun:
    """Complete a run, then run the cleanup that waited for the run to complete.

    Failures of that cleanup are logged. The run has already committed, so
    recovery has no caller that could receive them.
    """
    completed = await set_run_state(
        graph_store, record, state=DocumentRunState.COMPLETE, cause=None
    )
    for failure in await context.cleanup([], [], [], VectorWork()):
        logger.warning(
            "Matching after recovery failed for %s: %s",
            record.document_key,
            failure.error_message,
        )
    return completed


async def _drive(  # noqa: PLR0913
    graph_store: GraphStore,
    record: StoredRun,
    *,
    context: SaveContext,
    resume_update: Callable[[Document], Awaitable[UpdateResult]],
    chunker: Chunker,
    backoff_seconds: float,
    tracer: Tracer,
) -> StoredRun | None:
    """Run attempts until the run completes, pauses, fails or disappears."""
    current: StoredRun | None = record
    if current.waiting is not None:
        current = await set_run_state(
            graph_store,
            current,
            state=DocumentRunState.RUNNING,
            cause=current.cause,
        )
    while current is not None and current.state is DocumentRunState.RUNNING:
        if (
            current.units
            and not current.pending_units()
            and current.kind is RunKind.ADD
        ):
            return await _complete(graph_store, current, context=context)
        cause = _exhausted_cause(current)
        if cause is not None:
            return await set_run_state(
                graph_store, current, state=DocumentRunState.FAILED, cause=cause
            )
        if current.attempts:
            await asyncio.sleep(backoff_seconds * 2 ** (current.attempts - 1))
        try:
            if current.kind is RunKind.ADD:
                document = current.document()
                chunked = (
                    await asyncio.to_thread(
                        chunk_documents,
                        [document],
                        chunker=chunker,
                        tracer=tracer,
                    )
                )[0]
                pending_ids = {unit.chunk_id for unit in current.pending_units()}
                pending_chunks = [
                    chunk
                    for chunk in chunked.chunks
                    if chunk.id is not None and chunk.id in pending_ids
                ]
                extracted = await extract_chunks(
                    pending_chunks,
                    start_index=0,
                    extractor=context.extractor,
                    schema=context.schema,
                    error_policy=context.error_policy,
                    settings=context.extraction_settings,
                    llm_extractor=context.llm_extractor,
                    source_names={
                        document.id: build_source_name(
                            document.title,
                            document.uri,
                            document.resolved_document_key,
                        )
                    },
                    tracer=tracer,
                )
                previous = await find_document(
                    graph_store, document_key=current.document_key
                )
                await publish_units(
                    current,
                    chunked=chunked,
                    extracted=extracted,
                    batch_chunk_ids=[chunk.id for chunk in pending_chunks if chunk.id],
                    previous_content_hash=(
                        previous.current_content_hash if previous is not None else None
                    ),
                    context=context,
                )
            else:
                result = await resume_update(current.document())
                if result.no_op:
                    # Recovery already committed this version, so the update has
                    # nothing left to write and will not complete the run.
                    return await _complete(graph_store, current, context=context)
        except CutoverJobLeaseError:
            return await set_run_state(
                graph_store,
                current,
                state=DocumentRunState.RUNNING,
                cause=current.cause,
                attempts=current.attempts,
                waiting=WAITING_FOR_WRITER,
            )
        except Exception as exc:
            await record_run_failure(graph_store, current, str(exc))
        current = await read_run(graph_store, current.document_key)
    return current
