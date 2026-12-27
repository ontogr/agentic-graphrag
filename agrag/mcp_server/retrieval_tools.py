"""The five read-only tools of the retrieval profile, and the guide they start with.

Each tool passes one call to an operation of ``agrag.evidence`` and writes its reply
as one text with the status first. The ids in the text belong to a view of the graph
that one session holds. A view that no longer shows the present state is replaced
before anything is returned from it.
"""

import logging
import re
import secrets
from collections.abc import Awaitable, Callable, Iterable, Sequence
from importlib.resources import files
from typing import Annotated, Any, Literal, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from agrag.common.data_models.discovery import DiscoveryRoute
from agrag.common.data_models.document_run import DocumentRunState
from agrag.common.data_models.evidence import EvidenceCoverage, FetchStatus
from agrag.common.data_models.graph_schema import EntityType, RelationType
from agrag.common.data_models.record_view import (
    HandleKind,
    ItemStatus,
    RecordGroup,
    RecordReply,
    ReplyItem,
    SourceScope,
)
from agrag.cypher.document_runs import unfinished_run_keys_query
from agrag.embedding.base import Embedder
from agrag.evidence import (
    EvidenceView,
    SearchCursorError,
    ViewChangedError,
    check_view,
    find_paths,
    list_connections,
    open_records,
    open_view,
    search_records,
)
from agrag.evidence.contract import MAX_QUERY_CHARS
from agrag.evidence.delivery import Block, deliver
from agrag.evidence.fetch import fetch_evidence
from agrag.evidence.record_text import counted
from agrag.evidence.rerank import Reranker
from agrag.evidence.view import Continuation
from agrag.graphdb.base import GraphStore
from agrag.mcp_server.sessions import SessionRegistry, SessionState
from agrag.mcp_server.settings import McpServerSettings
from agrag.retrieval.settings import RetrievalSettings
from agrag.schema.errors import StoredSchemaMissingError
from agrag.vectordb.base import VectorStore


_LOGGER = logging.getLogger(__name__)
_ReplyT = TypeVar("_ReplyT")

# Kept out of the skills folder, which the full profile serves as its skills.
_GUIDE = "retrieval_skills/agrag-retrieval/SKILL.md"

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
_ROUTES = {
    "graph": (
        DiscoveryRoute.ENTITIES,
        DiscoveryRoute.RELATIONS,
        DiscoveryRoute.CLAIMS,
    ),
    "entities": (DiscoveryRoute.ENTITIES,),
    "relationships": (DiscoveryRoute.RELATIONS,),
    "claims": (DiscoveryRoute.CLAIMS,),
    "passages": (DiscoveryRoute.PASSAGES,),
}
_KINDS = {
    "entities": HandleKind.ENTITY,
    "relationships": HandleKind.RELATIONSHIP,
    "claims": HandleKind.CLAIM,
    "passages": HandleKind.PASSAGE,
    "sources": HandleKind.SPAN,
}
# Rows of each group in a search of the graph, and in a search of one kind.
_ROWS, _ROWS_OF_ONE_KIND = 10, 40
# Records that one list of links loads for a reply. The size can keep it to fewer.
_LINKS_TOGETHER = 100
# Room for the status lines around the text of an operation.
_FRAME_BYTES = 1200
_NAMED_UNFINISHED = 5
# The smallest reply size of the read tools, whatever the response limit.
_MIN_REPLY_BYTES = 4000
# Consonants only, so that the end of an id is never a word.
_TAG_LETTERS = "bcdfghjkmnpqrstvwxz"
_TAG_LENGTH = 4
_ATTEMPTS = 3
# A handle of a document, as it appears in the text of a reply.
_DOCUMENT_HANDLE = re.compile(r"\bD[1-9][0-9]{0,8}[a-z]{0,8}\b")

_Cursor = Annotated[
    str | None,
    Field(description="Continues an earlier reply of this tool. Give it alone."),
]


