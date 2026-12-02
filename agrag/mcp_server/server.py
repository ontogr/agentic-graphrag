"""Build the local MCP server that exposes the evidence operations as tools.

Each tool is a thin layer over ``agrag.evidence`` or the project-scoped history
and decision services. The layer adds trusted scope, output limits, and write
gates.
"""

import logging
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Any, TypeVar

import anyio
from mcp.server import MCPServer
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel

from agrag.common.data_models.evidence import (
    CitationResult,
    EvidenceSearchHit,
    EvidenceSearchMode,
    EvidenceSearchResult,
    EvidenceSearchStatus,
    FetchResult,
    FetchStatus,
)
from agrag.embedding.base import Embedder
from agrag.embedding.cached import CachedEmbedder
from agrag.evidence import check_citations as verify_citations
from agrag.evidence import fetch_evidence, search_evidence
from agrag.evidence.contract import (
    CHECK_CITATIONS,
    DEFAULT_SEARCH_LIMIT,
    FETCH_EVIDENCE,
    SEARCH_EVIDENCE,
    EvidenceIds,
    FetchMaxChars,
    Query,
    SearchLimit,
)
from agrag.evidence.rerank import CrossEncoderReranker
from agrag.graphdb.base import GraphStore
from agrag.graphdb.errors import GraphStoreBusyError
from agrag.ingestion.extract import Extractor
from agrag.mcp_server.attribution import attribute_read, delivered_document_keys
from agrag.mcp_server.client_work_tools import register_client_work_tools
from agrag.mcp_server.graph_destructive_tools import register_graph_destructive_tools
from agrag.mcp_server.graph_slot import GraphSlot
from agrag.mcp_server.graph_write_tools import register_graph_write_tools
from agrag.mcp_server.guidance import SERVER_INSTRUCTIONS, register_guide_tool
from agrag.mcp_server.jobs import JobManager, register_job_tools
from agrag.mcp_server.packaged_skills import load_packaged_skills
from agrag.mcp_server.read_tools import (
    register_evidence_read_tools,
    register_history_read_tools,
    register_resource_read_tools,
)
from agrag.mcp_server.sessions import SessionRegistry
from agrag.mcp_server.settings import McpServerSettings
from agrag.mcp_server.skills_extension import SkillsExtension
from agrag.mcp_server.write_tools import register_write_tools
from agrag.retrieval.settings import RetrievalSettings
from agrag.vectordb.base import VectorStore
from agrag.vectordb.placement import PROBE_TEXT, validate_placement


_LOGGER = logging.getLogger(__name__)
_SERVER_NAME = "agrag-evidence"
_STORE_UNAVAILABLE = "evidence store unavailable"
_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_ModelT = TypeVar("_ModelT", bound=BaseModel)


@dataclass
class _ServerState:
    """State that lives as long as the graph owner process.

    Attributes:
        jobs: The manager for this server's long-running operations.
        task_group: The group that keeps jobs running after a client leaves.
        graph_busy: Startup error when another process has the graph open.
    """

    jobs: JobManager | None = None
    task_group: Any = None
    graph_busy: str | None = None


async def _report_busy_graph(
    ctx: ServerRequestContext[_ServerState, Any], call_next: CallNext
) -> HandlerResult:
    """Report a busy graph on tool calls while keeping discovery available."""
    busy = ctx.lifespan_context.graph_busy
    if busy is not None and ctx.method == "tools/call":
        return CallToolResult(
            is_error=True, content=[TextContent(type="text", text=busy)]
        )
    return await call_next(ctx)


