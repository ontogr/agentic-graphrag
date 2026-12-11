"""Long-running MCP operations backed by one graph-scope write lease."""

import asyncio
import json
import logging
import secrets
from collections.abc import Awaitable, Callable, Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Annotated, Any
from uuid import uuid4

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import BaseModel, Field

from agrag.common.data_models.mcp_job import McpJob, McpJobReply, McpJobState
from agrag.common.data_models.mcp_waiting_work import (
    McpAddSnapshot,
    McpFileSnapshot,
    McpSchemaAddition,
    McpWaitingWork,
)
from agrag.common.data_models.owner_readiness import OwnerReadiness, OwnerReadinessState
from agrag.cypher.cutover_job_write import acquire_lease_query, steal_terminal_job_query
from agrag.cypher.mcp_jobs import (
    MCP_GRAPH_SCOPE_KEY,
    mcp_job_cancel_query,
    mcp_job_fail_lost_lease_query,
    mcp_job_fail_waiting_query,
    mcp_job_finish_query,
    mcp_job_first_waiting_query,
    mcp_job_get_query,
    mcp_job_mark_expired_query,
    mcp_job_progress_query,
    mcp_job_promote_query,
    mcp_job_release_lease_query,
    mcp_job_renew_lease_query,
    mcp_job_steal_expired_lease_query,
    mcp_job_upsert_query,
    mcp_job_waiting_document_query,
    mcp_job_waiting_summary_query,
)
from agrag.evidence.run_status import run_statuses
from agrag.graphdb.base import GraphStore
from agrag.ingestion._cutover import lease_expiry_millis
from agrag.mcp_server.results import bounded_value
from agrag.mcp_server.sessions import SessionRegistry
from agrag.mcp_server.settings import McpServerSettings


_LOGGER = logging.getLogger(__name__)
_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_WRITE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_TERMINAL_STATES = frozenset(
    {
        McpJobState.DONE,
        McpJobState.FAILED,
        McpJobState.CANCELLED,
        McpJobState.INTERRUPTED,
    }
)
_LEASE_TTL_SECONDS = 60
_RENEW_INTERVAL_SECONDS = 15
_FINISHED_LEASE_STATUSES = frozenset({"done", "rolled_back"})
_MAX_WAITING_DOCUMENT_BYTES = 1_000_000
_MAX_JOB_WAIT_SECONDS = 20
_MAX_WAITING_TOTAL_BYTES = 5_000_000


class JobCancellation(BaseModel):
    """The outcome of one job cancellation request.

    Attributes:
        job_id: The id of the job named in the request.
        cancellation_requested: True when the call changed the job, either by
            cancelling waiting work or by asking a pending or running job to
            stop. False when the job is not visible in the session's scope or
            has already reached a final state, so nothing was changed.
    """

    job_id: str
    cancellation_requested: bool


class JobCancelledError(Exception):
    """Raised at a safe point when a job's cancellation was requested."""


@dataclass(frozen=True)
class _Lease:
    """The graph-scope lease held by one running job."""

    job_id: str
    token: str


class JobHandle:
    """The interface an operation uses to report progress and check cancellation."""

    def __init__(self, manager: "JobManager", job_id: str, lease: _Lease) -> None:
        """Bind a handle to one job and its lease."""
        self._manager = manager
        self._job_id = job_id
        self._lease = lease

    @property
    def job_id(self) -> str:
        """Return the id reported to the client."""
        return self._job_id

    @property
    def lease_token(self) -> str:
        """Return the fencing token for the job's graph-scope lease."""
        return self._lease.token

    async def progress(self, text: str) -> None:
        """Record progress, refusing to continue once cancellation is asked for."""
        if await self.cancelled():
            raise JobCancelledError
        await self._manager.store.execute_write(
            mcp_job_progress_query(), {"id": self._job_id, "progress": text[:500]}
        )

    async def cancelled(self) -> bool:
        """Read whether the job's owner asked for cancellation."""
        job = await self._manager.read(self._job_id)
        return job is None or job.cancellation_requested


