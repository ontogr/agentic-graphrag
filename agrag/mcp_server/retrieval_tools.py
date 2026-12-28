"""The five read-only tools of the retrieval profile, served over MCP.

Each tool passes one call to the ``EvidenceReader`` of its session and returns the reply
text. The session remembers the documents and the original text that its replies show,
so that its task writes can record them.
"""

import logging
from collections.abc import Awaitable
from typing import Any, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from agrag.embedding.base import Embedder
from agrag.evidence import (
    EvidenceReader,
    PageReply,
    ReadError,
    keep_delivered_text,
    shown_document_keys,
)
from agrag.evidence.contract import (
    FIND_PATH_DESCRIPTION,
    FIND_PATH_TOOL,
    GET_STARTED_DESCRIPTION,
    GET_STARTED_TOOL,
    LIST_NEIGHBORS_DESCRIPTION,
    LIST_NEIGHBORS_TOOL,
    OPEN_DESCRIPTION,
    OPEN_TOOL,
    SEARCH_DESCRIPTION,
    SEARCH_TOOL,
    CursorArg,
    NeighborIdsArg,
    NeighborKindArg,
    NeighborRelationArg,
    OpenIdsArg,
    OpenScopeArg,
    PathEndArg,
    PathStartArg,
    SearchQueryArg,
    SearchTargetArg,
    WithinArg,
)
from agrag.evidence.rerank import Reranker
from agrag.graphdb.base import GraphStore
from agrag.mcp_server.sessions import SessionRegistry, SessionState
from agrag.mcp_server.settings import McpServerSettings
from agrag.retrieval.settings import RetrievalSettings
from agrag.vectordb.base import VectorStore


_LOGGER = logging.getLogger(__name__)
_ReplyT = TypeVar("_ReplyT")

RETRIEVAL_INSTRUCTIONS = (
    "Call agrag_get_started once unless the guide and schema are present. Start with "
    "graph search. Follow useful links or cited sources. Search passages for gaps or "
    "exact wording. You may load the guide and search together."
)
_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
# The smallest reply size of the read tools, whatever the response limit.
_MIN_REPLY_BYTES = 4000


