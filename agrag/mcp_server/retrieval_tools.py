"""The five read-only tools of the retrieval profile, served over MCP.

Each tool passes one call to the ``EvidenceReader`` of its session and returns the reply
text. The session remembers the documents and the original text that its replies show,
so that its task writes can record them.
"""

import logging
import re
from collections.abc import Awaitable, Iterable, Sequence
from typing import Annotated, Any, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from agrag.common.data_models.evidence import FetchStatus
from agrag.common.data_models.record_view import HandleKind, ReplyItem
from agrag.embedding.base import Embedder
from agrag.evidence import (
    ConnectionKind,
    EvidenceReader,
    EvidenceView,
    ReadError,
    SearchTarget,
    SourceWindow,
)
from agrag.evidence.contract import MAX_QUERY_CHARS
from agrag.evidence.fetch import fetch_evidence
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
_GET_STARTED = (
    "Get the guide and active schema. You may search alongside it. Finish a partial "
    "guide with its cursor. Reload if the server says the graph changed."
)
_SEARCH = (
    "Search entities, relationships and claims by default. Choose one target for more "
    "rows of that kind. Use passages to find original wording or fill a gap without a "
    "useful citation. Use within for one document."
)
_OPEN = (
    "Read known IDs together. E, R and C give full records. D lists passages. S gives "
    "cited words and P the passage. Use window for context around S. Check which items "
    "arrived."
)
_LIST_NEIGHBORS = (
    "Follow one step from known records. Use kind for claims, relationships, entities, "
    "sources or passages. Use relation for a schema label. Arrows retain their stored "
    "meaning."
)
_FIND_PATH = (
    "Find the shortest chains of stored relationships between two entities. Read each "
    "arrow as shown. A missing chain leaves claims and original sources to check."
)
_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
# Room for the status lines around the text of an operation.
_FRAME_BYTES = 1200
# The smallest reply size of the read tools, whatever the response limit.
_MIN_REPLY_BYTES = 4000
# A handle of a document, as it appears in the text of a reply.
_DOCUMENT_HANDLE = re.compile(r"\bD[1-9][0-9]{0,8}[a-z]{0,8}\b")

_Cursor = Annotated[
    str | None,
    Field(description="Continues an earlier reply of this tool. Give it alone."),
]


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
                max_bytes=_room(state.settings),
                vector_store=vector_store,
                reranker=reranker,
                retrieval_settings=retrieval_settings,
            )
        return state.evidence_reader

    @server.tool(
        name="agrag_get_started",
        annotations=_READ_ONLY,
        description=_GET_STARTED,
        structured_output=False,
    )
    async def get_started(ctx: Context[Any, Any], cursor: _Cursor = None) -> str:
        """Return the guide and the schema of the active graph."""
        return await _read(reader_of(ctx).get_started(cursor))

    @server.tool(
        name="agrag_search",
        annotations=_READ_ONLY,
        description=_SEARCH,
        structured_output=False,
    )
    async def search(
        ctx: Context[Any, Any],
        query: Annotated[
            str | None,
            Field(max_length=MAX_QUERY_CHARS, description="Words, a name or an id."),
        ] = None,
        target: Annotated[
            SearchTarget,
            Field(
                description=(
                    "graph gives entities, relationships and claims. Any other value "
                    "gives that kind only."
                )
            ),
        ] = "graph",
        within: Annotated[
            str | None, Field(description="A D id, to search only that document.")
        ] = None,
        cursor: _Cursor = None,
    ) -> str:
        """Search the chosen kinds of record independently."""
        reply = await _read(
            reader_of(ctx).search(query, target=target, within=within, cursor=cursor)
        )
        if remember_reads:
            _remember(
                sessions.state(ctx),
                reply.view,
                [group.text for group in reply.groups],
                [item for group in reply.groups for item in group.items],
            )
        if reply.nothing_known:
            raise ToolError(reply.text)
        return reply.text

    @server.tool(
        name="agrag_open",
        annotations=_READ_ONLY,
        description=_OPEN,
        structured_output=False,
    )
    async def open_ids(
        ctx: Context[Any, Any],
        ids: Annotated[
            list[str] | None, Field(description="Ids from any reply, or ev1: ids.")
        ] = None,
        scope: Annotated[
            SourceWindow | None,
            Field(
                description=(
                    "For S and P only. window adds one sentence on each side of an S. "
                    "passage gives the whole passage, previous and next the one beside "
                    "it. Without it, S gives the cited words and P the whole passage."
                )
            ),
        ] = None,
        cursor: _Cursor = None,
    ) -> str:
        """Open records and original text by id."""
        reply = await _read(reader_of(ctx).open_ids(ids, scope=scope, cursor=cursor))
        if remember_reads:
            state = sessions.state(ctx)
            _remember(state, reply.view, [reply.records.text], reply.records.items)
            await _keep_original_text(store, state, reply.records.items)
        return reply.text

    @server.tool(
        name="agrag_list_neighbors",
        annotations=_READ_ONLY,
        description=_LIST_NEIGHBORS,
        structured_output=False,
    )
    async def list_neighbors(
        ctx: Context[Any, Any],
        ids: Annotated[
            list[str] | None, Field(description="Ids from any reply.")
        ] = None,
        kind: Annotated[
            ConnectionKind | None,
            Field(description="List only this kind of linked record."),
        ] = None,
        relation: Annotated[
            str | None,
            Field(description="List only relationships of this type, as TYPE."),
        ] = None,
        cursor: _Cursor = None,
    ) -> str:
        """List the stored links of known records."""
        reply = await _read(
            reader_of(ctx).list_neighbors(
                ids, kind=kind, relation=relation, cursor=cursor
            )
        )
        if remember_reads:
            _remember(
                sessions.state(ctx),
                reply.view,
                [reply.records.text],
                reply.records.items,
            )
        return reply.text

    @server.tool(
        name="agrag_find_path",
        annotations=_READ_ONLY,
        description=_FIND_PATH,
        structured_output=False,
    )
    async def find_path(
        ctx: Context[Any, Any],
        start: Annotated[str | None, Field(description="The E id of one end.")] = None,
        end: Annotated[
            str | None, Field(description="The E id of the other end.")
        ] = None,
        cursor: _Cursor = None,
    ) -> str:
        """Find the shortest chains between two entities."""
        reply = await _read(reader_of(ctx).find_path(start, end, cursor=cursor))
        if remember_reads:
            _remember(
                sessions.state(ctx),
                reply.view,
                [reply.records.text],
                reply.records.items,
            )
        return reply.text


