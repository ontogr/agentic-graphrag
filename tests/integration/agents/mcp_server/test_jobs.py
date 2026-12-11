"""Integration tests for MCP job status, cancellation and lease handling."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import anyio
import pytest
from mcp import Client

from agrag.common.data_models.mcp_job import McpJob, McpJobState
from agrag.cypher.cutover_job_write import acquire_lease_query
from agrag.cypher.mcp_jobs import (
    MCP_GRAPH_SCOPE_KEY,
    mcp_job_get_query,
    mcp_job_renew_lease_query,
    mcp_job_upsert_query,
)
from agrag.ingestion._cutover import lease_expiry_millis
from agrag.mcp_server.jobs import JobManager
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_INSERT_JOB = (
    "CREATE (job:McpJob {job_id: $id, kind: 'add_document', "
    "document_keys: $document_keys, state: $state, progress: 'working', "
    "cancellation_requested: false, lease_expires_at_ms: $lease_expires_at})"
)
_FAR_FUTURE_MILLIS = 9_999_999_999_999


def _settings(scope: str = "*") -> McpServerSettings:
    """Return settings that see the given document scope and nothing else."""
    return McpServerSettings(_env_file=None, scope_document_keys=scope)


async def _insert_job(
    evidence_env: EvidenceEnv, job_id: str, document_keys: list[str]
) -> None:
    """Store a running job that names the given documents."""
    await evidence_env.store.execute_write(
        _INSERT_JOB,
        {
            "id": job_id,
            "document_keys": json.dumps(document_keys),
            "state": "running",
            "lease_expires_at": _FAR_FUTURE_MILLIS,
        },
    )


class TestJobLeases:
    """MCP jobs recover stale leases and keep live leases current."""

    async def test_expired_lock_is_recovered_before_the_next_job(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A crash leaves an expired lock that a later job can take over."""
        store = evidence_env.store
        dead_token = uuid4().hex
        await store.execute_write(
            "MERGE (lock:CutoverJob {document_key: $scope_key}) "
            "ON CREATE SET lock.id = $id, lock.state = 'pending', "
            "lock.verb = $verb, lock.lease_token = $token, "
            "lock.lease_expires_at_ms = $expired, lock.affected_entity_ids = [], "
            "lock.created_at = $created",
            {
                "scope_key": MCP_GRAPH_SCOPE_KEY,
                "id": str(uuid4()),
                "verb": "mcp_job",
                "token": dead_token,
                "expired": lease_expiry_millis(
                    datetime.now(UTC) - timedelta(seconds=120)
                ),
                "created": datetime.now(UTC).isoformat(),
            },
        )
        jobs = JobManager(store)
        entered = asyncio.Event()

        async def operation(handle: object) -> dict[str, bool]:
            entered.set()
            return {"ok": True}

        async with anyio.create_task_group() as group:
            jobs.task_group = group
            started = await jobs.start("probe", operation, document_keys=["*"])
            await asyncio.wait_for(entered.wait(), timeout=10)

        lock = await store.execute_read(
            "MATCH (lock:CutoverJob {document_key: $scope_key}) "
            "RETURN lock.id AS id, lock.lease_token AS token",
            {"scope_key": MCP_GRAPH_SCOPE_KEY},
        )

        assert started.state is McpJobState.PENDING
        assert lock[0]["id"] == started.job_id
        assert lock[0]["token"] != dead_token

    async def test_renewal_extends_the_job_lease_with_the_lock(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Renewing the shared lock also extends the job's own deadline."""
        store = evidence_env.store
        job_id = str(uuid4())
        token = uuid4().hex
        initial = lease_expiry_millis(datetime.now(UTC) + timedelta(seconds=60))
        renewed = lease_expiry_millis(datetime.now(UTC) + timedelta(seconds=300))
        await store.execute_write(
            acquire_lease_query(),
            {
                "job_id": job_id,
                "document_key": MCP_GRAPH_SCOPE_KEY,
                "verb": "mcp_job",
                "lease_token": token,
                "lease_expires_at": initial,
                "affected_entity_ids": [],
                "created_at": datetime.now(UTC).isoformat(),
            },
        )
        await store.execute_write(
            mcp_job_upsert_query(),
            {
                "id": job_id,
                "kind": "probe",
                "document_keys": json.dumps(["*"]),
                "state": McpJobState.RUNNING.value,
                "lease_expires_at": initial,
                "created_at": datetime.now(UTC).isoformat(),
            },
        )
        await store.execute_write(
            mcp_job_renew_lease_query(),
            {
                "scope_key": MCP_GRAPH_SCOPE_KEY,
                "lease_token": token,
                "id": job_id,
                "lease_expires_at": renewed,
            },
        )
        rows = await store.execute_read(mcp_job_get_query(), {"id": job_id})
        assert rows[0]["lease_expires_at_ms"] == renewed

    async def test_lost_lease_stops_the_running_write_and_fails_the_job(
        self, evidence_env: EvidenceEnv, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A renewal that finds the lease taken cancels the write and fails the job."""
        monkeypatch.setattr("agrag.mcp_server.jobs._RENEW_INTERVAL_SECONDS", 0.05)
        store = evidence_env.store
        jobs = JobManager(store)
        writing = asyncio.Event()
        settings = _settings()

        async def operation(handle: object) -> dict[str, bool]:
            writing.set()
            for _ in range(500):
                await asyncio.sleep(0.01)
            return {"ok": True}

        async def wait_for_outcome(job_id: str) -> McpJob:
            while True:
                job = await jobs.get(job_id, settings)
                if job is not None and job.state not in {
                    McpJobState.PENDING,
                    McpJobState.RUNNING,
                }:
                    return job
                await asyncio.sleep(0.05)

        async with anyio.create_task_group() as group:
            jobs.task_group = group
            started = await jobs.start("probe", operation, document_keys=["*"])
            await asyncio.wait_for(writing.wait(), timeout=10)
            await store.execute_write(
                "MATCH (lock:CutoverJob {document_key: $scope_key}) "
                "SET lock.lease_token = $token",
                {"scope_key": MCP_GRAPH_SCOPE_KEY, "token": uuid4().hex},
            )
            outcome = await asyncio.wait_for(
                wait_for_outcome(started.job_id), timeout=10
            )

        assert outcome.state is McpJobState.FAILED
        assert outcome.error is not None
        assert "lease" in outcome.error


class TestJobScope:
    """A session reads only the jobs whose documents are inside its scope."""

    async def test_job_outside_the_session_scope_is_reported_missing(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A job that names another session's document is not found."""
        job_id = str(uuid4())
        await _insert_job(evidence_env, job_id, ["doc-b"])
        jobs = JobManager(evidence_env.store)

        visible = await jobs.get(job_id, _settings("doc-b"))
        hidden = await jobs.get(job_id, _settings("doc-a"))

        assert visible is not None
        assert visible.document_keys == ["doc-b"]
        assert hidden is None

    async def test_graph_wide_job_needs_a_graph_wide_session(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A job that names every document is hidden from a narrower session."""
        job_id = str(uuid4())
        await _insert_job(evidence_env, job_id, ["*"])
        jobs = JobManager(evidence_env.store)

        assert await jobs.get(job_id, _settings("doc-a")) is None
        assert await jobs.get(job_id, _settings("*")) is not None


class TestMcpJobTools:
    """Job tools expose durable state and ask a running job to stop."""

    async def test_get_job_reads_a_job_in_the_server_scope(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Read progress and state of a job owned by this server."""
        job_id = str(uuid4())
        await _insert_job(evidence_env, job_id, ["*"])
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), _settings())
        async with Client(server) as client:
            found = await client.call_tool("agrag_get_job", {"job_id": job_id})
            missing = await client.call_tool("agrag_get_job", {"job_id": str(uuid4())})

        assert found.structured_content["state"] == "running"
        assert found.structured_content["progress"] == "working"
        assert missing.is_error is True

    async def test_cancel_job_flags_only_jobs_in_scope(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Cancellation is visible on the job and refused outside its scope."""
        job_id = str(uuid4())
        other_id = str(uuid4())
        await _insert_job(evidence_env, job_id, ["doc-a"])
        await _insert_job(evidence_env, other_id, ["doc-b"])
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), _settings("doc-a")
        )
        async with Client(server) as client:
            cancelled = await client.call_tool("agrag_cancel_job", {"job_id": job_id})
            refused = await client.call_tool("agrag_cancel_job", {"job_id": other_id})
            found = await client.call_tool("agrag_get_job", {"job_id": job_id})
            hidden = await client.call_tool("agrag_get_job", {"job_id": other_id})

        assert cancelled.structured_content["cancellation_requested"] is True
        assert refused.structured_content["cancellation_requested"] is False
        assert found.structured_content["cancellation_requested"] is True
        assert hidden.is_error is True

    async def test_read_only_server_refuses_cancellation(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A read-only server keeps the tool listed but refuses the call."""
        job_id = str(uuid4())
        await _insert_job(evidence_env, job_id, ["*"])
        settings = McpServerSettings(_env_file=None, read_only=True)
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            listing = await client.list_tools()
            cancelled = await client.call_tool("agrag_cancel_job", {"job_id": job_id})

        assert "agrag_cancel_job" in {tool.name for tool in listing.tools}
        assert cancelled.is_error is True


class TestJobResults:
    """Finished jobs keep the result their operation returned."""

    async def test_finished_job_returns_its_dict_result(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A dict result is stored with the job and read back unchanged."""
        jobs = JobManager(evidence_env.store)

        async def operation(handle: object) -> dict[str, object]:
            return {"document_key": "doc-1", "no_op": False}

        async with anyio.create_task_group() as group:
            jobs.task_group = group
            started = await jobs.start("probe", operation, document_keys=["*"])

        finished = await jobs.get(started.job_id, _settings())

        assert finished is not None
        assert finished.state is McpJobState.DONE
        assert finished.result == {"document_key": "doc-1", "no_op": False}
