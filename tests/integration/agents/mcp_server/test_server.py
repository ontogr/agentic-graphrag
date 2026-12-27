"""Integration tests for the MCP server tools over an in-memory client.

The tools run against the authored evidence corpus in the shared Neo4j test
database, with the bag-of-words embedder. Each test writes its own corpus under
unique document keys. The expected results come from the direct evidence
functions and from the authored text, never from the server code.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from typing import Any

import pytest
from mcp import Client

from agrag.common.data_models.theme_search import ThemeResult
from agrag.embedding.base import Embedder
from agrag.graphdb.neo4j import Neo4jGraphStore
from agrag.graphdb.settings import Neo4jSettings
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration.retrieval.evidence._corpus import (
    GOLD_SENTENCE,
    KEEP_TEXT,
    VIBER_TEXT,
    BagOfWordsEmbedder,
    locate,
    make_document,
    span_evidence_id,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_LEXICAL_QUERY = "keep upload activity database"
_COUNT_QUERY = (
    "MATCH (d:Document) WHERE d.document_key STARTS WITH $prefix "
    "OPTIONAL MATCH (d)-[r]->(c) "
    "RETURN count(DISTINCT d) AS documents, count(DISTINCT c) AS targets, "
    "count(r) AS edges"
)
_GOLD_START, _GOLD_END = locate(KEEP_TEXT, GOLD_SENTENCE)


class _HookedStore(Neo4jGraphStore):
    """A Neo4j store whose reads can be delayed or failed.

    Reads, writes and connections go through the wrapped store, which the test
    corpus was written with. The server's startup job recovery writes through
    this store, so it must reach the same live driver as the reads.

    Args:
        inner: The store that answers the reads.

    Attributes:
        before_read: Awaited before each read. It can block or raise. Tests set
            it after the server connects, so the startup reads still succeed.
    """

    def __init__(self, inner: Neo4jGraphStore) -> None:
        super().__init__(settings=Neo4jSettings())
        self._inner = inner
        self.before_read: Callable[[], Awaitable[None]] | None = None

    async def connect(self) -> None:
        """Connect the wrapped store."""
        await self._inner.connect()

    async def execute_write(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Run writes on the wrapped store, which owns the live driver."""
        return await self._inner.execute_write(query, parameters)

    async def execute_read(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        """Run a read on the wrapped store, after the hook."""
        if self.before_read is not None:
            await self.before_read()
        return await self._inner.execute_read(query, parameters, timeout=timeout)


class _BlockFirstRead:
    """Blocks the first read until the task is cancelled, then lets reads pass.

    The first read signals ``entered`` before it waits, so a test knows the
    call is in flight without a sleep.
    """

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self._started = False

    async def __call__(self) -> None:
        """Block the first call forever, and return at once for later calls."""
        if self._started:
            return
        self._started = True
        self.entered.set()
        await asyncio.Event().wait()


def _settings(env: EvidenceEnv, **overrides: int | float) -> McpServerSettings:
    """Return settings whose scope holds the Keep and Harbor documents."""
    return McpServerSettings(
        scope_document_keys=f"{env.keep},{env.harbor}",
        _env_file=None,
        **overrides,
    )


def _server(
    store: Neo4jGraphStore,
    env: EvidenceEnv,
    *,
    embedder: Embedder | None = None,
    **overrides: int | float,
) -> Any:
    """Build the server over a store, with the test scope and an embedder.

    The embedder defaults to the bag-of-words fake, which matches the index.
    """
    return build_server(
        store, embedder or BagOfWordsEmbedder(), _settings(env, **overrides)
    )


async def _structured(client: Client, name: str, arguments: dict[str, Any]) -> Any:
    """Call a tool and return its structured content, failing on a tool error."""
    result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    return result.structured_content


async def _counts(env: EvidenceEnv) -> tuple[int, int, int]:
    """Return the document, target and edge counts of the test corpus."""
    [row] = await env.store.execute_read(_COUNT_QUERY, {"prefix": env.key("")})
    return row["documents"], row["targets"], row["edges"]


def _gold_span_id(env: EvidenceEnv) -> str:
    """Return the span id of the Keep gold sentence."""
    return span_evidence_id(env.keep, KEEP_TEXT, _GOLD_START, _GOLD_END)


class TestToolListing:
    """The server lists scoped evidence tools and their schemas."""

    async def test_lists_evidence_tools_without_a_scope_argument(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """List evidence tools with read-only annotations and no scope argument."""
        async with Client(_server(evidence_env.store, evidence_env)) as client:
            listing = await client.list_tools()

        evidence_names = {
            "agrag_get_schema",
            "agrag_list_matches",
            "agrag_preview_communities",
            "agrag_search_themes",
        }
        names = sorted(tool.name for tool in listing.tools)
        assert evidence_names <= set(names)
        for tool in listing.tools:
            assert tool.input_schema is not None
            assert tool.annotations is not None
            if tool.name in evidence_names:
                assert tool.output_schema is not None
                assert tool.annotations.read_only_hint is True
                assert "scope" not in tool.input_schema["properties"]

    async def test_list_documents_returns_scoped_documents_and_status(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The document tool validates both its list and its status result."""
        async with Client(_server(evidence_env.store, evidence_env)) as client:
            listed = await _structured(client, "agrag_list_documents", {})
            status = await _structured(
                client, "agrag_list_documents", {"document_key": evidence_env.keep}
            )

        keys = [document["document_key"] for document in listed["documents"]]
        assert evidence_env.keep in keys
        assert evidence_env.harbor in keys
        assert evidence_env.viber not in keys
        assert status["document_key"] == evidence_env.keep


class TestOpenReplies:
    """Open gives original text for scoped ids and refuses the rest alike."""

    async def test_out_of_scope_and_missing_ids_are_refused_alike(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Return the gold text, and refuse an out-of-scope id as a missing one."""
        env = evidence_env
        viber_id = span_evidence_id(env.viber, VIBER_TEXT, 0, 40)
        missing_id = span_evidence_id(env.key("missing"), KEEP_TEXT, 0, 40)
        async with Client(_server(env.store, env)) as client:
            result = await client.call_tool(
                "agrag_open", {"ids": [_gold_span_id(env), viber_id, missing_id]}
            )

        assert result.is_error is False
        assert GOLD_SENTENCE in _text(result)
        refusals = re.findall(r"^\S+  (Not opened\..*)$", _text(result), flags=re.M)
        assert len(refusals) == 2
        assert refusals[0] == refusals[1]

    async def test_document_reply_shows_the_stored_title_and_address(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A document opened by its D id shows the title and address stored for it."""
        env = evidence_env
        document = make_document(env.keep, f"{KEEP_TEXT}\nSource edition.").model_copy(
            update={"uri": "https://example.org/privacy", "title": "Privacy notice"}
        )
        await env.graph.add(documents=[document])
        async with Client(_server(env.store, env)) as client:
            found = await client.call_tool(
                "agrag_search", {"query": "Source edition", "target": "passages"}
            )
            handle = re.search(
                r'\[(D\w+)\], characters \d+ to \d+\. Original text: "Source edition',
                _text(found),
            )
            assert handle is not None
            opened = await client.call_tool("agrag_open", {"ids": [handle[1]]})

        assert "Privacy notice" in _text(opened)
        assert "Address: https://example.org/privacy" in _text(opened)


class TestStoreFailures:
    """Store failures give fixed messages, and index gaps stay data."""

    async def test_store_error_gives_fixed_message_and_no_details(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Report a failed store with the fixed message and no store details."""
        env = evidence_env

        async def fail() -> None:
            raise RuntimeError("bolt password leaked in the driver message")

        store = _HookedStore(env.store)
        async with Client(_server(store, env, embedder=BagOfWordsEmbedder())) as client:
            store.before_read = fail
            result = await client.call_tool("agrag_open", {"ids": [_gold_span_id(env)]})

        assert result.is_error is True
        assert "The graph could not be read" in _text(result)
        assert "leaked" not in str(result.content)
        assert "leaked" not in str(result.structured_content)


@pytest.mark.neo4j_only
class TestCancellation:
    """A cancelled read leaves the graph and the next call unaffected."""

    async def test_cancelled_read_changes_no_counts_and_the_next_call_answers(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Keep the graph unchanged and keep serving after a cancelled read."""
        env = evidence_env
        block = _BlockFirstRead()
        store = _HookedStore(env.store)
        arguments = {"ids": [_gold_span_id(env)]}
        before = await _counts(env)

        async with Client(_server(store, env, embedder=BagOfWordsEmbedder())) as client:
            store.before_read = block
            call = asyncio.create_task(client.call_tool("agrag_open", arguments))
            await asyncio.wait_for(block.entered.wait(), timeout=30)
            call.cancel()
            with suppress(asyncio.CancelledError):
                await call

            assert await _counts(env) == before
            result = await client.call_tool("agrag_open", arguments)

        assert GOLD_SENTENCE in _text(result)


def _text(result: Any) -> str:
    """Return the text of the first content block of a tool result."""
    return result.content[0].text


class TestScopeDiagnostics:
    """The server tells the caller when a scope entry matches no document."""

    async def test_startup_warns_about_a_scope_key_that_matches_no_document(
        self, evidence_env: EvidenceEnv, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Startup counts the wrong keys in its warning and leaves them out."""
        unmatched_key = evidence_env.key("missing")
        settings = McpServerSettings(
            scope_document_keys=f"{evidence_env.keep},{unmatched_key}", _env_file=None
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        with caplog.at_level(logging.WARNING):
            async with Client(server) as client:
                await client.list_tools()

        assert any(
            record.levelno == logging.WARNING
            and "scope" in record.getMessage()
            and "1" in record.getMessage().split()
            for record in caplog.records
        )
        assert unmatched_key not in caplog.text

    async def test_failed_startup_scope_check_keeps_the_server_running(
        self, evidence_env: EvidenceEnv, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A failed scope check does not stop startup or leak the store error."""
        env = evidence_env

        async def fail() -> None:
            raise RuntimeError("bolt password leaked in the driver message")

        store = _HookedStore(env.store)
        store.before_read = fail
        server = _server(store, env)
        with caplog.at_level(logging.WARNING):
            async with Client(server) as client:
                listing = await client.list_tools()

        tool_names = {tool.name for tool in listing.tools}
        assert "agrag_list_documents" in tool_names
        assert any(
            record.levelno >= logging.WARNING and "scope" in record.getMessage()
            for record in caplog.records
        )
        assert "leaked" not in caplog.text

    async def test_theme_result_lists_unmatched_scope_entries(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A theme search through the server carries the unmatched scope key."""
        unmatched_key = evidence_env.key("missing")
        settings = McpServerSettings(
            scope_document_keys=f"{evidence_env.keep},{unmatched_key}", _env_file=None
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            structured = await _structured(
                client, "agrag_search_themes", {"query": _LEXICAL_QUERY}
            )

        assert ThemeResult.model_validate(structured).unmatched_scope == [unmatched_key]
