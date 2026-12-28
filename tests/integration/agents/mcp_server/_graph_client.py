"""Drive graph write tools through the in-memory MCP client.

Writes run as background jobs. These helpers start a job and read it with
get_job until it reaches a terminal state.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from mcp import Client
from mcp.types import CallToolResult

from agrag.common.data_models.evidence import EvidenceSearchMode
from agrag.evidence import search_evidence
from agrag.graphdb.base import GraphStore
from agrag.ingestion.extract import Extractor
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
)


TERMINAL_STATES = frozenset({"done", "failed", "cancelled", "interrupted"})


def graph_server(
    store: GraphStore, *, extractor: Extractor | None = None, **overrides: Any
) -> Any:
    """Build a writable server with the test embedder.

    Args:
        store: The store the server reads and writes.
        extractor: Optional test extractor for local extraction modes.
        **overrides: Settings that replace the writable defaults.
    """
    settings = McpServerSettings(**{"read_only": False, **overrides})
    return build_server(store, BagOfWordsEmbedder(), settings, extractor=extractor)


def text_of(result: CallToolResult) -> str:
    """Join the text blocks of a tool result."""
    return " ".join(str(getattr(block, "text", "")) for block in result.content)


async def finish_job(client: Client, job_id: str) -> dict[str, Any]:
    """Wait for a job to reach a terminal state and return it."""
    while True:
        job = await client.call_tool(
            "agrag_get_job", {"job_id": job_id, "wait_seconds": 20}
        )
        assert job.is_error is False, text_of(job)
        if job.structured_content["state"] in TERMINAL_STATES:
            return job.structured_content


async def run_job(
    client: Client, tool: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Start a background job through a tool and wait for it to finish."""
    started = await client.call_tool(tool, arguments)
    assert started.is_error is False, text_of(started)
    return await finish_job(client, started.structured_content["job_id"])


async def lexical_hits(
    store: GraphStore,
    query: str,
    *keys: str,
    search: Callable[..., Awaitable[Any]] = search_evidence,
) -> list[Any]:
    """Run a lexical search over the named documents and return the hits.

    Args:
        store: The store the search reads.
        query: The words to match.
        *keys: Document keys in the search scope.
        search: ``search_evidence`` for passages, or ``entity_search`` for entities.

    Returns:
        The hits of the search result, best first.
    """
    result = await search(
        store,
        BagOfWordsEmbedder(),
        query,
        mode=EvidenceSearchMode.LEXICAL,
        scope=frozenset(keys),
    )
    return result.hits