def _store_lifespan(  # noqa: PLR0917
    store: GraphStore,
    embedder: Embedder,
    vector_store: VectorStore | None,
    reranker: CrossEncoderReranker | None,
    jobs: JobManager,
) -> Callable[[MCPServer], AbstractAsyncContextManager[_ServerState]]:
    """Return a lifespan that connects the store once per server process.

    Args:
        store: The graph store the server reads. The lifespan connects it but
            does not close it.
        embedder: Reports the configured query-vector dimensions and model.
        vector_store: Optional external store whose placement is checked.
        reranker: Optional cross-encoder whose model is loaded here, so the
            first rerank call is not slow.
        jobs: Manager whose background tasks keep running until shutdown.

    Returns:
        A lifespan factory for ``MCPServer``.
    """

    @asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[_ServerState]:
        try:
            await store.connect()
            await validate_placement(
                store,
                vector_store=vector_store,
                dimensions=await embedder.dimensions(),
                distance=embedder.distance,
                embedding_model=embedder.model,
                probe_vector=await embedder.embed_one(PROBE_TEXT),
                write=False,
            )
        except GraphStoreBusyError as exc:
            yield _ServerState(graph_busy=str(exc))
            return
        except Exception:
            _LOGGER.exception("Could not validate the evidence store placement")
            raise
        if reranker is not None:
            try:
                await reranker.warm_up()
            except Exception:
                _LOGGER.exception(
                    "The reranker model did not load; the first rerank call tries again"
                )
        try:
            await jobs.mark_expired()
            async with anyio.create_task_group() as group:
                jobs.task_group = group
                yield _ServerState(jobs=jobs, task_group=group)
        except Exception:
            _LOGGER.exception("Could not prepare MCP jobs")
            raise

    return lifespan


def _register_history_tools(
    server: MCPServer,
    store: GraphStore,
    embedder: Embedder,
    sessions: SessionRegistry,
    vector_store: VectorStore | None,
    *,
    retrieval_settings: RetrievalSettings,
    jobs: JobManager,
) -> None:
    """Register the read surface and the write surface for every client."""
    register_evidence_read_tools(
        server,
        store,
        embedder,
        sessions,
        vector_store,
        retrieval_settings=retrieval_settings,
    )
    register_history_read_tools(server, store, sessions)
    register_resource_read_tools(server, store, embedder, sessions)
    register_job_tools(server, jobs, sessions)
    register_write_tools(
        server,
        store,
        sessions,
        fetched_evidence_for=lambda ctx: list(
            sessions.state(ctx).fetched_evidence.values()
        ),
        consulted_for=lambda ctx: list(sessions.state(ctx).consulted_evidence.values()),
    )


