"""Durable record of the run that saves one document chunk by chunk.

The run node stores the stamped document, so a later process can rebuild the
same chunks. Each chunk is a unit with its own attempt count and error. A unit
is done once its chunk is saved, or, for an update, once its extraction output
is staged.
"""

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from agrag.common.data_models.document import Document
from agrag.common.data_models.document_run import (
    MAX_UNIT_ATTEMPTS,
    DocumentRunState,
    DocumentRunStatus,
    build_run_status,
)
from agrag.cypher.document_runs import (
    committed_chunk_exists_query,
    committed_chunk_ids_query,
    create_run_query,
    create_units_query,
    delete_run_query,
    delete_units_query,
    read_run_query,
    read_units_query,
    set_run_state_query,
    set_unit_query,
)
from agrag.graphdb.base import GraphStore
from agrag.ingestion.errors import DocumentRunInProgressError


WAITING_FOR_WRITER = (
    "another writer holds this document's lease; the run continues when that "
    "writer finishes or its lease expires"
)


class RunKind(StrEnum):
    """What a run saves: a new document, or a new version of an existing one."""

    ADD = "add"
    UPDATE = "update"


class RunUnitState(StrEnum):
    """Whether a unit's chunk is saved (or staged) yet."""

    PENDING = "pending"
    DONE = "done"


@dataclass(frozen=True)
class RunUnit:
    """One chunk of a run and what has happened to it.

    Attributes:
        chunk_id: The id of the chunk the unit saves.
        position: The chunk's place in the document, from 0.
        state: Whether the unit is done.
        attempts: How many times the unit has been tried, across restarts.
        error: The message of the last failed attempt, or None.
        staged_json: The extraction output of an update's unit, as JSON, or
            None for an add.
    """

    chunk_id: UUID
    position: int
    state: RunUnitState
    attempts: int
    error: str | None
    staged_json: str | None

    def failed(self) -> bool:
        """Return whether the unit has used up its attempts without finishing."""
        return self.state is RunUnitState.PENDING and self.attempts >= MAX_UNIT_ATTEMPTS


@dataclass(frozen=True)
class StoredRun:
    """The stored state of one document's run.

    Attributes:
        id: The run's id.
        document_key: The key of the document the run saves.
        kind: Whether the run saves a new document or a new version.
        state: The lifecycle state of the run.
        attempts: How many attempts at the run's final step have been made.
        cause: The message that stopped the run, or None.
        waiting: Why the last attempt could not proceed, or None.
        document_json: The stamped document, as JSON.
        units: The chunk units in document order.
    """

    id: UUID
    document_key: str
    kind: RunKind
    state: DocumentRunState
    attempts: int
    cause: str | None
    waiting: str | None
    document_json: str
    units: list[RunUnit]

    def document(self) -> Document:
        """Return the stamped document the run saves."""
        return Document.model_validate_json(self.document_json)

    def pending_units(self) -> list[RunUnit]:
        """Return the units that are not done, in document order."""
        return [unit for unit in self.units if unit.state is RunUnitState.PENDING]


def status_of(record: StoredRun) -> DocumentRunStatus:
    """Return the public status of a run, with the call that moves it on."""
    done = sum(unit.state is RunUnitState.DONE for unit in record.units)
    failed = sum(unit.failed() for unit in record.units)
    return build_run_status(
        document_key=record.document_key,
        state=record.state,
        cause=record.cause,
        waiting=record.waiting,
        units=len(record.units),
        done=done,
        failed=failed,
    )


def _unit_from_row(row: dict[str, Any]) -> RunUnit:
    """Build one unit from a units query row."""
    staged = row.get("staged_json")
    error = row.get("error")
    return RunUnit(
        chunk_id=UUID(str(row["chunk_id"])),
        position=int(row["position"]),
        state=RunUnitState(str(row["state"])),
        attempts=int(row.get("attempts") or 0),
        error=str(error) if error is not None else None,
        staged_json=str(staged) if staged is not None else None,
    )


async def read_run(graph_store: GraphStore, document_key: str) -> StoredRun | None:
    """Read the run of one document key, or None when the key has no run."""
    rows = await graph_store.execute_read(
        read_run_query(), {"document_key": document_key}
    )
    if not rows:
        return None
    row = rows[0]
    unit_rows = await graph_store.execute_read(
        read_units_query(), {"document_key": document_key}
    )
    cause = row.get("cause")
    waiting = row.get("waiting")
    return StoredRun(
        id=UUID(str(row["id"])),
        document_key=document_key,
        kind=RunKind(str(row["kind"])),
        state=DocumentRunState(str(row["state"])),
        attempts=int(row.get("attempts") or 0),
        cause=str(cause) if cause is not None else None,
        waiting=str(waiting) if waiting is not None else None,
        document_json=str(row["document_json"]),
        units=[_unit_from_row(unit_row) for unit_row in unit_rows],
    )


