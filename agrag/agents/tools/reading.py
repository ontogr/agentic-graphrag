"""Reading tools of the evidence agent: the five reader calls and theme search.

The tools answer from one ``EvidenceReader``, so a run shares one view of the graph
and its short ids. A refused call returns its reason as the tool text. A failed read
of the graph raises, so the open workflow steps of the run fail.
"""

import json
from collections.abc import Awaitable
from typing import Any, TypeVar

from langchain_core.tools import BaseTool, tool

from agrag.agents.middleware import RunState, record_event_or_flag
from agrag.agents.tracing import tool_span_context
from agrag.common.data_models.evidence import EvidenceCoverage
from agrag.common.data_models.task import EventKind
from agrag.embedding.base import Embedder
from agrag.evidence import (
    EvidenceReader,
    GraphReadError,
    PageReply,
    ReadError,
    keep_delivered_text,
    search_themes,
    shown_document_keys,
)
from agrag.evidence.contract import (
    DEFAULT_SUPPORT_LIMIT,
    DEFAULT_THEME_LIMIT,
    FIND_PATH_DESCRIPTION,
    FIND_PATH_TOOL,
    GET_STARTED_DESCRIPTION,
    GET_STARTED_TOOL,
    LIST_NEIGHBORS_DESCRIPTION,
    LIST_NEIGHBORS_TOOL,
    OPEN_DESCRIPTION,
    OPEN_TOOL,
    SEARCH_DESCRIPTION,
    SEARCH_THEMES,
    SEARCH_THEMES_TOOL,
    SEARCH_TOOL,
    CursorArg,
    NeighborIdsArg,
    NeighborKindArg,
    NeighborRelationArg,
    OpenIdsArg,
    OpenScopeArg,
    PathEndArg,
    PathStartArg,
    Query,
    SearchQueryArg,
    SearchTargetArg,
    SupportLimit,
    ThemeLimit,
    WithinArg,
    validation_message,
)
from agrag.evidence.rerank import Reranker
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory
from agrag.retrieval.settings import RetrievalSettings
from agrag.vectordb.base import VectorStore


_ReplyT = TypeVar("_ReplyT")
_HEALTHY_THEME_SEARCH = {"ok", "no_match", "empty_scope"}