def build_server(  # noqa: PLR0915
    store: GraphStore,
    embedder: Embedder,
    settings: McpServerSettings,
    *,
    vector_store: VectorStore | None = None,
    retrieval_settings: RetrievalSettings | None = None,
    reranker: CrossEncoderReranker | None = None,
    extractor: Extractor | None = None,
    jobs: JobManager | None = None,
    sessions: SessionRegistry | None = None,
) -> MCPServer:
    """Return the evidence MCP server with its read tools and, when enabled, writes.

    The lifespan connects the store once, when the server starts, and warms up
    the reranker when one is given. It does not close the store, because the
    caller owns the store and its connection pool.

    Args:
        store: The graph store to read. Each read uses the request deadline of
            the session that makes it as its timeout.
        embedder: Embeds queries for the semantic leg of a search. It is
            wrapped in a cache, so repeated queries embed once. A search in
            lexical mode does not call it.
        settings: The scope, identity and output limits of sessions that do not
            declare their own. Stdio and in-memory clients use these.
        vector_store: Optional external vector store. Its graph placement is
            checked when the server starts.
        retrieval_settings: Fusion and rerank configuration for the evidence
            searches. None uses the defaults.
        reranker: Optional cross-encoder for hybrid search. Its model loads
            when the server starts. None runs hybrid search without rerank.
        extractor: Local extractor for ``gliner`` and ``hybrid``. None uses the
            default GLiNER model in those modes.
        jobs: The job manager the caller observes. None creates one for the
            server.
        sessions: The registry of MCP sessions. None creates one that gives
            every session ``settings``.

    Returns:
        A server ready for ``run()`` or for an in-memory client.
    """
    retrieval = retrieval_settings or RetrievalSettings()
    cached_embedder = CachedEmbedder(embedder)
    jobs = jobs or JobManager(store)
    sessions = sessions or SessionRegistry(store, settings)
    graph_slot = GraphSlot(store, cached_embedder, vector_store, extractor)

    skills = load_packaged_skills()
    server = MCPServer(
        name=_SERVER_NAME,
        instructions=SERVER_INSTRUCTIONS,
        extensions=[SkillsExtension(skills)],
        middleware=[_report_busy_graph],
        lifespan=_store_lifespan(
            store,
            cached_embedder,
            vector_store,
            reranker,
            jobs,
        ),
    )

    _register_history_tools(
        server,
        store,
        cached_embedder,
        sessions,
        vector_store,
        retrieval_settings=retrieval,
        jobs=jobs,
    )
    register_graph_write_tools(server, sessions, graph_slot, jobs)
    register_client_work_tools(server, sessions, graph_slot, jobs)
    register_graph_destructive_tools(server, store, sessions, graph_slot, jobs)
    register_guide_tool(server, skills, sessions)

    @server.tool(
        name="search_evidence",
        annotations=_READ_ONLY,
        description=SEARCH_EVIDENCE,
    )
    async def search_evidence_tool(
        ctx: Context[Any, Any],
        query: Query,
        mode: EvidenceSearchMode = EvidenceSearchMode.HYBRID,
        limit: SearchLimit = DEFAULT_SEARCH_LIMIT,
        task_name: str | None = None,
    ) -> EvidenceSearchResult:
        """Find passages that match a query, best first.

        Args:
            ctx: The request context.
            query: The words to search for.
            mode: Which search legs run. The default runs both.
            limit: The most hits to return. Values above the configured maximum
                are capped, and an explicitly capped request is marked truncated.
            task_name: The task this read contributes to. Its delivered document
                keys are recorded on that task. Omit for standalone retrieval.

        Returns:
            The hits and the status of the search. In hybrid mode, mismatched
            vector dimensions give lexical hits and a failed semantic leg.

        Raises:
            ToolError: The evidence store could not run the search, or the
                query embedder does not match the stored vectors in semantic
                mode.
        """
        state = sessions.state(ctx)
        settings = state.settings
        effective = min(limit, settings.max_hits)
        request_params = ctx.request_context.params or {}
        arguments = request_params.get("arguments") or {}
        limit_was_explicit = "limit" in arguments
        try:
            result = await search_evidence(
                store,
                cached_embedder,
                query,
                mode=mode,
                limit=effective,
                scope=settings.scope,
                vector_store=vector_store,
                reranker=reranker,
                settings=retrieval,
                timeout=settings.request_deadline_seconds,
            )
        except Exception:
            _LOGGER.exception("Evidence search failed")
            raise ToolError(_STORE_UNAVAILABLE) from None
        if result.status is EvidenceSearchStatus.FAILED:
            if result.failures:
                raise ToolError(result.failures[0].message)
            raise ToolError(_STORE_UNAVAILABLE)

        snippets_cut = False
        hits: list[EvidenceSearchHit] = []
        for hit in result.hits:
            if len(hit.snippet) > settings.max_snippet_chars:
                snippets_cut = True
                hits.append(
                    hit.model_copy(
                        update={"snippet": hit.snippet[: settings.max_snippet_chars]}
                    )
                )
            else:
                hits.append(hit)
        kept, dropped = _drop_to_budget(
            hits,
            lambda items: result.model_copy(update={"hits": items, "truncated": True}),
            settings.max_response_chars,
        )
        delivered = result.model_copy(
            update={
                "hits": kept,
                "truncated": result.truncated
                or (limit_was_explicit and limit > settings.max_hits)
                or snippets_cut
                or dropped,
            }
        )
        await attribute_read(
            state.attribution_history, task_name, delivered_document_keys(delivered)
        )
        return delivered

    @server.tool(
        name="fetch_evidence",
        annotations=_READ_ONLY,
        description=FETCH_EVIDENCE,
    )
    async def fetch_evidence_tool(
        ctx: Context[Any, Any],
        evidence_ids: EvidenceIds,
        max_chars: FetchMaxChars = None,
        task_name: str | None = None,
    ) -> FetchResult:
        """Return the text of each evidence id, in the order given.

        Args:
            ctx: The request context. Its lifespan state records the fetched ids.
            evidence_ids: Ids from search results or citations.
            max_chars: The most characters returned for each id. Values above
                the configured maximum are capped. Longer text is marked
                truncated.
            task_name: The task this read contributes to. Its delivered document
                keys are recorded on that task. Omit for standalone retrieval.

        Returns:
            One outcome for each id that was not dropped to meet the size limit.

        Raises:
            ToolError: More ids were passed than the configured maximum.
        """
        state = sessions.state(ctx)
        settings = state.settings
        _check_id_count(evidence_ids, settings.max_fetch_ids)
        cap = (
            min(max_chars, settings.max_fetch_chars)
            if max_chars is not None
            else settings.max_fetch_chars
        )
        result = await fetch_evidence(
            store,
            evidence_ids,
            scope=settings.scope,
            max_chars=cap,
            timeout=settings.request_deadline_seconds,
        )
        if result.outcomes and all(
            outcome.status is FetchStatus.FAILED for outcome in result.outcomes
        ):
            raise ToolError(_STORE_UNAVAILABLE)
        kept, dropped = _drop_to_budget(
            result.outcomes,
            lambda items: FetchResult(outcomes=items, truncated=True),
            settings.max_response_chars,
        )
        state.fetched_evidence.update(
            {
                outcome.evidence_id: outcome
                for outcome in kept
                if outcome.status is FetchStatus.OK and not outcome.partial
            }
        )
        state.consulted_evidence.update(
            {
                (outcome.evidence_id, outcome.observed_activation_seq): outcome
                for outcome in kept
                if outcome.text is not None
            }
        )
        state.fetched_ids.update(
            outcome.evidence_id
            for outcome in kept
            if outcome.status is FetchStatus.OK and not outcome.partial
        )
        delivered = FetchResult(outcomes=kept, truncated=dropped)
        await attribute_read(
            state.attribution_history, task_name, delivered_document_keys(delivered)
        )
        return delivered

    @server.tool(
        annotations=_READ_ONLY,
        description=CHECK_CITATIONS,
    )
    async def check_citations(
        ctx: Context[Any, Any],
        evidence_ids: EvidenceIds,
    ) -> CitationResult:
        """Return one verdict for each cited evidence id, in the order given.

        Args:
            ctx: The request context. Its lifespan state holds the fetched ids.
            evidence_ids: The ids that an answer cites.

        Returns:
            One verdict for each cited id. The result is not cut to the size
            limit, because the id count limit bounds it.

        Raises:
            ToolError: More ids were passed than the configured maximum.
        """
        state = sessions.state(ctx)
        settings = state.settings
        _check_id_count(evidence_ids, settings.max_fetch_ids)
        result = await verify_citations(
            store,
            evidence_ids,
            state.fetched_ids,
            scope=settings.scope,
            timeout=settings.request_deadline_seconds,
        )
        kept, dropped = _drop_to_budget(
            result.checks,
            lambda items: CitationResult(checks=items, truncated=True),
            settings.max_response_chars,
        )
        return CitationResult(checks=kept, truncated=dropped)

    return server


