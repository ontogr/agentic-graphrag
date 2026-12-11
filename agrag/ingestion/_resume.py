"""Crash recovery for interrupted Cutover Jobs, run from ``Graph.open()``.

The resume hook closes the loop the Cutover Job runner leaves open when a
process dies mid-call. A job whose worker died before its commit flip is
rolled back — its tagged writes are deleted, and the live graph never saw
them. A job that died while rolling back is finished the same way. A job
that died after committing is rolled forward: its cleanup phase runs
against the snapshot the job recorded, and the job reaches its terminal
state. Every outcome converges to as-if-never-happened or as-if-completed.

A job can be recovered after its lease expires or when its holder has
exited on this host.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from opentelemetry.trace import Tracer

from agrag.common.data_models.cutover_job import CutoverJobState
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.data_models.vector_record import VectorWork
from agrag.cypher.cutover_job_read import find_incomplete_jobs_query
from agrag.cypher.cutover_job_write import (
    claim_commit_query,
    claim_job_query,
    claim_pending_job_query,
    finish_cleaning_query,
    start_cleaning_query,
)
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.ingestion._cutover import (
    _renew_periodically,
    apply_commit_steps,
    expire_dead_local_lease,
    lease_expiry_millis,
    lease_holder_parameters,
    parse_commit_plan,
    release_abandoned_leases,
)
from agrag.ingestion._pending_rows import rollback_job_rows
from agrag.ingestion.match_blocks import acquire_match_write_lock
from agrag.ingestion.settings import CutoverJobSettings
from agrag.ingestion.vector_sync import VectorSync
from agrag.observability import get_tracer, record_swallowed_exception


async def resume_incomplete_jobs(
    graph_store: GraphStore,
    *,
    roll_forward: Callable[
        [list[UUID], list[UUID], list[UUID], VectorWork], Awaitable[list[StageFailure]]
    ]
    | None = None,
    lease_ttl_seconds: int | None = None,
    tracer: Tracer | None = None,
    vector_sync: VectorSync | None = None,
    after_cleanup: Callable[[str], Awaitable[None]] | None = None,
) -> list[str]:
    """Recover every incomplete Cutover Job found in the graph.

    Args:
        graph_store: The store just connected and provisioned.
        roll_forward: Runs one rolled-forward job's cleanup. It receives the
            job's affected-entity snapshot, component seed ids, created
            entities and recorded vector work. An exception or a returned
            failure leaves the job in ``cleaning`` for a later open. None
            rolls forward only jobs that recorded no cleanup work, because a
            job with work left cannot finish without it.
        lease_ttl_seconds: Lease duration for a resume claimant. None reads
            ``CutoverJobSettings`` when the function runs.
        tracer: Opens this pass's span.
        vector_sync: Removes rolled-back vectors and retries committed work.
        after_cleanup: Completes graph-level work before a recovered job is
            marked done. A failure leaves the job in cleaning for a later open.

    Returns:
        The recovered job ids, in the order handled. Each was either
        rolled back (deleted with its writes) or rolled forward (its
        cleanup finished and the job marked done). A job skipped because a
        live lease still holds it, or claimed by a concurrent open, is not
        reported.
    """
    if lease_ttl_seconds is None:
        lease_ttl_seconds = CutoverJobSettings().lease_ttl_seconds

    resolved_tracer = get_tracer(tracer)
    with resolved_tracer.start_as_current_span(
        "agrag.ingestion.resume_incomplete_jobs"
    ) as span:
        try:
            await release_abandoned_leases(graph_store)
            job_rows = await graph_store.execute_read(find_incomplete_jobs_query())
        except Exception as exc:  # noqa: BLE001
            # A graph that predates this feature, or a store whose read
            # failed, must not break opening the graph.
            record_swallowed_exception(exc)
            return []
        handled: list[str] = []
        for row in job_rows:
            if not isinstance(row, dict) or row.get("id") is None:
                continue
            try:
                if await expire_dead_local_lease(graph_store, row):
                    row["lease_expired"] = True
            except Exception as exc:  # noqa: BLE001
                record_swallowed_exception(exc)
                continue
            job_id = str(row["id"])
            state = str(row.get("state") or "")
            if state in (
                CutoverJobState.PENDING,
                CutoverJobState.ROLLING_BACK,
            ):
                if await _recover_unfinished(
                    graph_store,
                    row,
                    roll_forward=roll_forward,
                    lease_ttl_seconds=lease_ttl_seconds,
                    vector_sync=vector_sync,
                    after_cleanup=after_cleanup,
                ):
                    handled.append(job_id)
                continue
            if row.get("lease_token") is None:
                continue
            if not row.get("lease_expired"):
                continue
            if await _roll_forward(
                graph_store,
                job_id=job_id,
                affected_entity_ids=_uuid_list(row, "affected_entity_ids"),
                component_seed_ids=_uuid_list(row, "component_seed_ids"),
                created_entity_ids=_uuid_list(row, "created_entity_ids"),
                vector_work=_vector_work(row.get("commit_plan")),
                roll_forward=roll_forward,
                lease_token=str(row["lease_token"]),
                lease_ttl_seconds=lease_ttl_seconds,
                after_cleanup=after_cleanup,
            ):
                handled.append(job_id)
        span.set_attribute("agrag.jobs_handled", len(handled))
        return handled


async def _recover_unfinished(
    graph_store: GraphStore,
    row: dict[str, Any],
    *,
    roll_forward: Callable[
        [list[UUID], list[UUID], list[UUID], VectorWork], Awaitable[list[StageFailure]]
    ]
    | None,
    lease_ttl_seconds: int,
    vector_sync: VectorSync | None,
    after_cleanup: Callable[[str], Awaitable[None]] | None,
) -> bool:
    """Recover one pending or rolling-back job: roll it back, or finish its commit.

    Returns:
        Whether recovery completed for this job.
    """
    if row.get("lease_token") is None:
        return False
    job_id = str(row["id"])
    expected_lease_token = str(row["lease_token"])
    if row.get("commit_started") and row.get("state") == CutoverJobState.PENDING:
        if not row.get("lease_expired"):
            return False
        return await _finish_commit(
            graph_store,
            job_id=job_id,
            affected_entity_ids=_uuid_list(row, "affected_entity_ids"),
            component_seed_ids=_uuid_list(row, "component_seed_ids"),
            created_entity_ids=_uuid_list(row, "created_entity_ids"),
            roll_forward=roll_forward,
            expected_lease_token=expected_lease_token,
            lease_ttl_seconds=lease_ttl_seconds,
            commit_plan=row.get("commit_plan"),
            docs_applied=bool(row.get("commit_docs_applied")),
            replayed=int(row.get("commit_replayed") or 0),
            after_cleanup=after_cleanup,
        )
    return await _roll_back(
        graph_store,
        job_id=job_id,
        expected_lease_token=expected_lease_token,
        lease_ttl_seconds=lease_ttl_seconds,
        vector_sync=vector_sync,
    )


def _uuid_list(row: dict[str, Any], key: str) -> list[UUID]:
    """Return one id list recorded on a job row.

    Args:
        row: The job row from ``find_incomplete_jobs_query``.
        key: The column holding the list of string ids.

    Returns:
        The list's ids, skipping any entry that is not a UUID. A missing or
        malformed column gives an empty list.
    """
    raw = row.get(key) or []
    if not isinstance(raw, list):
        return []
    ids: list[UUID] = []
    for value in raw:
        try:
            ids.append(UUID(str(value)))
        except ValueError:
            continue
    return ids


def _vector_work(raw: object) -> VectorWork:
    """Read durable vector work from a job's commit plan, if present."""
    if raw is None:
        return VectorWork()
    if not isinstance(raw, str):
        raise ValueError("The stored commit plan must be a JSON string")
    plan = parse_commit_plan(raw)
    return VectorWork(targets=plan.vector_targets, deletes=plan.vector_deletes)


