"""Run a guarded write now, or hold the rows it did not apply until commit.

A job writes only the rows it created. A write that reaches a committed row
reports ``written`` false, and the record is kept in a ``DeferredWrites`` list.
The commit transaction replays that list after the job flips to committed, so
committed rows change only together with the commit.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, TypeVar
from uuid import UUID

from agrag.common.data_models.graph_record import DeferredWrites
from agrag.cypher.cutover_job_write import record_replay_progress_query
from agrag.cypher.resolution_write import upsert_matches_query
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.errors import GraphStoreWriteConflictError


_REPLAY_BATCH_SIZE = 256

_T = TypeVar("_T")


async def write_or_defer(
    executor: GraphStore | GraphStoreTransaction,
    query: str,
    records: Sequence[Mapping[str, Any]],
    *,
    deferred: DeferredWrites | None,
    pending_job_id: str | None,
) -> list[dict[str, Any]]:
    """Run a batched guarded write and defer the records it did not apply.

    Args:
        executor: Where the write runs. A store or a transaction.
        query: A query whose rows carry ``id`` and ``written``.
        records: The ``$records`` for the query. Each record carries the
            ``pending_job_id`` the query compares against.
        deferred: Where the unapplied records go. None when there is no job,
            in which case no record can be reported unwritten.
        pending_job_id: The job the write belongs to, which fences it, or
            None outside a job.

    Returns:
        The rows the query returned, so callers can read the matched ids.

    Raises:
        GraphStoreFenceError: The job no longer holds a live pending lease.
    """
    rows = await executor.execute_write(
        query, {"records": list(records), "pending_job_id": pending_job_id}
    )
    if deferred is not None:
        deferred.add_unwritten(query, records, rows, require_all=False)
    return rows


async def run_staged_transaction(
    graph_store: GraphStore,
    work: Callable[[GraphStoreTransaction, DeferredWrites | None], Awaitable[_T]],
    *,
    deferred: DeferredWrites | None,
) -> _T:
    """Run a transaction callback and publish its deferred writes on commit.

    Neo4j reruns a callback after a transient failure, and a rolled-back
    callback leaves no rows behind. Each attempt stages its deferred writes in
    a fresh list, and only the attempt that commits adds its list to
    ``deferred``. Entries from failed or retried attempts never reach the
    commit transaction.

    Args:
        graph_store: The store that runs the transaction.
        work: The transaction callback. It receives the staging list for the
            current attempt, or None when ``deferred`` is None.
        deferred: The job's list. None when there is no job.

    Returns:
        Whatever ``work`` returns.
    """
    staged: DeferredWrites | None = None

    async def attempt(transaction: GraphStoreTransaction) -> _T:
        nonlocal staged
        staged = DeferredWrites() if deferred is not None else None
        return await work(transaction, staged)

    committed_result = await graph_store.run_in_transaction(attempt)
    if deferred is not None and staged is not None:
        deferred.entries.extend(staged.entries)
        deferred.vector_targets.extend(staged.vector_targets)
    return committed_result


async def replay_deferred(
    txn: GraphStoreTransaction,
    deferred: DeferredWrites,
    *,
    job_id: UUID | None = None,
    skip: int = 0,
    skip_match_ids: frozenset[str] = frozenset(),
) -> None:
    """Run a job's deferred writes inside its commit transaction.

    The records carry ``pending_job_id`` None, so a committed row is owned by
    the replay and is written. Entries without a ``records`` key are run as
    given, with ``require_all`` removed from their parameters.

    Each statement is one step, and a batch of records is one step. With a
    ``job_id`` the number of finished steps is recorded on the job after every
    step, so that crash recovery can pass it back as ``skip`` and not repeat a
    write that accumulates, such as a merge count. A skipped match still takes
    its step, so step numbers do not shift between commit attempts.

    Args:
        txn: The commit transaction. A raised error rolls it back.
        deferred: The writes the job held back, in write order.
        job_id: The job to record progress on, or None to record none.
        skip: How many leading steps to leave out because they already ran.
        skip_match_ids: Match ids the commit admission check refused. Their
            deferred rewrites are left out of the replay.

    Raises:
        GraphStoreWriteConflictError: A replayed write reached a row that
            another in-flight job owns, or a row that a replay requires is
            missing.
    """
    step = 0

    async def finish_step() -> None:
        nonlocal step
        step += 1
        if job_id is not None:
            await txn.execute_write(
                record_replay_progress_query(),
                {"job_id": str(job_id), "replayed": step},
            )

    for query, parameters in deferred.entries:
        is_match_rewrite = query == upsert_matches_query()
        if "records" not in parameters:
            if step < skip:
                step += 1
                continue
            if not (
                is_match_rewrite
                and skip_match_ids
                and str(parameters.get("match_id")) in skip_match_ids
            ):
                rows = await txn.execute_write(query, _without_require_all(parameters))
                _require_written(rows)
            await finish_step()
            continue
        records = parameters["records"]
        require_all = bool(parameters.get("require_all", True))
        for start in range(0, len(records), _REPLAY_BATCH_SIZE):
            if step < skip:
                step += 1
                continue
            batch = records[start : start + _REPLAY_BATCH_SIZE]
            if is_match_rewrite and skip_match_ids:
                batch = [
                    record
                    for record in batch
                    if str(record.get("match_id")) not in skip_match_ids
                ]
            if batch:
                rows = await txn.execute_write(query, {"records": batch})
                _require_written(rows)
                if require_all and len(rows) != len(batch):
                    raise GraphStoreWriteConflictError(
                        "a deferred write lost its target row"
                    )
            await finish_step()


def _without_require_all(parameters: Mapping[str, Any]) -> dict[str, Any]:
    """Return the parameters that a statement receives, without the flag."""
    return {key: value for key, value in parameters.items() if key != "require_all"}


def _require_written(rows: Sequence[Mapping[str, Any]]) -> None:
    """Raise when a replayed write reports that a row belongs to another job."""
    if any(row.get("written") is False for row in rows):
        raise GraphStoreWriteConflictError(
            "a deferred write reached a row that another job owns"
        )
