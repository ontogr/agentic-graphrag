"""Drive graph write tools through the in-memory MCP client.

Writes run as background jobs. These helpers start a job and read it with
get_job until it reaches a terminal state.
"""

from typing import Any

from mcp import Client
from mcp.types import CallToolResult, TextContent

from agrag.graphdb.base import GraphStore
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    NoEntityExtractor,
)


TERMINAL_STATES = frozenset({"done", "failed", "cancelled", "interrupted"})


def graph_server(store: GraphStore, **overrides: Any) -> Any:
    """Build a writable server over the store, with the test embedder and extractor.

    Args:
        store: The store the server reads and writes.
        **overrides: Settings that replace the writable defaults.
    """
    settings = McpServerSettings(**{"read_only": False, **overrides})
    return build_server(
        store, BagOfWordsEmbedder(), settings, extractor=NoEntityExtractor()
    )


def text_of(result: CallToolResult) -> str:
    """Join the text blocks of a tool result."""
    return " ".join(
        block.text for block in result.content if isinstance(block, TextContent)
    )


async def finish_job(client: Client, job_id: str) -> dict[str, Any]:
    """Wait for a job to reach a terminal state and return it."""
    while True:
        job = await client.call_tool("get_job", {"job_id": job_id, "wait_seconds": 20})
        assert job.is_error is False, text_of(job)
        if job.structured_content["state"] in TERMINAL_STATES:
            return job.structured_content


async def run_job(
    client: Client, tool: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Start a background job through a tool and wait for it to finish."""
    started = await client.call_tool(tool, arguments)
    assert started.is_error is False, text_of(started)
    return await finish_job(client, started.structured_content["id"])