async def _roll_back(
    graph_store: GraphStore,
    *,
    job_id: str,
    expected_lease_token: str,
    lease_ttl_seconds: int,
    vector_sync: VectorSync | None,
) -> bool:
    """Claim and delete one abandoned pending job's writes and job node.

    The claim rechecks the snapshot's lease token and expiry under the job
    lock before any deletion starts. A job that renewed after the initial
    scan therefore remains untouched.

    Returns:
        Whether recovery completed deletion while its claim remained valid.
    """
    try:
        job_uuid = UUID(job_id)
    except ValueError:
        return False
    token = str(uuid4())
    try:
        claimed = await graph_store.execute_write(
            claim_pending_job_query(),
            {
                "job_id": job_id,
                "expected_lease_token": expected_lease_token,
                "lease_token": token,
                **lease_holder_parameters(),
                "lease_expires_at": lease_expiry_millis(
                    datetime.now(UTC) + timedelta(seconds=lease_ttl_seconds)
                ),
            },
        )
    except Exception as exc:  # noqa: BLE001
        record_swallowed_exception(exc)
        return False
    if not claimed:
        return False
    try:
        rolled_back = await rollback_job_rows(
            graph_store,
            job_id=job_uuid,
            token=UUID(token),
            vector_sync=vector_sync,
        )
    except Exception as exc:  # noqa: BLE001
        record_swallowed_exception(exc)
        return False
    return rolled_back