async def create_run(
    graph_store: GraphStore,
    *,
    document: Document,
    kind: RunKind,
    chunk_ids: list[UUID],
) -> StoredRun:
    """Replace any run of the key with a new running run for the document.

    Args:
        graph_store: The store that holds the run.
        document: The stamped document the run saves.
        kind: Whether the run saves a new document or a new version.
        chunk_ids: The ids of the document's chunks, in order.

    Returns:
        The stored run, with every unit pending.
    """
    key = document.resolved_document_key
    await delete_run(graph_store, key)
    run_id = uuid4()
    await graph_store.execute_write(
        create_run_query(),
        {
            "id": str(run_id),
            "document_key": key,
            "kind": str(kind),
            "document_json": document.model_dump_json(),
        },
    )
    await graph_store.execute_write(
        create_units_query(),
        {
            "id": str(run_id),
            "units": [
                {"chunk_id": str(chunk_id), "position": position}
                for position, chunk_id in enumerate(chunk_ids)
            ],
        },
    )
    created = await read_run(graph_store, key)
    if created is None:
        raise RuntimeError(f"run for {key!r} was not stored")
    return created


async def delete_run(graph_store: GraphStore, document_key: str) -> None:
    """Delete the run of one document key and all of its units."""
    params = {"document_key": document_key}
    await graph_store.execute_write(delete_units_query(), params)
    await graph_store.execute_write(delete_run_query(), params)


async def set_run_state(
    graph_store: GraphStore,
    record: StoredRun,
    *,
    state: DocumentRunState,
    cause: str | None,
    attempts: int | None = None,
    waiting: str | None = None,
) -> StoredRun:
    """Store a run's state, cause, attempt count and waiting reason.

    Every call replaces the waiting reason, so a reason stays only while the
    attempt that set it is the latest one.
    """
    next_attempts = record.attempts if attempts is None else attempts
    await graph_store.execute_write(
        set_run_state_query(),
        {
            "document_key": record.document_key,
            "state": str(state),
            "cause": cause,
            "attempts": next_attempts,
            "waiting": waiting,
        },
    )
    return replace(
        record,
        state=state,
        cause=cause,
        attempts=next_attempts,
        waiting=waiting,
    )


async def write_unit(graph_store: GraphStore, document_key: str, unit: RunUnit) -> None:
    """Store one unit's state, attempts, error and staged output."""
    await graph_store.execute_write(
        set_unit_query(),
        {
            "document_key": document_key,
            "chunk_id": str(unit.chunk_id),
            "state": str(unit.state),
            "attempts": unit.attempts,
            "error": unit.error,
            "staged_json": unit.staged_json,
        },
    )


async def committed_chunk_ids(graph_store: GraphStore, document_key: str) -> set[UUID]:
    """Return the ids of the chunks that a document's committed version holds."""
    rows = await graph_store.execute_read(
        committed_chunk_ids_query(), {"document_key": document_key}
    )
    return {UUID(str(row["chunk_id"])) for row in rows}


async def committed_chunk_exists(
    graph_store: GraphStore, document_key: str, chunk_id: UUID
) -> bool:
    """Return whether one chunk belongs to the document's committed version."""
    rows = await graph_store.execute_read(
        committed_chunk_exists_query(),
        {"document_key": document_key, "chunk_id": str(chunk_id)},
    )
    return bool(rows)


async def refuse_unfinished_run(graph_store: GraphStore, document_key: str) -> None:
    """Raise when the key has a run that is not complete.

    Raises:
        DocumentRunInProgressError: The run is running, paused or failed.
    """
    record = await read_run(graph_store, document_key)
    if record is not None and record.state is not DocumentRunState.COMPLETE:
        raise DocumentRunInProgressError(status_of(record))


async def record_run_failure(
    graph_store: GraphStore, record: StoredRun, cause: str
) -> StoredRun:
    """Count one failed attempt at the run's final step and keep its cause."""
    return await set_run_state(
        graph_store,
        record,
        state=DocumentRunState.RUNNING,
        cause=cause,
        attempts=record.attempts + 1,
    )
