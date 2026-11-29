"""Integration tests for MCP job status and cancellation tools."""

from uuid import uuid4

from mcp import Client

from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_INSERT_JOB = (
    "CREATE (job:McpJob {id: $id, kind: 'add_document', owner_scope: $owner_scope, "
    "state: $state, progress: 'working', cancellation_requested: false, "
    "lease_expires_at: $lease_expires_at})"
)


class TestMcpJobTools:
    """Job tools expose durable state and ask a running job to stop."""

    async def test_get_job_reads_a_job_in_the_server_scope(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Read progress and state of a job owned by this server."""
        job_id = str(uuid4())
        await evidence_env.store.execute_write(
            _INSERT_JOB,
            {
                "id": job_id,
                "owner_scope": "*",
                "state": "running",
                "lease_expires_at": 9_999_999_999_999,
            },
        )
        settings = McpServerSettings()
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            found = await client.call_tool("get_job", {"job_id": job_id})
            missing = await client.call_tool("get_job", {"job_id": str(uuid4())})

        assert found.structured_content["state"] == "running"
        assert found.structured_content["progress"] == "working"
        assert missing.is_error is True

    async def test_cancel_job_flags_only_jobs_in_scope(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Cancellation is visible on the job and refused outside its scope."""
        job_id = str(uuid4())
        other_id = str(uuid4())
        for identifier in (job_id, other_id):
            await evidence_env.store.execute_write(
                _INSERT_JOB,
                {
                    "id": identifier,
                    "owner_scope": "*" if identifier == job_id else "other",
                    "state": "running",
                    "lease_expires_at": 9_999_999_999_999,
                },
            )
        settings = McpServerSettings()
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            cancelled = await client.call_tool("cancel_job", {"job_id": job_id})
            refused = await client.call_tool("cancel_job", {"job_id": other_id})
            found = await client.call_tool("get_job", {"job_id": job_id})

        assert cancelled.structured_content["cancellation_requested"] is True
        assert refused.structured_content["cancellation_requested"] is False
        assert found.structured_content["cancellation_requested"] is True

    async def test_read_only_server_refuses_cancellation(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A read-only server keeps the tool listed but refuses the call."""
        job_id = str(uuid4())
        await evidence_env.store.execute_write(
            _INSERT_JOB,
            {
                "id": job_id,
                "owner_scope": "*",
                "state": "running",
                "lease_expires_at": 9_999_999_999_999,
            },
        )
        settings = McpServerSettings(read_only=True)
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            listing = await client.list_tools()
            cancelled = await client.call_tool("cancel_job", {"job_id": job_id})

        assert "cancel_job" in {tool.name for tool in listing.tools}
        assert cancelled.is_error is True