async def _finish_commit(
    graph_store: GraphStore,
    *,
    job_id: str,
    affected_entity_ids: list[UUID],
    component_seed_ids: list[UUID],
    created_entity_ids: list[UUID],
    roll_forward: Callable[
        [list[UUID], list[UUID], list[UUID], VectorWork], Awaitable[list[StageFailure]]
    ]
    | None,
    expected_lease_token: str,
    lease_ttl_seconds: int,
    commit_plan: str | None,
    docs_applied: bool,
    replayed: int,
    after_cleanup: Callable[[str], Awaitable[None]] | None,
) -> bool:
    """Finish the commit of a job whose worker died part way through it.

    On a backend without multi-statement transactions the commit's statements
    are applied one by one, so the job can be left with some of them done. The
    job marks the start of its commit first, and every statement after the mark
    is safe to repeat. The job also stores the document writes of the commit,
    including its deferred writes. Recovery repeats those that had not all
    finished in the commit's order: the retraction of replaced evidence, the
    replay of the deferred writes, the fold of the new relations, and the
    closing document writes. The replay records how many of its steps ran and
    recovery continues after them, so a write that accumulates, such as a merge
    count, is not applied twice. A crash between one step and its record can
    repeat that one step. Recovery then clears the pending tags, flips to committed
    and runs the usual cleanup over the component seeds and created entities
    that the job row recorded when the commit started.

    Returns:
        Whether this open finished the commit and the cleanup.
    """
    try:
        job_uuid = UUID(job_id)
    except ValueError:
        return False
    token = str(uuid4())
    try:
        plan = parse_commit_plan(commit_plan) if commit_plan else None
        vector_work = (
            VectorWork()
            if plan is None
            else VectorWork(
                targets=plan.vector_targets,
                deletes=plan.vector_deletes,
            )
        )

        async def claim(txn: GraphStoreTransaction) -> bool:
            await acquire_match_write_lock(txn)
            rows = await txn.execute_write(
                claim_commit_query(),
                {
                    "job_id": job_id,
                    "expected_lease_token": expected_lease_token,
                    "lease_token": token,
                    **lease_holder_parameters(),
                    "lease_expires_at": lease_expiry_millis(
                        datetime.now(UTC) + timedelta(seconds=lease_ttl_seconds)
                    ),
                },
            )
            return bool(rows)

        if not await graph_store.run_in_transaction(claim):
            return False

        async def finish(txn: GraphStoreTransaction) -> None:
            await acquire_match_write_lock(txn)
            await apply_commit_steps(
                txn,
                plan=plan,
                job_id=job_uuid,
                token=UUID(token),
                skip=replayed,
                docs_applied=docs_applied,
                component_seed_ids=component_seed_ids,
                created_entity_ids=created_entity_ids,
            )

        await graph_store.run_in_transaction(finish)
        started = await graph_store.execute_write(
            start_cleaning_query(), {"job_id": job_id, "lease_token": token}
        )
    except Exception as exc:  # noqa: BLE001
        record_swallowed_exception(exc)
        return False
    if not started:
        return False
    return await _cleanup_with_renewal(
        graph_store,
        job_id=job_id,
        affected_entity_ids=affected_entity_ids,
        component_seed_ids=component_seed_ids,
        created_entity_ids=created_entity_ids,
        vector_work=vector_work,
        roll_forward=roll_forward,
        after_cleanup=after_cleanup,
        token=token,
        lease_ttl_seconds=lease_ttl_seconds,
    )


async def _roll_forward(
    graph_store: GraphStore,
    *,
    job_id: str,
    affected_entity_ids: list[UUID],
    component_seed_ids: list[UUID],
    created_entity_ids: list[UUID],
    vector_work: VectorWork,
    roll_forward: Callable[
        [list[UUID], list[UUID], list[UUID], VectorWork], Awaitable[list[StageFailure]]
    ]
    | None,
    lease_token: str,
    lease_ttl_seconds: int,
    after_cleanup: Callable[[str], Awaitable[None]] | None,
) -> bool:
    """Finish one committed-or-cleaning job's remaining cleanup work.

    The commit cleared the job's pending tags atomically, so what is left
    is the cleanup phase the crashed worker never reached: the same cleanup a
    live call runs over the job's recorded snapshot, component seeds and
    created entities, and the terminal ``done`` flip. Both are idempotent, so
    a resume that dies part way through simply re-runs them on the next open.

    A cleanup that raises or returns failures leaves the job in ``cleaning``
    — terminal only once its cleanup actually completed — so a later open
    retries it.

    Returns:
        Whether this open completed cleanup and marked the job done.
    """
    token = str(uuid4())
    expires_at = datetime.now(UTC) + timedelta(seconds=lease_ttl_seconds)
    try:
        claimed = await graph_store.execute_write(
            claim_job_query(),
            {
                "job_id": job_id,
                "expected_lease_token": lease_token,
                "lease_token": token,
                **lease_holder_parameters(),
                "lease_expires_at": lease_expiry_millis(expires_at),
            },
        )
    except Exception as exc:  # noqa: BLE001
        record_swallowed_exception(exc)
        return False
    if not claimed:
        return False
    return await _cleanup_with_renewal(
        graph_store,
        job_id=job_id,
        affected_entity_ids=affected_entity_ids,
        component_seed_ids=component_seed_ids,
        created_entity_ids=created_entity_ids,
        vector_work=vector_work,
        roll_forward=roll_forward,
        after_cleanup=after_cleanup,
        token=token,
        lease_ttl_seconds=lease_ttl_seconds,
    )