def register_retrieval_tools(
    server: MCPServer,
    store: GraphStore,
    embedder: Embedder,
    sessions: SessionRegistry,
    *,
    vector_store: VectorStore | None,
    reranker: Reranker | None,
    retrieval_settings: RetrievalSettings,
    remember_reads: bool = False,
) -> None:
    """Register the five retrieval tools on a server.

    Args:
        server: The server that receives the tools.
        store: The graph store to read.
        embedder: Embeds questions and relation texts. It should cache them.
        sessions: Gives the scope, the limits and the reader of each session.
        vector_store: Optional external vector store of the passage search.
        reranker: Optional reranker of the passage search.
        retrieval_settings: Settings of the passage search.
        remember_reads: Whether a session keeps what its replies show. Task writes
            then record the documents, and an open call keeps the original text
            that it delivers as read. Only text delivered to its end can be cited.
    """

    def reader_of(ctx: Context[Any, Any]) -> EvidenceReader:
        """Return the reader of the session that sent the request.

        The first call of a session creates the reader from the session settings.
        """
        state = sessions.state(ctx)
        if state.evidence_reader is None:
            state.evidence_reader = EvidenceReader(
                store,
                embedder,
                document_scope=state.settings.scope,
                timeout_seconds=state.settings.request_deadline_seconds,
                reply_bytes=_reply_bytes(state.settings),
                vector_store=vector_store,
                reranker=reranker,
                retrieval_settings=retrieval_settings,
            )
        return state.evidence_reader

    @server.tool(
        name=GET_STARTED_TOOL,
        annotations=_READ_ONLY,
        description=GET_STARTED_DESCRIPTION,
        structured_output=False,
    )
    async def get_started(ctx: Context[Any, Any], cursor: CursorArg = None) -> str:
        """Return the guide and the schema of the active graph."""
        reply = await _read(reader_of(ctx).get_started(cursor))
        return reply.text

    @server.tool(
        name=SEARCH_TOOL,
        annotations=_READ_ONLY,
        description=SEARCH_DESCRIPTION,
        structured_output=False,
    )
    async def search(
        ctx: Context[Any, Any],
        query: SearchQueryArg = None,
        target: SearchTargetArg = "graph",
        within: WithinArg = None,
        cursor: CursorArg = None,
    ) -> str:
        """Search the chosen kinds of record independently."""
        reply = await _read(
            reader_of(ctx).search(query, target=target, within=within, cursor=cursor)
        )
        if remember_reads:
            state = sessions.state(ctx)
            state.read_document_keys.update(
                shown_document_keys(
                    reply.view,
                    [group.text for group in reply.groups],
                    [item for group in reply.groups for item in group.items],
                )
            )
        if reply.nothing_known:
            raise ToolError(reply.text)
        return reply.text

    @server.tool(
        name=OPEN_TOOL,
        annotations=_READ_ONLY,
        description=OPEN_DESCRIPTION,
        structured_output=False,
    )
    async def open_ids(
        ctx: Context[Any, Any],
        ids: OpenIdsArg = None,
        scope: OpenScopeArg = None,
        cursor: CursorArg = None,
    ) -> str:
        """Open records and original text by id."""
        reply = await _read(reader_of(ctx).open_ids(ids, scope=scope, cursor=cursor))
        if remember_reads:
            state = sessions.state(ctx)
            state.read_document_keys.update(
                shown_document_keys(
                    reply.view, [reply.records.text], reply.records.items
                )
            )
            await keep_delivered_text(
                store,
                reply.records.items,
                scope=state.settings.scope,
                timeout=state.settings.request_deadline_seconds,
                fetches=state.fetched_evidence,
                consulted=state.consulted_evidence,
            )
        return reply.text

    @server.tool(
        name=LIST_NEIGHBORS_TOOL,
        annotations=_READ_ONLY,
        description=LIST_NEIGHBORS_DESCRIPTION,
        structured_output=False,
    )
    async def list_neighbors(
        ctx: Context[Any, Any],
        ids: NeighborIdsArg = None,
        kind: NeighborKindArg = None,
        relation: NeighborRelationArg = None,
        cursor: CursorArg = None,
    ) -> str:
        """List the stored links of known records."""
        reply = await _read(
            reader_of(ctx).list_neighbors(
                ids, kind=kind, relation=relation, cursor=cursor
            )
        )
        if remember_reads:
            _remember_page(sessions.state(ctx), reply)
        return reply.text

    @server.tool(
        name=FIND_PATH_TOOL,
        annotations=_READ_ONLY,
        description=FIND_PATH_DESCRIPTION,
        structured_output=False,
    )
    async def find_path(
        ctx: Context[Any, Any],
        start: PathStartArg = None,
        end: PathEndArg = None,
        cursor: CursorArg = None,
    ) -> str:
        """Find the shortest chains between two entities."""
        reply = await _read(reader_of(ctx).find_path(start, end, cursor=cursor))
        if remember_reads:
            _remember_page(sessions.state(ctx), reply)
        return reply.text


async def _read(operation: Awaitable[_ReplyT]) -> _ReplyT:
    """Await a call of the reader and raise its refusal as a tool error."""
    try:
        return await operation
    except ReadError as error:
        raise ToolError(str(error)) from None


def _remember_page(state: SessionState, reply: PageReply) -> None:
    """Remember the documents that a reply of a record list shows."""
    state.read_document_keys.update(
        shown_document_keys(reply.view, [reply.records.text], reply.records.items)
    )


def _reply_bytes(settings: McpServerSettings) -> int:
    """Return the bytes that the text of a read reply may take, status lines included.

    A response limit below ``_MIN_REPLY_BYTES`` does not lower the reply size of the
    read tools under that minimum.
    """
    return max(
        min(settings.max_reply_bytes, settings.max_response_chars), _MIN_REPLY_BYTES
    )