class JobManager:
    """Start, read and cancel durable MCP jobs for one graph owner process."""

    def __init__(
        self, store: GraphStore, *, readiness: OwnerReadiness | None = None
    ) -> None:
        """Bind the manager to the store that holds the jobs."""
        self.store = store
        self.task_group: Any = None
        self._running = 0
        self._readiness = readiness
        self._queue_lock = asyncio.Lock()
        self._draining = False
        self._mutations = 0
        self._in_job = ContextVar("agrag_running_job", default=False)

    @property
    def running_jobs(self) -> int:
        """Return the number of jobs whose operation is still running."""
        return self._running

    @property
    def draining(self) -> bool:
        """Report whether an upgrade has closed write admission."""
        return self._draining

    @property
    def embedding_state(self) -> OwnerReadinessState:
        """Return the embedding readiness, which is ready when no owner tracks it."""
        if self._readiness is None:
            return OwnerReadinessState.READY
        return self._readiness.state

    @property
    def active_writes(self) -> int:
        """Return the number of admitted write requests and jobs still active."""
        return self._mutations + self._running

    def begin_drain(self) -> None:
        """Refuse new writes and keep already admitted operations running."""
        self._draining = True

    def require_writes(self, *, allow_job: bool = False) -> None:
        """Refuse a new mutation once the owner starts draining."""
        if self._draining and not (allow_job and self._in_job.get()):
            raise ToolError("the graph owner is restarting; retry")

    @contextmanager
    def mutation(self) -> Generator[None]:
        """Count a mutating request until its handler returns."""
        self.require_writes()
        self._mutations += 1
        try:
            yield
        finally:
            self._mutations -= 1

    async def mark_expired(self) -> None:
        """Mark jobs whose lease expired before they finished as interrupted."""
        await self.store.execute_write(mcp_job_mark_expired_query(), {})

    async def has_waiting_jobs(self) -> bool:
        """Return whether the graph holds work that is waiting for the model."""
        rows = await self.store.execute_read(mcp_job_waiting_summary_query(), {})
        return bool(rows and rows[0]["count"])

    async def reject_waiting_document(self, document_key: str) -> None:
        """Refuse another mutation when a waiting job already names the document."""
        rows = await self.store.execute_read(
            mcp_job_waiting_document_query(),
            {"document_keys": json.dumps([document_key])},
        )
        if rows:
            raise ToolError(f"document has waiting job {rows[0]['job_id']}")

    async def fail_waiting(self, error: str) -> None:
        """Fail waiting jobs when embeddings will stay unavailable on this owner."""
        async with self._queue_lock:
            if self.draining:
                return
            await self.store.execute_write(
                mcp_job_fail_waiting_query(), {"error": error}
            )

    async def finish_preparation(
        self,
        resume: Callable[[JobHandle], Awaitable[Any]] | None,
        execute: Callable[[McpWaitingWork, JobHandle], Awaitable[Any]],
    ) -> None:
        """Recover document runs, process waiting jobs in order, then enable tools."""
        readiness = self._readiness
        if readiness is None:
            raise RuntimeError("only the graph owner prepares embeddings")
        if resume is not None:
            job = await self._start("resume_document_runs", resume, ["*"], wait=True)
            if job.state is not McpJobState.DONE:
                raise RuntimeError(job.error or f"document recovery {job.state}")
        while not self.draining:
            async with self._queue_lock:
                rows = await self.store.execute_read(mcp_job_first_waiting_query(), {})
                if not rows:
                    readiness.state = OwnerReadinessState.READY
                    return
            row = rows[0]
            work = McpWaitingWork.model_validate_json(row["waiting_work"])
            operation = work.operation
            keys = (
                work.scope
                if isinstance(operation, McpSchemaAddition)
                else [operation.document_key]
            )
            await self._start(
                operation.kind,
                partial(execute, work),
                keys,
                wait=True,
                waiting_job_id=row["job_id"],
            )

    async def read(self, job_id: str) -> McpJob | None:
        """Read one job without a scope check, for the owner's own job handles."""
        rows = await self.store.execute_read(mcp_job_get_query(), {"id": job_id})
        if not rows:
            return None
        row = dict(rows[0])
        if row["result"] is not None:
            row["result"] = json.loads(row["result"])
        row["document_keys"] = json.loads(row["document_keys"])
        return McpJob.model_validate(row)

    async def reply(self, job: McpJob) -> McpJobReply:
        """Build the tool reply for a job, with its runs in document-key order."""
        keys = sorted(set(job.document_keys))
        runs = await run_statuses(self.store, keys)
        return McpJobReply(
            **job.model_dump(),
            embedding=self.embedding_state,
            runs=[runs[key] for key in keys if key in runs],
        )

    async def get(self, job_id: str, settings: McpServerSettings) -> McpJob | None:
        """Read one job when every document key it names is in the session's scope.

        A job that names a document outside the scope is reported as missing,
        so a session learns nothing about another session's jobs.
        """
        job = await self.read(job_id)
        if job is None:
            return None
        if not all(settings.allows_document(key) for key in job.document_keys):
            return None
        return job

    async def cancel(self, job_id: str, settings: McpServerSettings) -> bool:
        """Cancel waiting work or ask a running job to stop at its next safe point.

        A job the session may not see is left unchanged.
        """
        self.require_writes()
        if await self.get(job_id, settings) is None:
            return False
        rows = await self.store.execute_write(mcp_job_cancel_query(), {"id": job_id})
        return bool(rows)

    async def start(
        self,
        kind: str,
        operation: Callable[[JobHandle], Awaitable[Any]],
        *,
        document_keys: Sequence[str],
        waiting: McpWaitingWork | None = None,
    ) -> McpJob:
        """Claim the write lease, record a job, and run the operation in background.

        Args:
            kind: The operation name shown to clients.
            operation: The work to run in the background.
            document_keys: The documents the job reads or writes. A graph-wide
                job names the scope entries of the session that started it.
            waiting: The durable inputs to save if the model is still preparing.
        """
        self.require_writes()
        if self._readiness is not None:
            async with self._queue_lock:
                self.require_writes()
                if (error := self._readiness.embedding_error) is not None:
                    if waiting is not None and self._readiness.state in {
                        OwnerReadinessState.OPENING_STORE,
                        OwnerReadinessState.MODEL_PREPARING,
                    }:
                        return await self._enqueue(waiting, document_keys)
                    raise ToolError(error)
        return await self._start(kind, operation, document_keys)

    async def _enqueue(
        self, work: McpWaitingWork, document_keys: Sequence[str]
    ) -> McpJob:
        """Persist a waiting job without taking the graph lease."""
        operation = work.operation
        size = 0
        if isinstance(operation, McpAddSnapshot):
            size = len(operation.text.encode("utf-8"))
        elif isinstance(operation, McpFileSnapshot):
            size = len(operation.data)
        if size:
            rows = await self.store.execute_read(mcp_job_waiting_summary_query(), {})
            stored_bytes = rows[0]["bytes"] if rows else 0
            if (
                size > _MAX_WAITING_DOCUMENT_BYTES
                or size + stored_bytes > _MAX_WAITING_TOTAL_BYTES
            ):
                raise ToolError(
                    "the waiting document snapshot limit was exceeded; "
                    "retry when the model is ready"
                )
        job = McpJob(
            job_id=str(uuid4()),
            kind=operation.kind,
            document_keys=sorted(set(document_keys)),
            state=McpJobState.WAITING,
        )
        await self.store.execute_write(
            mcp_job_upsert_query(waiting=True),
            {
                "id": job.job_id,
                "kind": job.kind,
                "document_keys": json.dumps(job.document_keys),
                "state": job.state.value,
                "lease_expires_at": 0,
                "created_at": datetime.now(UTC).isoformat(),
                "waiting_work": work.model_dump_json(),
                "snapshot_bytes": size,
            },
        )
        return job

    async def _start(
        self,
        kind: str,
        operation: Callable[[JobHandle], Awaitable[Any]],
        document_keys: Sequence[str],
        *,
        waiting_job_id: str | None = None,
        wait: bool = False,
    ) -> McpJob:
        """Claim a lease and run a new or waiting job."""
        self.require_writes()
        if self.task_group is None:
            raise ToolError("the server cannot run jobs outside its lifespan")
        self._running += 1
        try:
            lease = await self._claim(waiting_job_id)
        except BaseException:
            self._running -= 1
            raise
        now = datetime.now(UTC)
        expires_at = lease_expiry_millis(now + timedelta(seconds=_LEASE_TTL_SECONDS))
        keys = sorted(set(document_keys))
        try:
            if waiting_job_id is None:
                await self.store.execute_write(
                    mcp_job_upsert_query(),
                    {
                        "id": lease.job_id,
                        "kind": kind,
                        "document_keys": json.dumps(keys),
                        "state": McpJobState.PENDING.value,
                        "lease_expires_at": expires_at,
                        "created_at": now.isoformat(),
                    },
                )
                promoted = True
            else:
                promoted = bool(
                    await self.store.execute_write(
                        mcp_job_promote_query(),
                        {"id": waiting_job_id, "lease_expires_at": expires_at},
                    )
                )
        except BaseException:
            with anyio.CancelScope(shield=True):
                try:
                    await self._release(lease)
                finally:
                    self._running -= 1
            raise
        handle = JobHandle(self, lease.job_id, lease)
        if wait:
            if promoted:
                await self._run(handle, operation, lease)
            else:
                try:
                    await self._release(lease)
                finally:
                    self._running -= 1
            job = await self.read(lease.job_id)
            if job is None:
                raise RuntimeError(f"job {lease.job_id} is missing after dispatch")
            return job
        self.task_group.start_soon(self._run, handle, operation, lease)
        return McpJob(
            job_id=lease.job_id,
            kind=kind,
            document_keys=keys,
            state=McpJobState.PENDING,
            lease_expires_at_ms=expires_at,
        )

    async def _claim(self, job_id: str | None = None) -> _Lease:
        """Atomically claim the single graph-scope lease for a new job."""
        token = secrets.token_urlsafe(24)
        job_id = job_id or str(uuid4())
        now = datetime.now(UTC)
        expires_at = lease_expiry_millis(now + timedelta(seconds=_LEASE_TTL_SECONDS))
        parameters = {
            "job_id": job_id,
            "document_key": MCP_GRAPH_SCOPE_KEY,
            "verb": "mcp_job",
            "lease_token": token,
            "lease_expires_at": expires_at,
            "affected_entity_ids": [],
            "created_at": now.isoformat(),
        }
        rows = await self.store.execute_write(acquire_lease_query(), parameters)
        if rows and rows[0].get("lease_token") == token:
            return _Lease(job_id, token)
        if rows and rows[0].get("status") in _FINISHED_LEASE_STATUSES:
            parameters["expected_lease_token"] = rows[0].get("lease_token")
            stolen = await self.store.execute_write(
                steal_terminal_job_query(), parameters
            )
            if stolen and stolen[0].get("lease_token") == token:
                return _Lease(job_id, token)
        if rows and rows[0].get("lease_expired"):
            parameters["expected_lease_token"] = rows[0].get("lease_token")
            stolen = await self.store.execute_write(
                mcp_job_steal_expired_lease_query(), parameters
            )
            if stolen and stolen[0].get("lease_token") == token:
                return _Lease(job_id, token)
        raise ToolError("a graph write job is already running")

    async def _run(
        self,
        handle: JobHandle,
        operation: Callable[[JobHandle], Awaitable[Any]],
        lease: _Lease,
    ) -> None:
        """Run a job, stop it if its lease is lost, and finalize its outcome.

        Cancelling the operation does not undo a graph write already sent to
        the database. Such a write can still commit after the job is marked
        failed.
        """
        context_token = self._in_job.set(True)
        try:
            operation_task = asyncio.ensure_future(operation(handle))
        finally:
            self._in_job.reset(context_token)
        renewal = asyncio.create_task(self._renew(lease))
        try:
            await asyncio.wait(
                {operation_task, renewal}, return_when=asyncio.FIRST_COMPLETED
            )
            if not operation_task.done():
                operation_task.cancel()
                await asyncio.wait({operation_task})
                _LOGGER.warning("MCP job %s lost its write lease", handle.job_id)
                await self.store.execute_write(
                    mcp_job_fail_lost_lease_query(),
                    {"id": handle.job_id, "error": "lost the write lease"},
                )
                return
            result = operation_task.result()
        except JobCancelledError:
            await self._finish(handle, McpJobState.CANCELLED, None)
        except asyncio.CancelledError:
            operation_task.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.wait({operation_task})
                await self._finish(handle, McpJobState.INTERRUPTED, None)
            raise
        except Exception as error:
            _LOGGER.exception("MCP job %s failed", handle.job_id)
            await self._finish(handle, McpJobState.FAILED, None, str(error)[:500])
        else:
            await self._finish(handle, McpJobState.DONE, result)
        finally:
            renewal.cancel()
            try:
                with anyio.CancelScope(shield=True):
                    await asyncio.wait({renewal})
                    await self._release(lease)
            finally:
                self._running -= 1

    async def _renew(self, lease: _Lease) -> None:
        """Keep the lease alive while the operation is still running."""
        while True:
            await asyncio.sleep(_RENEW_INTERVAL_SECONDS)
            expires_at = lease_expiry_millis(
                datetime.now(UTC) + timedelta(seconds=_LEASE_TTL_SECONDS)
            )
            rows = await self.store.execute_write(
                mcp_job_renew_lease_query(),
                {
                    "scope_key": MCP_GRAPH_SCOPE_KEY,
                    "lease_token": lease.token,
                    "id": lease.job_id,
                    "lease_expires_at": expires_at,
                },
            )
            if not rows:
                return

    async def _finish(
        self,
        handle: JobHandle,
        state: McpJobState,
        result: Any,
        error: str | None = None,
    ) -> None:
        """Finalize a job only while its graph-scope lease still belongs to it."""
        rows = await self.store.execute_write(
            mcp_job_finish_query(),
            {
                "scope_key": MCP_GRAPH_SCOPE_KEY,
                "lease_token": handle.lease_token,
                "id": handle.job_id,
                "state": state.value,
                "result": _result_value(result),
                "error": error,
            },
        )
        if not rows:
            _LOGGER.warning("MCP job %s lost its lease before finishing", handle.job_id)

    async def _release(self, lease: _Lease) -> None:
        """Release the graph-scope lease under its current token."""
        await self.store.execute_write(
            mcp_job_release_lease_query(),
            {"scope_key": MCP_GRAPH_SCOPE_KEY, "lease_token": lease.token},
        )