def started_text(view: EvidenceView) -> str:
    """Return the guide with the schema of the graph that a view shows.

    The guide is the packaged retrieval skill without its frontmatter.

    A host that puts the guide into the context of a model before the first call uses
    this text, and ``agrag_get_started`` returns the same.
    """
    skill = files("agrag.mcp_server").joinpath(_GUIDE).read_text(encoding="utf-8")
    _, _, guide = skill.partition("\n---\n")
    schema = view.schema
    scope = "all documents" if view.resolved.all_documents else "the documents"
    return "\n".join(
        [
            guide.lstrip("\n"),
            f"## Active graph: {schema.name}, revision {view.revision[:8]}",
            "",
            f"Every reply covers {scope} open to you, {len(view.documents)} now. "
            "These are all types of the graph. A type can have no record that is open "
            "to you.",
            "",
            "Entity types",
            *(_entity_type(item) for item in schema.entities),
            "",
            "Relationship types, with the types of the left and right entity. Read a "
            "meaning from left to right.",
            *(_relation_type(item) for item in schema.relations),
        ]
    )


def _entity_type(item: EntityType) -> str:
    """Return the line of one entity type."""
    parents = f" (a kind of {', '.join(item.parents)})" if item.parents else ""
    fields = f" Fields: {', '.join(item.properties)}." if item.properties else ""
    return f"- {item.label}{parents}: {item.description}{fields}"


def _relation_type(item: RelationType) -> str:
    """Return the line of one relationship type with its patterns."""
    arrow = "←─→" if item.symmetric else "──→"
    patterns = ", ".join(f"{left} {arrow} {right}" for left, right in item.patterns)
    ways = " Holds both ways." if item.symmetric else ""
    return f"- {item.label}: {item.description} {patterns}.{ways}"


