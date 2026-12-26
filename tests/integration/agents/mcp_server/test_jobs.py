"""Integration tests for MCP job status, cancellation and lease handling."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import anyio
import pytest
from mcp import Client

from agrag.common.data_models.mcp_job import McpJob, McpJobState
from agrag.cypher.mcp_jobs import MCP_GRAPH_SCOPE_KEY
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
        self, evidence_env: EvidenceEnv, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A running job's own deadline moves forward while its lock is renewed."""
        monkeypatch.setattr("agrag.mcp_server.jobs._RENEW_INTERVAL_SECONDS", 0.05)
        jobs = JobManager(evidence_env.store)
        release = asyncio.Event()

        async def operation(handle: object) -> dict[str, bool]:
            await release.wait()
            return {"ok": True}

        async def wait_for_later_deadline(job_id: str, initial: int) -> None:
            while True:
                job = await jobs.get(job_id, _settings())
                if job is not None and job.lease_expires_at_ms > initial:
                    return
                await asyncio.sleep(0.05)

        async with anyio.create_task_group() as group:
            jobs.task_group = group
            started = await jobs.start("probe", operation, document_keys=["*"])
            try:
                await asyncio.wait_for(
                    wait_for_later_deadline(
                        started.job_id, started.lease_expires_at_ms
                    ),
                    timeout=10,
                )
            finally:
                release.set()

    async def test_lost_lease_stops_the_running_write_and_fails_the_job(
        self, evidence_env: EvidenceEnv, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A renewal that finds the lease taken cancels the write and fails the job."""
        monkeypatch.setattr("agrag.mcp_server.jobs._RENEW_INTERVAL_SECONDS", 0.05)
        store = evidence_env.store
        jobs = JobManager(store)
        writing = asyncio.Event()
        settings = _settings()
        finished = asyncio.Event()

        async def operation(handle: object) -> dict[str, bool]:
            writing.set()
            await asyncio.sleep(5)
            finished.set()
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

        assert not finished.is_set()
        assert outcome.state is McpJobState.FAILED
        assert outcome.error is not None
        assert "lease" in outcome.error


class TestJobScope:
    """A session reads only the jobs whose documents are inside its scope."""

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
