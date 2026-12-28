"""Read the five retrieval operations from one view of the graph.

An ``EvidenceReader`` holds the view that gives its short ids. Each call answers from
that view, and the reader replaces the view when the graph changed. The reader keeps
no other state, so a caller decides what to remember from the replies.
"""

import asyncio
import logging
import secrets
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from agrag.common.data_models.discovery import DiscoveryRoute
from agrag.common.data_models.document_run import DocumentRunState
from agrag.common.data_models.evidence import EvidenceCoverage
from agrag.common.data_models.record_view import (
    HandleKind,
    ItemStatus,
    RecordGroup,
    RecordReply,
    SourceScope,
)
from agrag.cypher.document_runs import unfinished_run_keys_query
from agrag.embedding.base import Embedder
from agrag.embedding.cached import CachedEmbedder
from agrag.evidence.contract import (
    DEFAULT_REPLY_BYTES,
    DEFAULT_REQUEST_DEADLINE_SECONDS,
    ConnectionKind,
    SearchTarget,
    SourceWindow,
)
from agrag.evidence.cursors import SearchCursorError
from agrag.evidence.delivery import Block, deliver
from agrag.evidence.grouped import search_records
from agrag.evidence.guide import started_text
from agrag.evidence.links import list_connections
from agrag.evidence.paths import find_paths
from agrag.evidence.record_text import counted
from agrag.evidence.records import open_records
from agrag.evidence.rerank import Reranker
from agrag.evidence.view import (
    Continuation,
    EvidenceView,
    ViewChangedError,
    check_view,
    open_view,
)
from agrag.graphdb.base import GraphStore
from agrag.retrieval.settings import RetrievalSettings
from agrag.schema.errors import StoredSchemaMissingError
from agrag.vectordb.base import VectorStore


_LOGGER = logging.getLogger(__name__)
_ReplyT = TypeVar("_ReplyT")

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
_SOURCE_KINDS = (HandleKind.SPAN, HandleKind.PASSAGE)
# Rows of each group in a search of the graph, and in a search of one kind.
_ROWS, _ROWS_OF_ONE_KIND = 10, 40
# Records that one list of links loads for a reply. The size can keep it to fewer.
_LINKS_TOGETHER = 100
# Consonants only, so that the end of an id is never a word.
_TAG_LETTERS = "bcdfghjkmnpqrstvwxz"
_TAG_LENGTH = 4
_ATTEMPTS = 3
_NAMED_UNFINISHED = 5
# Room for the status lines around the text of an operation.
_FRAME_BYTES = 1200


@dataclass(frozen=True)
class PageReply:
    """A reply that lists records, with the view that its ids belong to.

    Attributes:
        view: The view that the reply belongs to.
        text: The reply as shown to a caller, with its status line.
        records: The delivered records of the reply.
    """

    view: EvidenceView
    text: str
    records: RecordReply


@dataclass(frozen=True)
class SearchReply:
    """The groups of a search, with the view that their ids belong to.

    Attributes:
        view: The view that the groups belong to.
        text: The reply as shown to a caller. When nothing is known, it is the
            reason, and the caller should raise it as an error.
        groups: The groups in their order.
        nothing_known: Whether no kind of record could be searched.
    """

    view: EvidenceView
    text: str
    groups: list[RecordGroup]
    nothing_known: bool


class ReadError(Exception):
    """A call that the reader cannot answer. The message says what to do."""


class GraphReadError(ReadError):
    """A call that failed because the graph could not be read."""


