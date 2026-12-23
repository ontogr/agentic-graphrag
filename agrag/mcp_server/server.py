"""Build the local MCP server that exposes the evidence operations as tools.

Each tool is a thin layer over ``agrag.evidence`` or the project-scoped history
and decision services. The layer adds trusted scope, output limits, and write
gates.
"""

import logging
from collections.abc import AsyncGenerator, Callable, Sequence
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
    CheckedAnswer,
    CitationProblem,
    CitationSource,
    CitationSummary,
    CitationVerdict,
    EvidenceSearchMode,
    EvidenceSearchReply,
    EvidenceSearchStatus,
    FetchResult,
    FetchStatus,
)
from agrag.common.project_settings import (
    load_project_settings,
    resolve_retrieval_settings,
)
from agrag.embedding.base import Embedder, EmbeddingUnavailableError
from agrag.embedding.cached import CachedEmbedder
from agrag.evidence import SearchCursorError, fetch_evidence, search_evidence
from agrag.evidence import check_citations as verify_citations
from agrag.evidence._shared import resolve_document_scope
from agrag.evidence.citation import find_uncited_sentences, parse_citations
from agrag.evidence.contract import (
    EvidenceIds,
    Query,
    SearchCursor,
    SearchLimit,
)
from agrag.evidence.render import append_sources, render_citation_parts
from agrag.evidence.rerank import CrossEncoderReranker, reranker_from_settings
from agrag.graphdb.base import GraphStore
from agrag.graphdb.errors import GraphStoreBusyError
from agrag.graphdb.relate import RelateGraphStore
from agrag.ingestion.extract import Extractor
from agrag.mcp_server.attribution import attribute_read, delivered_document_keys
from agrag.mcp_server.client_work_tools import register_client_work_tools
from agrag.mcp_server.descriptions import (
    CHECK_CITATIONS,
    FETCH_EVIDENCE,
    SEARCH_EVIDENCE,
)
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
# Whether ten whole passages fit depends on their size. Five keep the reply
# within the size limit in most cases.
_PASSAGE_SEARCH_LIMIT = 5
_CITATION_NEXT_STEPS = {
    CitationVerdict.NOT_FETCHED: (
        "Fetch it with agrag_fetch_evidence, then check again."
    ),
    CitationVerdict.MALFORMED: "Copy the id exactly from a search or fetch result.",
    CitationVerdict.UNAVAILABLE: "Remove the claim or cite another passage.",
    CitationVerdict.FAILED: "Retry.",
}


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