def _result_value(result: Any) -> str | None:
    """Store the job result as JSON text, since graph properties cannot hold maps."""
    if result is None:
        return None
    if isinstance(result, dict):
        return json.dumps(result)
    return json.dumps({"result": result})


def register_job_tools(
    server: MCPServer, jobs: JobManager, sessions: SessionRegistry
) -> None:
    """Register the job status and cancellation tools.

    Args:
        server: MCP server that receives the tools.
        jobs: The manager that owns this server's jobs.
        sessions: Per-session scope, read-only gate and response limit.
    """

    @server.tool(
        name="agrag_get_job",
        annotations=_READ_ONLY,
        description=(
            "Read a job's state, progress and document runs by id. wait_seconds "
            "holds the call open until the job finishes or the wait expires. The "
            "wait is clamped to at most 20 seconds."
        ),
    )
    async def get_job(
        ctx: Context[Any, Any],
        job_id: Annotated[str, Field(min_length=1, max_length=64)],
        wait_seconds: int = 0,
    ) -> Annotated[CallToolResult, McpJobReply]:
        """Return the current state of one job within this session's scope.

        Args:
            ctx: The request context. Its session supplies the scope.
            job_id: The id of the job.
            wait_seconds: How long to hold the call open for the job to finish.
                Values below 0 wait for nothing, and values above 20 wait 20
                seconds.

        Returns:
            The job with its embedding state and runs, bounded to the response
            limit of the session.

        Raises:
            ToolError: The job does not exist or names a document outside the
                session's scope.
        """
        settings = sessions.state(ctx).settings
        job = await jobs.get(job_id, settings)
        wait = min(max(wait_seconds, 0), _MAX_JOB_WAIT_SECONDS)
        deadline = asyncio.get_running_loop().time() + wait
        while job is not None and job.state not in _TERMINAL_STATES:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(0.5, remaining))
            job = await jobs.get(job_id, settings)
        if job is None:
            raise ToolError("job not found")
        return bounded_value(settings.max_response_chars, await jobs.reply(job))

    @server.tool(
        name="agrag_cancel_job",
        annotations=_WRITE,
        description="Cancel a waiting job or ask a running job to stop safely.",
    )
    async def cancel_job(
        ctx: Context[Any, Any],
        job_id: Annotated[str, Field(min_length=1, max_length=64)],
    ) -> Annotated[CallToolResult, JobCancellation]:
        """Request cancellation for a job within this session's scope.

        Args:
            ctx: The request context. Its session supplies the scope.
            job_id: The id of the job.

        Returns:
            Whether cancellation was requested, bounded to the response limit.

        Raises:
            ToolError: The session is read-only.
        """
        settings = sessions.state(ctx).settings
        if settings.read_only:
            raise ToolError("the server is read-only")
        changed = await jobs.cancel(job_id, settings)
        return bounded_value(
            settings.max_response_chars,
            {"job_id": job_id, "cancellation_requested": changed},
        )