def register_retrieval_tools(  # noqa: PLR0915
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
        sessions: Gives the scope, the limits and the view of each session.
        vector_store: Optional external vector store of the passage search.
        reranker: Optional reranker of the passage search.
        retrieval_settings: Settings of the passage search.
        remember_reads: Whether a session keeps what its replies show. Task writes
            then record the documents, and an open call keeps the original text
            that it delivers as read. Only text delivered to its end can be cited.
    """

    async def answer(
        ctx: Context[Any, Any],
        run: Callable[[EvidenceView, McpServerSettings], Awaitable[_ReplyT]],
    ) -> tuple[EvidenceView, _ReplyT, str]:
        """Run an operation on the current view of the session.

        Returns:
            The view that the reply belongs to, the reply, and the first line of the
            reply, which says what the reply covers.

        Raises:
            ToolError: The call cannot be answered. The message says what to do.
        """
        state = sessions.state(ctx)
        try:
            for attempt in range(_ATTEMPTS):
                view = await _current_view(store, state)
                try:
                    reply = await run(view, state.settings)
                except ViewChangedError:
                    await _replace_view(store, state, view)
                else:
                    rows = await store.execute_read(
                        unfinished_run_keys_query(),
                        {
                            "document_keys": sorted(view.documents),
                            "complete": str(DocumentRunState.COMPLETE),
                        },
                        timeout=view.timeout,
                    )
                    unfinished = [str(row["document_key"]) for row in rows]
                    line = _state_line(view, changed=attempt > 0, unfinished=unfinished)
                    return view, reply, line
        except SearchCursorError as error:
            if error.reason == "different_search":
                raise ToolError(
                    "This cursor belongs to another tool. Use it with the tool that "
                    "gave it."
                ) from None
            raise ToolError(
                "This cursor cannot be continued. It is not from this session, or what "
                "is open to you changed. Repeat the first call without a cursor."
            ) from None
        except StoredSchemaMissingError:
            raise ToolError(
                "The graph has no schema yet, so it holds no records to read."
            ) from None
        except ValueError as error:
            raise ToolError(str(error)) from None
        except Exception:
            _LOGGER.exception("A retrieval tool failed")
            raise ToolError(
                "The graph could not be read. Nothing is known from this call. Try it "
                "again."
            ) from None
        raise ToolError("The documents keep changing. Try the call again.")

    @server.tool(
        name="agrag_get_started",
        annotations=_READ_ONLY,
        description=_GET_STARTED,
        structured_output=False,
    )
    async def get_started(ctx: Context[Any, Any], cursor: _Cursor = None) -> str:
        """Return the guide and the schema of the active graph."""

        async def run(view: EvidenceView, settings: McpServerSettings) -> RecordReply:
            start = (
                Continuation("started", (), 0, 0, "")
                if cursor is None
                else view.resume("started", cursor)
            )
            lines = started_text(view).split("\n")
            await check_view(view, view_id=view.view_id, scope=settings.scope)
            return deliver(
                view,
                start,
                [Block("guide", ItemStatus.OK, line) for line in lines[start.item :]],
                total=len(lines),
                head=lambda last: (
                    ""
                    if (start.item, last) == (0, len(lines))
                    else f"Lines {start.item + 1} to {last} of {len(lines)}."
                ),
                max_bytes=_room(settings),
                cursor=cursor,
            )

        view, reply, state_line = await answer(ctx, run)
        return _guide_page(view, reply, continued=cursor is not None, state=state_line)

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
            Literal["graph", "entities", "relationships", "claims", "passages"],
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
        _require_one(cursor, "query", query, within=within)

        async def run(
            view: EvidenceView, settings: McpServerSettings
        ) -> list[RecordGroup]:
            return await search_records(
                view,
                embedder,
                query,
                view_id=view.view_id,
                scope=settings.scope,
                routes=_ROUTES[target],
                within=within,
                rows=_ROWS if target == "graph" else _ROWS_OF_ONE_KIND,
                max_bytes=_room(settings),
                cursor=cursor,
                vector_store=vector_store,
                reranker=reranker,
                settings=retrieval_settings,
            )

        view, groups, state_line = await answer(ctx, run)
        if remember_reads:
            _remember(
                sessions.state(ctx),
                view,
                [group.text for group in groups],
                [item for group in groups for item in group.items],
            )
        return _groups(groups, state=state_line)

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
            Literal["exact", "window", "passage", "previous", "next"] | None,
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
        _require_one(cursor, "ids", ids, scope=scope)

        async def run(view: EvidenceView, settings: McpServerSettings) -> RecordReply:
            return await open_records(
                view,
                ids or (),
                view_id=view.view_id,
                scope=settings.scope,
                source_scope=SourceScope(scope) if scope else None,
                max_bytes=_room(settings),
                cursor=cursor,
            )

        view, reply, state_line = await answer(ctx, run)
        if remember_reads:
            state = sessions.state(ctx)
            _remember(state, view, [reply.text], reply.items)
            await _keep_original_text(store, state, reply.items)
        return _page("agrag_open", reply, state=state_line)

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
            Literal["entities", "relationships", "claims", "passages", "sources"]
            | None,
            Field(description="List only this kind of linked record."),
        ] = None,
        relation: Annotated[
            str | None,
            Field(description="List only relationships of this type, as TYPE."),
        ] = None,
        cursor: _Cursor = None,
    ) -> str:
        """List the stored links of known records."""
        _require_one(cursor, "ids", ids, kind=kind, relation=relation)

        async def run(view: EvidenceView, settings: McpServerSettings) -> RecordReply:
            return await list_connections(
                view,
                ids or (),
                view_id=view.view_id,
                scope=settings.scope,
                kinds=[_KINDS[kind]] if kind else None,
                relation_type=relation,
                limit=_LINKS_TOGETHER,
                max_bytes=_room(settings),
                cursor=cursor,
            )

        view, reply, state_line = await answer(ctx, run)
        if remember_reads:
            _remember(sessions.state(ctx), view, [reply.text], reply.items)
        return _page("agrag_list_neighbors", reply, state=state_line)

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
        _require_one(cursor, "start and end", start and end, start=start, end=end)

        async def run(view: EvidenceView, settings: McpServerSettings) -> RecordReply:
            return await find_paths(
                view,
                start,
                end,
                view_id=view.view_id,
                scope=settings.scope,
                seconds=settings.request_deadline_seconds,
                max_bytes=_room(settings),
                cursor=cursor,
            )

        view, reply, state_line = await answer(ctx, run)
        if remember_reads:
            _remember(sessions.state(ctx), view, [reply.text], reply.items)
        return _page("agrag_find_path", reply, state=state_line)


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


def _require_one(cursor: str | None, name: str, value: Any, **others: Any) -> None:
    """Refuse a call that gives a cursor with other arguments, or nothing to do."""
    if cursor is not None and (value or any(others.values())):
        raise ToolError(
            "Give the cursor alone. It already stands for the other arguments."
        )
    if cursor is None and not value:
        raise ToolError(f"Give {name}, or the cursor of an earlier reply.")


async def _current_view(store: GraphStore, state: SessionState) -> EvidenceView:
    """Return the view of a session, which its first call opens."""
    async with state.evidence_lock:
        if state.evidence_view is None:
            state.evidence_view = await open_view(
                store,
                scope=state.settings.scope,
                tag="".join(secrets.choice(_TAG_LETTERS) for _ in range(_TAG_LENGTH)),
                timeout=state.settings.request_deadline_seconds,
            )
        return state.evidence_view


async def _replace_view(
    store: GraphStore, state: SessionState, old: EvidenceView
) -> None:
    """Open a view of the present state, unless another call already did."""
    async with state.evidence_lock:
        if state.evidence_view is old:
            state.evidence_view = await open_view(
                store,
                scope=state.settings.scope,
                after=old,
                timeout=state.settings.request_deadline_seconds,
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


def _state_line(
    view: EvidenceView, *, changed: bool, unfinished: Sequence[str] = ()
) -> str:
    """Return the line that says what a reply covers.

    Args:
        view: The view that the reply belongs to.
        changed: Whether the view was replaced for this call.
        unfinished: The keys of open documents whose run is not complete.
    """
    line = (
        f"Revision {view.revision[:8]}. "
        f"{counted(len(view.documents), 'document')} open to you."
    )
    if unfinished:
        shown = ", ".join(
            view.handle(HandleKind.DOCUMENT, key)
            for key in unfinished[:_NAMED_UNFINISHED]
        )
        more = len(unfinished) - _NAMED_UNFINISHED
        tail = f" and {more} more" if more > 0 else ""
        line += (
            f" Not fully saved: {shown}{tail}. "
            "Passages and records of these can be missing."
        )
    if view.resolved.unmatched:
        line += (
            f" {counted(len(view.resolved.unmatched), 'configured scope entry')} "
            "matched none."
        )
    if changed:
        line += " This changed since your last call, so earlier ids are refused."
    return line


def _continuation(tool: str, cursor: str) -> str:
    """Return how to get the rest of an answer."""
    return f'More follows: {tool} with {{"cursor": "{cursor}"}}.'


def _page(tool: str, reply: RecordReply, *, state: str) -> str:
    """Return a reply under the line with its status and its continuation."""
    status = (
        "Incomplete, because a part was not read. The text names it."
        if reply.coverage is EvidenceCoverage.INTERRUPTED
        else "Complete."
        if reply.next_cursor is None
        else ""
    )
    more = _continuation(tool, reply.next_cursor) if reply.next_cursor else ""
    line = " ".join(filter(None, ["Status:", status, more]))
    return f"{state}\n{line}\n\n{reply.text}"


def _guide_page(
    view: EvidenceView, reply: RecordReply, *, continued: bool, state: str
) -> str:
    """Return a part of the guide, with the status that says whether more follows.

    Args:
        view: The view that the reply belongs to.
        reply: The part of the guide that the reply holds.
        continued: Whether the call gave the cursor of an earlier part.
        state: The first line of the reply.
    """
    head = f"{state}\n"
    if reply.next_cursor is None:
        last = " This was the last part of the guide and schema." if continued else ""
        return f"{head}Status: Complete.{last}\n\n{reply.text}"
    call = f'agrag_get_started with {{"cursor": "{reply.next_cursor}"}}'
    next_line = view.resume("started", reply.next_cursor).item + 1
    return (
        f"{head}Status: NOT FINISHED. This reply holds only part of the guide and "
        "schema. The rest is missing here.\n"
        f"Do this next: call {call} and nothing else. Repeat until the status says "
        "Complete. Until then, a type that you do not see may be in a part that you "
        "have not read.\n\n"
        f"{reply.text}\n\n"
        f"THIS IS NOT THE END. Lines {next_line} to {reply.total} of {reply.total} "
        f"are still missing. Call {call} now."
    )


def _groups(groups: list[RecordGroup], *, state: str) -> str:
    """Return the groups of a search, each with its own continuation.

    Args:
        groups: The groups in their order.
        state: The first line of the reply.

    Raises:
        ToolError: No kind of record could be searched.
    """
    reason = next(
        (group.unavailable for group in groups if group.unavailable is not None),
        "a part of the search failed",
    )
    texts = []
    for group in groups:
        first, *rows = group.text.split("\n", 1)
        if group.next_cursor:
            first += f" {_continuation('agrag_search', group.next_cursor)}"
        texts.append("\n".join([first, *rows]))
    failed = [i for i in groups if i.coverage is EvidenceCoverage.INTERRUPTED]
    body = "\n\n".join(texts)
    if len(failed) == len(groups) and not any(group.searched for group in groups):
        raise ToolError(
            f"Nothing is known from this search, because {reason}.\n\n{body}"
        )
    status = (
        f"Status: Incomplete, because {reason}. Each group names what is missing."
        if failed
        else "Status: Every search ran. Each group says whether more follows."
    )
    return f"{state}\n{status}\n\n{body}"