def _check_id_count(evidence_ids: Sequence[str], maximum: int) -> None:
    """Raise a correctable tool error when a call names too many ids."""
    if len(evidence_ids) > maximum:
        raise ToolError(f"at most {maximum} evidence ids per call")


def _drop_to_budget(
    items: Sequence[_ModelT],
    build: Callable[[list[_ModelT]], BaseModel],
    budget: int,
) -> tuple[list[_ModelT], bool]:
    """Drop trailing items until the built result fits the size budget.

    The size is the JSON length of the result counted twice, because the SDK
    sends the text copy and the structured copy.

    Args:
        items: The items in rank order, best first.
        build: Builds the result that holds a list of items.
        budget: The most characters the serialized result may take.

    Returns:
        The items that fit, and whether any item was dropped.
    """
    kept = list(items)
    dropped = False
    while kept and _serialized_size(build(kept)) > budget:
        kept.pop()
        dropped = True
    if _serialized_size(build(kept)) > budget:
        raise ToolError("max_response_chars is too small for an empty result")
    return kept, dropped


def _serialized_size(model: BaseModel) -> int:
    """Return the size of a result as the SDK sends it, text and structured copies."""
    return 2 * len(model.model_dump_json())


async def serve_stdio(server: MCPServer, store: GraphStore) -> None:
    """Serve over stdio, then close the store in the same event loop.

    The store opens its driver inside the server's event loop, so it has to
    close in that loop too.

    Args:
        server: The server to run. Its lifespan connects the store.
        store: The graph store that the server reads.
    """
    try:
        await server.run_stdio_async()
    finally:
        await store.close()