async def _cleanup_with_renewal(
    graph_store: GraphStore,
    *,
    job_id: str,
    affected_entity_ids: list[UUID],
    component_seed_ids: list[UUID],
    created_entity_ids: list[UUID],
    vector_work: VectorWork,
    roll_forward: Callable[
        [list[UUID], list[UUID], list[UUID], VectorWork], Awaitable[list[StageFailure]]
    ]
    | None,
    token: str,
    lease_ttl_seconds: int,
    after_cleanup: Callable[[str], Awaitable[None]] | None,
) -> bool:
    """Run a claimed job's cleanup while a task keeps its lease renewed.

    Returns:
        Whether the cleanup completed and the job was marked done.
    """
    try:
        job_uuid = UUID(job_id)
    except ValueError:
        return False
    stop_renewal = asyncio.Event()
    renewal_stopped = asyncio.Event()
    renewal = asyncio.create_task(
        _renew_periodically(
            graph_store=graph_store,
            job_id=job_uuid,
            token=UUID(token),
            ttl_seconds=lease_ttl_seconds,
            stop_event=stop_renewal,
            stopped_event=renewal_stopped,
        )
    )
    cleanup = asyncio.create_task(
        _finish_roll_forward(
            graph_store=graph_store,
            job_id=job_id,
            affected_entity_ids=affected_entity_ids,
            component_seed_ids=component_seed_ids,
            created_entity_ids=created_entity_ids,
            vector_work=vector_work,
            roll_forward=roll_forward,
            lease_token=token,
            stop_renewal=stop_renewal,
            renewal_stopped=renewal_stopped,
            after_cleanup=after_cleanup,
        )
    )
    try:
        done, _ = await asyncio.wait(
            (cleanup, renewal), return_when=asyncio.FIRST_COMPLETED
        )
        if cleanup in done:
            return await cleanup
        if stop_renewal.is_set():
            return await cleanup
        cleanup.cancel()
        await asyncio.gather(cleanup, renewal, return_exceptions=True)
        return False
    finally:
        if not cleanup.done():
            cleanup.cancel()
        if not renewal.done():
            renewal.cancel()
        await asyncio.gather(cleanup, renewal, return_exceptions=True)


async def _finish_roll_forward(
    *,
    graph_store: GraphStore,
    job_id: str,
    affected_entity_ids: list[UUID],
    component_seed_ids: list[UUID],
    created_entity_ids: list[UUID],
    vector_work: VectorWork,
    roll_forward: Callable[
        [list[UUID], list[UUID], list[UUID], VectorWork], Awaitable[list[StageFailure]]
    ]
    | None,
    lease_token: str,
    stop_renewal: asyncio.Event,
    renewal_stopped: asyncio.Event,
    after_cleanup: Callable[[str], Awaitable[None]] | None,
) -> bool:
    """Complete cleanup and mark one recovery claim done."""
    has_work = bool(
        affected_entity_ids
        or component_seed_ids
        or created_entity_ids
        or vector_work.targets
        or vector_work.deletes
    )
    if roll_forward is None and has_work:
        return False
    if roll_forward is not None and has_work:
        try:
            failures = await roll_forward(
                affected_entity_ids,
                component_seed_ids,
                created_entity_ids,
                vector_work,
            )
        except Exception as exc:  # noqa: BLE001
            record_swallowed_exception(exc)
            return False
        # A recorded failure keeps the job in cleaning so a later open retries it.
        if failures:
            return False
    if after_cleanup is not None:
        try:
            await after_cleanup(job_id)
        except Exception as exc:  # noqa: BLE001
            record_swallowed_exception(exc)
            return False
    stop_renewal.set()
    await renewal_stopped.wait()
    try:
        finished = await graph_store.execute_write(
            finish_cleaning_query(), {"job_id": job_id, "lease_token": lease_token}
        )
    except Exception as exc:  # noqa: BLE001
        record_swallowed_exception(exc)
        return False
    return bool(finished)