class EvidenceReader:
    """Answer retrieval calls from one view of the graph.

    The reader is bound to one document scope and one set of limits, so a caller
    creates one reader for each session or run.
    """

    def __init__(
        self,
        store: GraphStore,
        embedder: Embedder,
        *,
        document_scope: frozenset[str],
        timeout_seconds: float = DEFAULT_REQUEST_DEADLINE_SECONDS,
        reply_bytes: int = DEFAULT_REPLY_BYTES,
        vector_store: VectorStore | None = None,
        reranker: Reranker | None = None,
        retrieval_settings: RetrievalSettings | None = None,
    ) -> None:
        """Bind the reader to a store, a scope and the limits of its replies.

        Args:
            store: The graph store to read.
            embedder: Embeds questions and relation texts. A plain embedder is
                wrapped in a ``CachedEmbedder``.
            document_scope: Keys of the documents that the caller may read.
            timeout_seconds: The timeout of each read of the graph.
            reply_bytes: The bytes of one reply, status lines included.
            vector_store: Optional external vector store of the passage search.
            reranker: Optional reranker of the passage search.
            retrieval_settings: Settings of the passage search. Defaults to the
                default settings.
        """
        self._store = store
        self._embedder = (
            embedder
            if isinstance(embedder, CachedEmbedder)
            else CachedEmbedder(embedder)
        )
        self._document_scope = document_scope
        self._timeout_seconds = timeout_seconds
        self._max_bytes = reply_bytes - _FRAME_BYTES
        self._vector_store = vector_store
        self._reranker = reranker
        self._retrieval_settings = retrieval_settings or RetrievalSettings()
        self._view: EvidenceView | None = None
        self._lock = asyncio.Lock()

    async def get_started(self, cursor: str | None = None) -> PageReply:
        """Return the guide and the schema of the active graph, one part at a time.

        Args:
            cursor: The cursor of an earlier part. Omit it for the first part.

        Returns:
            The part of the guide and schema, with the status that says whether more
            follows.

        Raises:
            ReadError: The call cannot be answered.
        """

        async def run(view: EvidenceView) -> RecordReply:
            start = (
                Continuation("started", (), 0, 0, "")
                if cursor is None
                else view.resume("started", cursor)
            )
            lines = started_text(view).split("\n")
            await check_view(view, view_id=view.view_id, scope=self._document_scope)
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
                max_bytes=self._max_bytes,
                cursor=cursor,
            )

        view, reply, state_line = await self._answer(run)
        return PageReply(
            view,
            _guide_page(view, reply, continued=cursor is not None, state=state_line),
            reply,
        )

    async def search(
        self,
        query: str | None = None,
        *,
        target: SearchTarget = "graph",
        within: str | None = None,
        cursor: str | None = None,
    ) -> SearchReply:
        """Search the chosen kinds of record independently.

        Args:
            query: Words, a name or an id. Omit it with a cursor.
            target: The kinds of record to search. ``graph`` gives entities,
                relationships and claims, and any other value gives that kind only.
            within: A D id, to search only that document.
            cursor: The cursor of an earlier search. Give it alone.

        Returns:
            The groups of the search, one for each kind, with their status.

        Raises:
            ReadError: The call cannot be answered.
        """
        _require_one(cursor, "query", query, within=within)

        async def run(view: EvidenceView) -> list[RecordGroup]:
            return await search_records(
                view,
                self._embedder,
                query,
                view_id=view.view_id,
                scope=self._document_scope,
                routes=_ROUTES[target],
                within=within,
                rows=_ROWS if target == "graph" else _ROWS_OF_ONE_KIND,
                max_bytes=self._max_bytes,
                cursor=cursor,
                vector_store=self._vector_store,
                reranker=self._reranker,
                settings=self._retrieval_settings,
            )

        view, groups, state_line = await self._answer(run)
        return _search_reply(view, groups, state=state_line)

    async def open_ids(
        self,
        ids: Sequence[str] | None = None,
        *,
        scope: SourceWindow | None = None,
        cursor: str | None = None,
    ) -> PageReply:
        """Open records and original text by id.

        Args:
            ids: Ids from any reply, or ``ev1:`` ids. Omit them with a cursor.
            scope: For S and P only. ``window`` adds one sentence on each side of an
                S. ``passage`` gives the whole passage, and ``previous`` and ``next``
                the passage beside it. Without it, S gives the cited words and P the
                whole passage.
            cursor: The cursor of an earlier reply. Give it alone.

        Returns:
            The records of the reply, with its status.

        Raises:
            ReadError: The call cannot be answered.
        """
        _require_one(cursor, "ids", ids, scope=scope)

        async def run(view: EvidenceView) -> RecordReply:
            return await open_records(
                view,
                ids or (),
                view_id=view.view_id,
                scope=self._document_scope,
                source_scope=SourceScope(scope) if scope else None,
                max_bytes=self._max_bytes,
                cursor=cursor,
            )

        view, reply, state_line = await self._answer(run)
        return PageReply(
            view,
            _page("agrag_open", reply, state=state_line),
            reply,
        )

    async def list_neighbors(
        self,
        ids: Sequence[str] | None = None,
        *,
        kind: ConnectionKind | None = None,
        relation: str | None = None,
        cursor: str | None = None,
    ) -> PageReply:
        """List the stored links of known records.

        Args:
            ids: Ids from any reply. Omit them with a cursor.
            kind: List only this kind of linked record.
            relation: List only relationships of this type, as TYPE.
            cursor: The cursor of an earlier reply. Give it alone.

        Returns:
            The linked records of the reply, with its status.

        Raises:
            ReadError: The call cannot be answered.
        """
        _require_one(cursor, "ids", ids, kind=kind, relation=relation)

        async def run(view: EvidenceView) -> RecordReply:
            return await list_connections(
                view,
                ids or (),
                view_id=view.view_id,
                scope=self._document_scope,
                kinds=[_KINDS[kind]] if kind else None,
                relation_type=relation,
                limit=_LINKS_TOGETHER,
                max_bytes=self._max_bytes,
                cursor=cursor,
            )

        view, reply, state_line = await self._answer(run)
        return PageReply(
            view,
            _page("agrag_list_neighbors", reply, state=state_line),
            reply,
        )

    async def find_path(
        self,
        start: str | None = None,
        end: str | None = None,
        *,
        cursor: str | None = None,
    ) -> PageReply:
        """Find the shortest chains between two entities.

        Args:
            start: The E id of one end. Give it with ``end``, or use a cursor.
            end: The E id of the other end.
            cursor: The cursor of an earlier reply. Give it alone.

        Returns:
            The chains of the reply, with its status.

        Raises:
            ReadError: The call cannot be answered.
        """
        _require_one(cursor, "start and end", start and end, start=start, end=end)

        async def run(view: EvidenceView) -> RecordReply:
            return await find_paths(
                view,
                start,
                end,
                view_id=view.view_id,
                scope=self._document_scope,
                seconds=self._timeout_seconds,
                max_bytes=self._max_bytes,
                cursor=cursor,
            )

        view, reply, state_line = await self._answer(run)
        return PageReply(
            view,
            _page("agrag_find_path", reply, state=state_line),
            reply,
        )

    def evidence_id_of(self, handle: str) -> str | None:
        """Return the evidence id of an S or P handle of the current view.

        Args:
            handle: A handle of this reader. A handle of an earlier view, or of any
                other kind of record, has no evidence id. A handle of a row that was
                cut from a reply has one, so check the reply text to know whether a
                caller saw it.

        Returns:
            The ``ev1:`` id of the span or passage, or None.
        """
        if self._view is None:
            return None
        address = self._view.address(handle)
        if address is None or address.kind not in _SOURCE_KINDS:
            return None
        return address.id

    async def _answer(
        self, run: Callable[[EvidenceView], Awaitable[_ReplyT]]
    ) -> tuple[EvidenceView, _ReplyT, str]:
        """Run an operation on the current view, replacing the view after a change.

        Returns:
            The view that the reply belongs to, the reply, and the first line of the
            reply, which says what the reply covers.

        Raises:
            ReadError: The call cannot be answered. The message says what to do.
        """
        try:
            for attempt in range(_ATTEMPTS):
                view = await self._current_view()
                try:
                    reply = await run(view)
                except ViewChangedError:
                    await self._replace_view(view)
                else:
                    rows = await self._store.execute_read(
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
                raise ReadError(
                    "This cursor belongs to another tool. Use it with the tool that "
                    "gave it."
                ) from None
            raise ReadError(
                "This cursor cannot be continued. It is not from this session, or what "
                "is open to you changed. Repeat the first call without a cursor."
            ) from None
        except StoredSchemaMissingError:
            raise ReadError(
                "The graph has no schema yet, so it holds no records to read."
            ) from None
        except ValueError as error:
            raise ReadError(str(error)) from None
        except Exception:
            _LOGGER.exception("A retrieval tool failed")
            raise GraphReadError(
                "The graph could not be read. Nothing is known from this call. Try it "
                "again."
            ) from None
        raise GraphReadError("The documents keep changing. Try the call again.")

    async def _current_view(self) -> EvidenceView:
        """Return the view of the reader, which its first call opens."""
        async with self._lock:
            if self._view is None:
                self._view = await open_view(
                    self._store,
                    scope=self._document_scope,
                    tag="".join(
                        secrets.choice(_TAG_LETTERS) for _ in range(_TAG_LENGTH)
                    ),
                    timeout=self._timeout_seconds,
                )
            return self._view

    async def _replace_view(self, old: EvidenceView) -> None:
        """Open a view of the present state, unless another call already did."""
        async with self._lock:
            if self._view is old:
                self._view = await open_view(
                    self._store,
                    scope=self._document_scope,
                    after=old,
                    timeout=self._timeout_seconds,
                )


def _require_one(cursor: str | None, name: str, value: Any, **others: Any) -> None:
    """Refuse a call that gives a cursor with other arguments, or nothing to do."""
    if cursor is not None and (value or any(others.values())):
        raise ReadError(
            "Give the cursor alone. It already stands for the other arguments."
        )
    if cursor is None and not value:
        raise ReadError(f"Give {name}, or the cursor of an earlier reply.")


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


def _search_reply(
    view: EvidenceView, groups: list[RecordGroup], *, state: str
) -> SearchReply:
    """Return the groups of a search, each with its own continuation.

    Args:
        view: The view that the groups belong to.
        groups: The groups in their order.
        state: The first line of the reply.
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
        return SearchReply(
            view,
            f"Nothing is known from this search, because {reason}.\n\n{body}",
            groups,
            nothing_known=True,
        )
    status = (
        f"Status: Incomplete, because {reason}. Each group names what is missing."
        if failed
        else "Status: Every search ran. Each group says whether more follows."
    )
    return SearchReply(
        view,
        f"{state}\n{status}\n\n{body}",
        groups,
        nothing_known=False,
    )
