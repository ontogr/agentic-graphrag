"""Build the local MCP server that exposes the evidence operations as tools.

The full profile serves every tool, and the ingestion and retrieval-memory profiles
serve a part of them. Each tool is a thin layer over ``agrag.evidence`` or the
project-scoped history and decision services. The layer adds trusted scope, output
limits, and write gates.
"""

import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Any

import anyio
from mcp.server import MCPServer
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from agrag import __version__
from agrag.common.project_settings import (
    load_project_settings,
    resolve_retrieval_settings,
)
from agrag.embedding.base import Embedder
from agrag.embedding.cached import CachedEmbedder
from agrag.evidence._shared import resolve_document_scope
from agrag.evidence.rerank import CrossEncoderReranker, reranker_from_settings
from agrag.graphdb.base import GraphStore
from agrag.graphdb.errors import GraphStoreBusyError
from agrag.graphdb.relate import RelateGraphStore
from agrag.ingestion.extract import Extractor
from agrag.mcp_server.client_work_tools import register_client_work_tools
from agrag.mcp_server.graph_destructive_tools import register_graph_destructive_tools
from agrag.mcp_server.graph_slot import GraphSlot
from agrag.mcp_server.graph_write_tools import register_graph_write_tools
from agrag.mcp_server.guidance import (
    INGESTION_INSTRUCTIONS,
    MEMORY_INSTRUCTIONS,
    SERVER_INSTRUCTIONS,
    register_guide_tool,
)
from agrag.mcp_server.jobs import JobManager, register_job_tools
from agrag.mcp_server.packaged_skills import load_packaged_skills
from agrag.mcp_server.read_tools import (
    register_evidence_read_tools,
    register_history_read_tools,
    register_resource_read_tools,
)
from agrag.mcp_server.retrieval_tools import register_retrieval_tools
from agrag.mcp_server.sessions import SessionRegistry
from agrag.mcp_server.settings import McpProfile, McpServerSettings
from agrag.mcp_server.skills_extension import SkillsExtension
from agrag.mcp_server.write_tools import register_write_tools
from agrag.retrieval.settings import RetrievalSettings
from agrag.vectordb.base import VectorStore


_LOGGER = logging.getLogger(__name__)
_SERVER_NAME = "agrag-evidence"

_SHARED_TOOLS = {"agrag_guide", "agrag_list_documents"}
_INGESTION_TOOLS = frozenset(
    _SHARED_TOOLS
    | {
        "agrag_add_document",
        "agrag_add_file",
        "agrag_update_document",
        "agrag_delete_document",
        "agrag_get_job",
        "agrag_cancel_job",
        "agrag_list_pending_work",
        "agrag_submit_work_results",
        "agrag_get_schema",
        "agrag_preview_schema_source",
        "agrag_apply_schema_additions",
        "agrag_replace_schema",
        "agrag_list_matches",
        "agrag_deactivate_match",
        "agrag_lift_keep_apart",
        "agrag_consolidate_entities",
        "agrag_reevaluate_matches",
        "agrag_preview_communities",
        "agrag_apply_communities",
        "agrag_repair_vectors",
        "agrag_prune_vectors",
    }
)
_RETRIEVAL_MEMORY_TOOLS = frozenset(
    _SHARED_TOOLS
    | {
        "agrag_get_started",
        "agrag_search",
        "agrag_open",
        "agrag_list_neighbors",
        "agrag_find_path",
        "agrag_search_themes",
        "agrag_create_task",
        "agrag_get_task",
        "agrag_set_step",
        "agrag_list_steps",
        "agrag_record_event",
        "agrag_list_events",
        "agrag_fetch_event",
        "agrag_record_decision",
        "agrag_search_decisions",
        "agrag_get_decision",
        "agrag_list_conflicts",
        "agrag_list_support_history",
        "agrag_list_decisions",
        "agrag_list_decisions_for_review",
        "agrag_supersede_decision",
        "agrag_reaffirm_decision",
        "agrag_continue_decision_review",
        "agrag_reject_decision",
        "agrag_delete_task",
        "agrag_redact_event",
    }
)
# The instructions and the tools of each profile. The full profile is the union of
# the narrow ones.
_PROFILES: dict[McpProfile, tuple[str, frozenset[str]]] = {
    "full": (SERVER_INSTRUCTIONS, _INGESTION_TOOLS | _RETRIEVAL_MEMORY_TOOLS),
    "ingestion": (INGESTION_INSTRUCTIONS, _INGESTION_TOOLS),
    "retrieval-memory": (MEMORY_INSTRUCTIONS, _RETRIEVAL_MEMORY_TOOLS),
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
            if jobs.task_group is not None:
                # Another server of this process already runs the jobs.
                yield _ServerState(jobs=jobs, task_group=jobs.task_group)
                return
            await jobs.mark_expired()
            try:
                async with anyio.create_task_group() as group:
                    jobs.task_group = group
                    yield _ServerState(jobs=jobs, task_group=group)
            finally:
                jobs.task_group = None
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
    """Return the evidence MCP server with the tools of its profile.

    The lifespan connects the store once. The caller owns the store and
    closes it when the server exits.

    Args:
        store: The graph store to read. Each read uses the request deadline of
            the session that makes it as its timeout.
        embedder: Embeds queries for theme search. It is wrapped in a cache,
            so repeated queries embed once.
        settings: The profile of the server, and the scope, identity and output
            limits of sessions that do not declare their own. Stdio and in-memory
            clients use these.
        vector_store: Optional external vector store.
        retrieval_settings: Retrieval configuration for theme search. A Relate
            store fills unset fields from its project file. None starts with
            session settings.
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
    sessions = sessions or SessionRegistry(store, settings)
    cached_embedder = CachedEmbedder(embedder)
    jobs = jobs or JobManager(store)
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
    instructions, menu = _PROFILES[settings.profile]
    server = MCPServer(
        name=_SERVER_NAME,
        version=__version__,
        instructions=instructions,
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
    register_retrieval_tools(
        server,
        store,
        cached_embedder,
        sessions,
        vector_store=vector_store,
        reranker=reranker,
        retrieval_settings=retrieval,
    )
    for name in _PROFILES["full"][1] - menu:
        server.remove_tool(name)

    return server