def _store_lifespan(
    store: GraphStore,
    jobs: JobManager,
    settings: McpServerSettings,
) -> Callable[[MCPServer], AbstractAsyncContextManager[_ServerState]]:
    """Return a lifespan that connects the store once per server process.

    Args:
        store: The graph store the server reads. The lifespan connects it but
            does not close it.
        jobs: Manager whose background tasks keep running until shutdown.
        settings: The default document scope to diagnose at startup.

    Returns:
        A lifespan factory for ``MCPServer``.
    """

    @asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncGenerator[_ServerState]:
        try:
            await store.connect()
        except GraphStoreBusyError as exc:
            yield _ServerState(graph_busy=str(exc))
            return
        try:
            try:
                resolved = await resolve_document_scope(
                    store, settings.scope, timeout=settings.request_deadline_seconds
                )
            except Exception:
                _LOGGER.warning("Could not check the document scope at startup")
            else:
                if resolved.unmatched:
                    _LOGGER.warning(
                        "%d document scope entries match no stored document",
                        len(resolved.unmatched),
                    )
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
    register_resource_read_tools(server, store, embedder, sessions, jobs)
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
    graph_slot: GraphSlot | None = None,
) -> MCPServer:
    """Return the evidence MCP server with its read tools and, when enabled, writes.

    The lifespan connects the store once. The caller owns the store and
    closes it when the server exits.

    Args:
        store: The graph store to read. Each read uses the request deadline of
            the session that makes it as its timeout.
        embedder: Embeds queries for the semantic leg of a search. It is
            wrapped in a cache, so repeated queries embed once. A search in
            lexical mode does not call it.
        settings: The scope, identity and output limits of sessions that do not
            declare their own. Stdio and in-memory clients use these.
        vector_store: Optional external vector store.
        retrieval_settings: Fusion and rerank configuration for the evidence
            searches. A Relate store fills unset fields from its project file.
            None starts with session settings.
        reranker: Optional cross-encoder for hybrid search. Its model loads
            when the server starts. When the project file configures reranking
            and no reranker is passed, the server builds one from the settings.
        extractor: Local extractor for ``gliner`` and ``hybrid``. None uses the
            default GLiNER model in those modes.
        jobs: The job manager the caller observes. None creates one for the
            server.
        sessions: The registry of MCP sessions. None creates one that gives
            every session ``settings``.
        graph_slot: The graph used by writes. None creates a slot for this server.

    Returns:
        A server ready for ``run()`` or for an in-memory client.
    """
    if isinstance(store, RelateGraphStore):
        project = load_project_settings(store.graph_dir)
        retrieval = resolve_retrieval_settings(project, retrieval_settings)
        if reranker is None and project.retrieval.model_fields_set:
            reranker = reranker_from_settings(retrieval)
    else:
        retrieval = retrieval_settings or RetrievalSettings()
    cached_embedder = CachedEmbedder(embedder)
    jobs = jobs or JobManager(store)
    sessions = sessions or SessionRegistry(store, settings)
    graph_slot = graph_slot or GraphSlot(
        store, cached_embedder, vector_store, extractor
    )
    mutating_tools: set[str] | None = None

    async def admit_mutations(
        ctx: ServerRequestContext[_ServerState, Any], call_next: CallNext
    ) -> HandlerResult:
        """Track direct mutations, including history writes that have no job."""
        nonlocal mutating_tools
        if ctx.method != "tools/call" or ctx.params is None:
            return await call_next(ctx)
        if mutating_tools is None:
            mutating_tools = {
                tool.name
                for tool in await server.list_tools()
                if tool.annotations is not None
                and tool.annotations.read_only_hint is False
            }
        name = ctx.params.get("name")
        if not isinstance(name, str) or name not in mutating_tools:
            return await call_next(ctx)
        try:
            with jobs.mutation():
                return await call_next(ctx)
        except ToolError as exc:
            return CallToolResult(
                is_error=True, content=[TextContent(type="text", text=str(exc))]
            )

    skills = load_packaged_skills()
    server = MCPServer(
        name=_SERVER_NAME,
        instructions=SERVER_INSTRUCTIONS,
        extensions=[SkillsExtension(skills)],
        middleware=[_report_busy_graph, admit_mutations],
        lifespan=_store_lifespan(store, jobs, settings),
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
        name="agrag_search_evidence",
        annotations=_READ_ONLY,
        description=SEARCH_EVIDENCE,
    )
    async def search_evidence_tool(  # noqa: PLR0917
        ctx: Context[Any, Any],
        query: Query,
        mode: EvidenceSearchMode = EvidenceSearchMode.HYBRID,
        limit: SearchLimit = _PASSAGE_SEARCH_LIMIT,
        cursor: SearchCursor = None,
        attribute_to_task: str | None = None,
    ) -> EvidenceSearchReply:
        """Find passages that match a query, best first.

        Args:
            ctx: The request context.
            query: The words to search for.
            mode: Which search legs run. The default runs both.
            limit: The most hits to return. Values above the configured maximum
                are capped, and an explicitly capped request is marked truncated.
            cursor: The next_cursor of an earlier reply to the same query and
                mode. Omit it to start at the best passage.
            attribute_to_task: The task this read contributes to. Its delivered
                document keys are recorded on that task. Omit for standalone
                retrieval.

        Returns:
            The hits and the status of the search. Hits dropped to meet the size
            limit set has_more and truncated, and next_cursor continues after
            the last hit that was kept. In hybrid mode, mismatched vector
            dimensions give lexical hits and a failed semantic leg.

        Raises:
            ToolError: The evidence store could not run the search, the cursor
                does not continue this search, or the query embedder does not
                match the stored vectors in semantic mode.
        """
        state = sessions.state(ctx)
        settings = state.settings
        effective = min(limit, settings.max_hits)
        request_params = ctx.request_context.params or {}
        arguments = request_params.get("arguments") or {}
        limit_was_explicit = "limit" in arguments

        async def search_page(size: int) -> EvidenceSearchReply:
            try:
                result = await search_evidence(
                    store,
                    cached_embedder,
                    query,
                    mode=mode,
                    limit=size,
                    cursor=cursor,
                    scope=settings.scope,
                    vector_store=vector_store,
                    reranker=reranker,
                    settings=retrieval,
                    timeout=settings.request_deadline_seconds,
                )
            except (EmbeddingUnavailableError, SearchCursorError) as exc:
                raise ToolError(str(exc)) from None
            except Exception:
                _LOGGER.exception("Evidence search failed")
                raise ToolError(_STORE_UNAVAILABLE) from None
            if result.status is EvidenceSearchStatus.FAILED:
                if result.failures:
                    raise ToolError(result.failures[0].message)
                raise ToolError(_STORE_UNAVAILABLE)
            return EvidenceSearchReply(
                **result.model_dump(), embedding=jobs.embedding_state
            )

        result = await search_page(effective)
        cut = limit_was_explicit and limit > settings.max_hits
        # A cursor continues after the page it was written for, so a page that
        # loses hits to the size limit is searched again at the size that is left.
        while True:
            kept, dropped = _drop_to_budget(
                result.hits,
                # A reply with no hits left has no next page, and the call then
                # fails with the passage that does not fit.
                lambda items, page=result: page.model_copy(
                    update={"hits": items, "truncated": False}
                    | ({} if items else {"has_more": False, "next_cursor": None})
                ),
                settings.max_response_chars,
            )
            if not dropped:
                break
            if not kept:
                raise _oversize_error(
                    result.hits[0].evidence_id,
                    settings.max_response_chars,
                    fetch=False,
                )
            cut = True
            result = await search_page(len(kept))
        delivered = result.model_copy(update={"truncated": result.truncated or cut})
        await attribute_read(
            state.attribution_history,
            attribute_to_task,
            delivered_document_keys(delivered),
        )
        return delivered

    @server.tool(
        name="agrag_fetch_evidence",
        annotations=_READ_ONLY,
        description=FETCH_EVIDENCE,
    )
    async def fetch_evidence_tool(
        ctx: Context[Any, Any],
        evidence_ids: EvidenceIds,
        attribute_to_task: str | None = None,
    ) -> FetchResult:
        """Return the text of each evidence id, in the order given.

        Args:
            ctx: The request context. Its lifespan state records the fetched ids.
            evidence_ids: Ids from search results or citations.
            attribute_to_task: The task this read contributes to. Its delivered
                document keys are recorded on that task. Omit for standalone
                retrieval.

        Returns:
            One outcome for each id that was not dropped to meet the size limit.

        Raises:
            ToolError: More ids were passed than the configured maximum.
        """
        state = sessions.state(ctx)
        settings = state.settings
        _check_id_count(evidence_ids, settings.max_fetch_ids)
        result = await fetch_evidence(
            store,
            evidence_ids,
            scope=settings.scope,
            timeout=settings.request_deadline_seconds,
        )
        if result.outcomes and all(
            outcome.status is FetchStatus.FAILED for outcome in result.outcomes
        ):
            raise ToolError(_STORE_UNAVAILABLE)
        kept, dropped = _drop_to_budget(
            result.outcomes,
            lambda items: FetchResult(outcomes=items, truncated=False),
            settings.max_response_chars,
        )
        if result.outcomes and not kept:
            raise _oversize_error(
                result.outcomes[0].evidence_id, settings.max_response_chars, fetch=True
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
                (outcome.evidence_id, outcome.observed_activation_sequence): outcome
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
            state.attribution_history,
            attribute_to_task,
            delivered_document_keys(delivered),
        )
        return delivered

    @server.tool(
        name="agrag_check_citations",
        annotations=_READ_ONLY,
        description=CHECK_CITATIONS,
    )
    async def check_citations(
        ctx: Context[Any, Any],
        question: str,
        draft: str,
    ) -> CheckedAnswer:
        """Check the draft's citations and render the answer with its sources.

        Args:
            ctx: The request context. Its session state holds the fetched evidence.
            question: The user's original question, copied verbatim.
            draft: The full answer with bracketed evidence ids after sourced claims.

        Returns:
            The rendered answer and its summary, or citation problems to resolve.

        Raises:
            ToolError: The draft cites too many ids or the answer exceeds the limit.
        """
        state = sessions.state(ctx)
        settings = state.settings
        parsed = parse_citations(draft)
        _check_id_count([*parsed.ids, *parsed.malformed_tokens], settings.max_fetch_ids)
        result = await verify_citations(
            store,
            parsed.ids,
            state.fetched_ids,
            scope=settings.scope,
            timeout=settings.request_deadline_seconds,
        )
        valid = [
            check.evidence_id
            for check in result.checks
            if check.verdict is CitationVerdict.VALID
        ]
        problems = [
            CitationProblem(
                evidence_id=check.evidence_id,
                verdict=check.verdict,
                next_step=_CITATION_NEXT_STEPS[check.verdict],
            )
            for check in result.checks
            if check.verdict is not CitationVerdict.VALID
        ]
        problems.extend(
            CitationProblem(
                evidence_id=token,
                verdict=CitationVerdict.MALFORMED,
                next_step=_CITATION_NEXT_STEPS[CitationVerdict.MALFORMED],
            )
            for token in parsed.malformed_tokens
        )
        uncited = find_uncited_sentences(draft, valid)
        summary = CitationSummary(
            question=question,
            answer_status="not_found"
            if not valid
            else "partial"
            if uncited
            else "answered",
            uncited_sentences=uncited,
        )
        rendered, sources = None, []
        fetched = list(state.fetched_evidence.values())
        if not problems:
            rendered, sources, _ = render_citation_parts(
                draft,
                valid,
                fetched,
                source_link_roots=settings.source_link_roots,
            )

        def build(kept: list[CitationSource]) -> CheckedAnswer:
            return CheckedAnswer(
                answer_markdown=append_sources(rendered, kept)
                if rendered is not None
                else None,
                summary=summary.model_copy(update={"sources": kept}),
                checks=result.checks,
                problems=problems,
                truncated=len(sources) - len(kept),
            )

        kept, dropped = _drop_to_budget(sources, build, settings.max_response_chars)
        if dropped:
            rendered, _, _ = render_citation_parts(
                draft,
                valid,
                fetched,
                source_link_roots=settings.source_link_roots,
                max_sources=len(kept),
            )
        return build(kept)

    return server


def _check_id_count(evidence_ids: Sequence[str], maximum: int) -> None:
    """Raise a correctable tool error when a call names too many ids."""
    if len(evidence_ids) > maximum:
        raise ToolError(f"at most {maximum} evidence ids per call")


def _oversize_error(evidence_id: str, budget: int, *, fetch: bool) -> ToolError:
    """Explain that the first passage of a reply alone exceeds the size limit."""
    other_ids = " The other ids can be fetched without this one." if fetch else ""
    return ToolError(
        f"The passage {evidence_id} is larger than MCP_MAX_RESPONSE_CHARS "
        f"({budget}). Raise MCP_MAX_RESPONSE_CHARS, or ingest the document with "
        f"smaller chunks.{other_ids}"
    )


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