def make_reading_tools(  # noqa: PLR0915
    graph_store: GraphStore,
    embedder: Embedder,
    *,
    document_scope: frozenset[str],
    run_state: RunState,
    history: ConversationHistory | None = None,
    task_name: str | None = None,
    timeout: float,
    retrieval_settings: RetrievalSettings,
    reranker: Reranker | None = None,
    vector_store: VectorStore | None = None,
) -> tuple[list[BaseTool], EvidenceReader]:
    """Return the reading tools of one run, and the reader that answers them.

    The run state receives the documents that replies show, the original text that
    ``agrag_open`` delivers whole, and whether a read failed or a part was not read.

    Args:
        graph_store: The graph store to read.
        embedder: Embeds questions and relation texts.
        document_scope: Keys of the documents that the run may read.
        run_state: The run that keeps the documents and text its replies show.
        history: Optional history that notes the evidence ids of each open call on
            the task.
        task_name: The task that receives the notes. None writes no notes.
        timeout: The timeout of each read of the graph, in seconds.
        retrieval_settings: Settings of the passage and theme searches.
        reranker: Optional reranker of the passage search.
        vector_store: Optional external vector store of the searches.

    Returns:
        The six reading tools and the reader that they share. The reader gives the
        guide and schema for the system prompt.
    """
    reader = EvidenceReader(
        graph_store,
        embedder,
        document_scope=document_scope,
        timeout_seconds=timeout,
        vector_store=vector_store,
        reranker=reranker,
        retrieval_settings=retrieval_settings,
    )

    @tool(GET_STARTED_TOOL, description=GET_STARTED_DESCRIPTION)
    async def agrag_get_started(cursor: CursorArg = None, callbacks: Any = None) -> str:
        """Return the guide and the schema of the active graph."""
        with tool_span_context(callbacks):
            reply = await _refusal_or(reader.get_started(cursor), run_state)
            if isinstance(reply, str):
                return reply
            return reply.text

    agrag_get_started.handle_validation_error = validation_message

    @tool(SEARCH_TOOL, description=SEARCH_DESCRIPTION)
    async def agrag_search(  # noqa: PLR0917
        query: SearchQueryArg = None,
        target: SearchTargetArg = "graph",
        within: WithinArg = None,
        cursor: CursorArg = None,
        callbacks: Any = None,
    ) -> str:
        """Search the chosen kinds of record independently."""
        with tool_span_context(callbacks):
            reply = await _refusal_or(
                reader.search(query, target=target, within=within, cursor=cursor),
                run_state,
            )
            if isinstance(reply, str):
                return reply
            run_state.read_document_keys.update(
                shown_document_keys(
                    reply.view,
                    [group.text for group in reply.groups],
                    [item for group in reply.groups for item in group.items],
                )
            )
            if any(
                group.coverage is EvidenceCoverage.INTERRUPTED
                and not group.hits_complete
                for group in reply.groups
            ):
                run_state.retrieval_failed = True
            if reply.nothing_known:
                run_state.retrieval_failed = True
                raise RuntimeError(reply.text)
            return reply.text

    agrag_search.handle_validation_error = validation_message

    @tool(OPEN_TOOL, description=OPEN_DESCRIPTION)
    async def agrag_open(
        ids: OpenIdsArg = None,
        scope: OpenScopeArg = None,
        cursor: CursorArg = None,
        callbacks: Any = None,
    ) -> str:
        """Open records and original text by id."""
        with tool_span_context(callbacks):
            reply = await _refusal_or(
                reader.open_ids(ids, scope=scope, cursor=cursor), run_state
            )
            if isinstance(reply, str):
                return reply
            _record_page(run_state, reply)
            known = set(run_state.fetches)
            run_state.retrieval_failed |= await keep_delivered_text(
                graph_store,
                reply.records.items,
                scope=document_scope,
                timeout=timeout,
                fetches=run_state.fetches,
                consulted=run_state.consulted,
            )
            fetched = [i for i in run_state.fetches if i not in known]
            if history is not None and task_name is not None and fetched:
                await record_event_or_flag(
                    history,
                    task_name,
                    run_state,
                    EventKind.NOTE,
                    tool_name="fetched_evidence",
                    payload=json.dumps(fetched),
                )
            return reply.text

    agrag_open.handle_validation_error = validation_message

    @tool(LIST_NEIGHBORS_TOOL, description=LIST_NEIGHBORS_DESCRIPTION)
    async def agrag_list_neighbors(  # noqa: PLR0917
        ids: NeighborIdsArg = None,
        kind: NeighborKindArg = None,
        relation: NeighborRelationArg = None,
        cursor: CursorArg = None,
        callbacks: Any = None,
    ) -> str:
        """List the stored links of known records."""
        with tool_span_context(callbacks):
            reply = await _refusal_or(
                reader.list_neighbors(ids, kind=kind, relation=relation, cursor=cursor),
                run_state,
            )
            if isinstance(reply, str):
                return reply
            _record_page(run_state, reply)
            return reply.text

    agrag_list_neighbors.handle_validation_error = validation_message

    @tool(FIND_PATH_TOOL, description=FIND_PATH_DESCRIPTION)
    async def agrag_find_path(
        start: PathStartArg = None,
        end: PathEndArg = None,
        cursor: CursorArg = None,
        callbacks: Any = None,
    ) -> str:
        """Find the shortest chains between two entities."""
        with tool_span_context(callbacks):
            reply = await _refusal_or(
                reader.find_path(start, end, cursor=cursor), run_state
            )
            if isinstance(reply, str):
                return reply
            _record_page(run_state, reply)
            return reply.text

    agrag_find_path.handle_validation_error = validation_message

    @tool(SEARCH_THEMES_TOOL, description=SEARCH_THEMES)
    async def search_themes_tool(
        query: Query,
        limit: ThemeLimit = DEFAULT_THEME_LIMIT,
        support_limit: SupportLimit = DEFAULT_SUPPORT_LIMIT,
        callbacks: Any = None,
    ) -> str:
        """Find themes that span many documents, with their supporting passages."""
        with tool_span_context(callbacks):
            found = await search_themes(
                graph_store,
                embedder,
                query,
                scope=document_scope,
                limit=limit,
                support_limit=support_limit,
                vector_store=vector_store,
                settings=retrieval_settings,
                timeout=timeout,
            )
            run_state.retrieval_failed |= (
                found.status.value not in _HEALTHY_THEME_SEARCH or found.truncated
            )
            run_state.read_document_keys.update(
                passage.document_key
                for theme in found.themes
                for passage in theme.passages
            )
            run_state.shown_ids.update(
                passage.evidence_id
                for theme in found.themes
                for passage in theme.passages
            )
            return found.model_dump_json()

    search_themes_tool.handle_validation_error = validation_message

    tools = [
        agrag_get_started,
        agrag_search,
        agrag_open,
        agrag_list_neighbors,
        agrag_find_path,
        search_themes_tool,
    ]
    return tools, reader


async def _refusal_or(
    operation: Awaitable[_ReplyT], run_state: RunState
) -> _ReplyT | str:
    """Await a call of the reader, and return its refusal as the tool text.

    A failed read of the graph is not a refusal. The run records it as a failed
    retrieval, and the error raises, so the run fails the steps that it had open.
    """
    try:
        return await operation
    except GraphReadError:
        run_state.retrieval_failed = True
        raise
    except ReadError as error:
        return str(error)


def _record_page(run_state: RunState, reply: PageReply) -> None:
    """Record the documents that a reply shows, and whether a part was not read."""
    run_state.read_document_keys.update(
        shown_document_keys(reply.view, [reply.records.text], reply.records.items)
    )
    if reply.records.coverage is EvidenceCoverage.INTERRUPTED:
        run_state.retrieval_failed = True