async def _read(operation: Awaitable[_ReplyT]) -> _ReplyT:
    """Await a call of the reader and raise its refusal as a tool error."""
    try:
        return await operation
    except ReadError as error:
        raise ToolError(str(error)) from None


def _remember(
    state: SessionState,
    view: EvidenceView,
    texts: Iterable[str],
    items: Iterable[ReplyItem],
) -> None:
    """Remember the documents that a delivered reply shows.

    A document shows through its D handle in the text. A row that names no handle
    for its documents lists them on its item instead.

    Args:
        state: The session that receives the documents.
        view: The view that gave the handles of the text.
        texts: The text of the delivered reply, one entry for each group.
        items: The delivered items of the reply.
    """
    for text in texts:
        for handle in _DOCUMENT_HANDLE.findall(text):
            address = view.address(handle)
            if address is not None and address.kind is HandleKind.DOCUMENT:
                state.read_document_keys.add(address.id)
    for item in items:
        state.read_document_keys.update(item.documents)


async def _keep_original_text(
    store: GraphStore, state: SessionState, items: Sequence[ReplyItem]
) -> None:
    """Keep the original text that an open call delivered, as fetch did.

    Every delivered piece counts as consulted, so a decision that read it is
    reviewed when the text changes. Only text delivered to its end is kept as
    fetched, which is what lets a decision cite it.

    The text is read again by its evidence id, so the session holds the same record
    that a fetch of it would give. A failed read is logged and keeps nothing, and the
    reply that showed the text is still returned.

    Args:
        store: The graph store to read.
        state: The session that keeps the outcomes.
        items: The items of the reply. Each names the text it delivered and, once
            that text reached its end, the evidence id that can be cited.
    """
    read_ids = list(
        dict.fromkeys(item.read_evidence_id for item in items if item.read_evidence_id)
    )
    if not read_ids:
        return
    complete = {item.evidence_id for item in items if item.evidence_id}
    settings = state.settings
    try:
        result = await fetch_evidence(
            store,
            read_ids,
            scope=settings.scope,
            timeout=settings.request_deadline_seconds,
        )
    except Exception:
        _LOGGER.exception("Reading the original text of an open call failed")
        return
    if any(outcome.text is None for outcome in result.outcomes):
        _LOGGER.error("Some original text of an open call could not be read")
    state.fetched_evidence.update(
        {
            outcome.evidence_id: outcome
            for outcome in result.outcomes
            if outcome.status is FetchStatus.OK and outcome.evidence_id in complete
        }
    )
    state.consulted_evidence.update(
        {
            (outcome.evidence_id, outcome.observed_activation_sequence): outcome
            for outcome in result.outcomes
            if outcome.text is not None
        }
    )


def _room(settings: McpServerSettings) -> int:
    """Return the bytes that the text of an operation may take.

    A response limit below ``_MIN_REPLY_BYTES`` does not lower the reply size of the
    read tools under that minimum.
    """
    reply = max(
        min(settings.max_reply_bytes, settings.max_response_chars), _MIN_REPLY_BYTES
    )
    return reply - _FRAME_BYTES
