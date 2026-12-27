"""Search the four kinds of record at once and return one list of rows for each kind.

Every group is found by its own route, and no group is ranked against another. The
graph routes give several ranked lists. Their hits are joined by taking the first of
each list, then the second of each, in the order in which ``discover`` returns the
lists. A record that several lists found keeps its first place. No score is compared
and nothing is ranked anew. The passages keep the order of the passage search.
"""

import asyncio
import logging
from collections.abc import Awaitable, Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import zip_longest
from typing import Any, cast

from agrag.common.data_models.claim import ClaimRecord
from agrag.common.data_models.discovery import (
    DiscoveredEntity,
    DiscoveredRelation,
    DiscoveryRoute,
    DiscoveryStatus,
    RouteResult,
)
from agrag.common.data_models.evidence import (
    EvidenceCoverage,
    EvidenceSearchHit,
    EvidenceSearchResult,
    EvidenceSearchStatus,
)
from agrag.common.data_models.record_view import (
    HandleKind,
    ItemStatus,
    RecordGroup,
    RecordReply,
)
from agrag.common.data_models.scope import DocumentScope, parse_document_scope
from agrag.embedding.base import Embedder, EmbeddingUnavailableError
from agrag.evidence.cursors import SearchCursorError, digest
from agrag.evidence.delivery import Block, deliver, sent_size
from agrag.evidence.discovery import discover
from agrag.evidence.entities import visible_groups
from agrag.evidence.record_text import Record, record_rows, row_documents
from agrag.evidence.records import refusal
from agrag.evidence.rerank import Reranker
from agrag.evidence.search import search_evidence
from agrag.evidence.view import Continuation, EvidenceView, check_view
from agrag.retrieval.settings import RetrievalSettings
from agrag.vectordb.base import VectorStore


_LOGGER = logging.getLogger(__name__)
DEFAULT_GROUP_ROWS = 10
_GRAPH_ROUTES = (
    DiscoveryRoute.ENTITIES,
    DiscoveryRoute.RELATIONS,
    DiscoveryRoute.CLAIMS,
)
_NAMES = {
    DiscoveryRoute.ENTITIES: "Entities",
    DiscoveryRoute.RELATIONS: "Relationships",
    DiscoveryRoute.CLAIMS: "Claims",
    DiscoveryRoute.PASSAGES: "Passages",
}
_METHODS = {"exact": "exact name", "lexical": "words", "semantic": "meaning"}
_FAILED = "This part of the search failed, so nothing is known about it. Ask again."
_STOPPED = {
    EvidenceSearchStatus.EMPTY_SCOPE: "No document is open to this search.",
    EvidenceSearchStatus.INDEX_NOT_READY: (
        "The passage index is not ready, so nothing is known about the passages. "
        "Ask again later."
    ),
    EvidenceSearchStatus.FAILED: _FAILED,
}


@dataclass(frozen=True)
class _Request:
    """What one group is searched for. A cursor keeps it.

    Attributes:
        route: The kind of record.
        query: The question as it was given.
        document: The key of the only document to search, or None for the whole scope.
        inner: For passages, the cursor of the passage search that this page starts at.
        before: For passages, the number of rows before that page.
        rows: The most rows of each page of the group. None before the first page.
    """

    route: DiscoveryRoute
    query: str
    document: str | None
    inner: str | None = None
    before: int = 0
    rows: int | None = None


@dataclass(frozen=True)
class _Found:
    """What one route found.

    Attributes:
        records: The records in their order. For passages, one page of them.
        note: What the caller has to know about the search, or an empty text.
        whole: Whether every part of the route ran.
        searched: Whether the route ran at all.
        following: For passages, the cursor of the next page.
        unavailable: Why the embedder could not answer, when it said so.
        hits_complete: Whether every hit of the route is in ``records``, even when
            a part of the search failed. A failed rerank does not remove a hit.
    """

    records: Sequence[Record]
    note: str = ""
    whole: bool = True
    searched: bool = True
    following: str | None = None
    unavailable: str | None = None
    hits_complete: bool = False


async def search_records(
    view: EvidenceView,
    embedder: Embedder,
    query: str | None = None,
    *,
    view_id: str,
    scope: frozenset[str],
    routes: Iterable[DiscoveryRoute] = tuple(DiscoveryRoute),
    within: str | None = None,
    rows: int = DEFAULT_GROUP_ROWS,
    max_bytes: int | None = None,
    cursor: str | None = None,
    vector_store: VectorStore | None = None,
    reranker: Reranker | None = None,
    settings: RetrievalSettings | None = None,
) -> list[RecordGroup]:
    """Return rows of entities, relationships, claims and passages for one question.

    Every group has its own outcome and its own cursor. A group that fails or finds
    nothing leaves the others as they are. Each group gets an equal share of the room
    that the groups before it left.

    Args:
        view: The view that gives the handles.
        embedder: Embeds the question and the texts without a stored vector. See
            ``discover`` for the cache that it needs.
        query: The question, as it was asked.
        view_id: The view id of the caller.
        scope: Keys of the documents that the caller may read now.
        routes: The kinds of record to search.
        within: The handle of a document. Only its passages, and what they state, are
            then read by the search. None searches the whole scope.
        rows: The most rows of each group. A cursor keeps the number of its search.
        max_bytes: The most bytes of the text of all groups, as JSON sends it. None
            sets no limit.
        cursor: The ``next_cursor`` of one group of an earlier reply. It stands for the
            question, the kind and the document, so give none of them with it.
        vector_store: Optional external vector store of the passage search.
        reranker: Optional reranker of the passage search.
        settings: Settings of the passage search.

    Returns:
        One group for each route, or the one group that a cursor continues.

    Raises:
        ValueError: Not exactly one of ``query`` and ``cursor`` was given, ``within``
            names no document that can be searched alone, or a limit is too small.
        ViewChangedError: The view is another one, or what it shows changed.
        SearchCursorError: The cursor is not of this view and operation, or the
            records changed.
    """
    view.require(view_id, scope)
    if (cursor is None) != bool(query and query.strip()) or (cursor and within):
        raise ValueError("give either a query or a cursor")
    if rows <= 0:
        raise ValueError(f"rows must be positive, got {rows}")
    chosen = set(routes)
    if not chosen:
        raise ValueError("routes must name at least one kind of record")
    if cursor is not None:
        starts = [view.resume("search", cursor)]
    else:
        query = cast(str, query)
        document = _document(view, within) if within else None
        starts = [
            Continuation("search", (_Request(route, query, document),), 0, 0, "")
            for route in DiscoveryRoute
            if route in chosen
        ]
    starts = [
        replace(start, arguments=(replace(request, rows=request.rows or rows),))
        for start in starts
        for request in start.arguments
    ]
    requests: list[_Request] = [start.arguments[0] for start in starts]
    query, document = requests[0].query, requests[0].document
    searched = scope if document is None else frozenset({document})
    jobs: list[Awaitable[dict[DiscoveryRoute, _Found]]] = []
    if graph := [item.route for item in requests if item.route in _GRAPH_ROUTES]:
        jobs.append(
            _graph_groups(
                view, embedder, query, searched, graph, vector_store=vector_store
            )
        )
    if paged := [item for item in requests if item.route is DiscoveryRoute.PASSAGES]:
        jobs.append(
            _passages(
                view,
                embedder,
                paged[0],
                searched,
                vector_store=vector_store,
                reranker=reranker,
                settings=settings,
            )
        )
    found: dict[DiscoveryRoute, _Found] = {}
    for part in await asyncio.gather(*jobs):
        found |= part
    pages = [
        found[item.route].records[start.item : start.item + (item.rows or rows)]
        for start, item in zip(starts, requests, strict=True)
    ]
    if document is not None:
        await _show_as_in_view(view, [record for page in pages for record in page])
    await check_view(view, view_id=view_id, scope=scope)
    groups = []
    for number, (start, page) in enumerate(zip(starts, pages, strict=True)):
        used = sum(sent_size(group.text) for group in groups)
        left = len(starts) - number
        share = None if max_bytes is None else (max_bytes - used) // left
        groups.append(
            _group(
                view,
                start,
                found[start.arguments[0].route],
                page,
                max_bytes=share,
                cursor=cursor,
            )
        )
    return groups


def _document(view: EvidenceView, handle: str) -> str:
    """Return the key of the one document that a search is kept to.

    Raises:
        ValueError: The handle names no document, or its key would select others too.
    """
    address = view.address(handle)
    if address is None:
        raise ValueError(f"{handle}: {refusal(view, handle)[1]}")
    if address.kind is not HandleKind.DOCUMENT:
        raise ValueError(f"{handle} is not a document. Give a D id.")
    # A key such as ``notes/`` reads as a folder in a scope and would widen it.
    if parse_document_scope([address.id]) != DocumentScope(
        keys=frozenset({address.id})
    ):
        raise ValueError(f"{handle} cannot be searched alone. Search without it.")
    return address.id


async def _graph_groups(
    view: EvidenceView,
    embedder: Embedder,
    query: str,
    scope: frozenset[str],
    routes: Sequence[DiscoveryRoute],
    *,
    vector_store: VectorStore | None,
) -> dict[DiscoveryRoute, _Found]:
    """Return every record that the graph routes rank, once for each route."""
    result = await discover(
        view.store,
        embedder,
        query,
        scope=scope,
        routes=routes,
        limit=None,
        vector_store=vector_store,
        timeout=view.timeout,
    )
    return {route: _joined(getattr(result, route.value)) for route in routes}


def _joined(route: RouteResult[Any]) -> _Found:
    """Return the hits of all lists of a route, rank by rank, each record once."""
    unavailable = next(
        (item.unavailable for item in route.lists if item.unavailable is not None),
        None,
    )
    if route.status is DiscoveryStatus.EMPTY_SCOPE:
        note = _STOPPED[EvidenceSearchStatus.EMPTY_SCOPE]
        return _Found([], note, searched=False)
    if route.status in (DiscoveryStatus.FAILED, DiscoveryStatus.UNAVAILABLE):
        return _Found([], _FAILED, whole=False, searched=False, unavailable=unavailable)
    records: dict[str, Record] = {}
    for rank in zip_longest(*(item.hits for item in route.lists)):
        for hit in rank:
            if hit is not None:
                records.setdefault(_record_id(hit.record), hit.record)
    failed = [item for item in route.lists if item.status is DiscoveryStatus.FAILED]
    note = ""
    if failed:
        methods = dict.fromkeys(_METHODS[item.method] for item in failed)
        note = (
            f"A comparison by {' and by '.join(methods)} failed, so good matches "
            "can be missing or low."
        )
    return _Found(
        list(records.values()), note, whole=not failed, unavailable=unavailable
    )


def _record_id(record: Record) -> str:
    """Return the stored id of a record that a route found."""
    if isinstance(record, DiscoveredEntity):
        return record.entity_id
    if isinstance(record, DiscoveredRelation):
        return record.relation_id
    if isinstance(record, ClaimRecord):
        return record.claim_id
    return cast(EvidenceSearchHit, record).evidence_id


async def _passages(
    view: EvidenceView,
    embedder: Embedder,
    request: _Request,
    scope: frozenset[str],
    *,
    vector_store: VectorStore | None,
    reranker: Reranker | None,
    settings: RetrievalSettings | None,
) -> dict[DiscoveryRoute, _Found]:
    """Return one page of the passage search as it is."""
    try:
        result = await search_evidence(
            view.store,
            embedder,
            request.query,
            limit=request.rows or DEFAULT_GROUP_ROWS,
            cursor=request.inner,
            scope=scope,
            vector_store=vector_store,
            reranker=reranker,
            settings=settings,
            timeout=view.timeout,
        )
    except SearchCursorError:
        raise
    except EmbeddingUnavailableError as error:
        return {
            DiscoveryRoute.PASSAGES: _Found(
                [], _FAILED, whole=False, searched=False, unavailable=str(error)
            )
        }
    except Exception:
        _LOGGER.exception("The passage search raised")
        result = EvidenceSearchResult(status=EvidenceSearchStatus.FAILED)
    if result.status in _STOPPED:
        found = _Found(
            [],
            _STOPPED[result.status],
            whole=result.status is EvidenceSearchStatus.EMPTY_SCOPE,
            searched=False,
        )
        return {DiscoveryRoute.PASSAGES: found}
    notes = [
        f"The {failure.leg.value.replace('_', ' ')} step failed, so good matches "
        "can be missing or low."
        for failure in result.failures
    ]
    if result.coverage is EvidenceCoverage.CEILING:
        notes.append(
            "The search stopped at its limit of candidates, so other passages "
            "can match."
        )
    return {
        DiscoveryRoute.PASSAGES: _Found(
            result.hits,
            " ".join(notes),
            whole=not result.failures,
            following=result.next_cursor,
            hits_complete=result.coverage is not EvidenceCoverage.INTERRUPTED,
        )
    }


async def _show_as_in_view(view: EvidenceView, records: Iterable[Record]) -> None:
    """Give the entities of a narrower search the handles that the view gives them.

    One document can show a matched group by another member than the whole scope does.
    """
    ids: set[str] = set()
    for record in records:
        if isinstance(record, DiscoveredEntity):
            ids |= {record.entity_id, *record.shared_name_ids}
        elif isinstance(record, DiscoveredRelation):
            ids |= {record.source.entity_id, record.target.entity_id}
        elif isinstance(record, ClaimRecord):
            ids |= {item.entity_id for item in record.participants}
    if not ids:
        return
    groups = await visible_groups(
        view.store,
        sorted(ids),
        view.resolved,
        1,
        schema=view.schema,
        bodies=False,
        timeout=view.timeout,
    )
    view.show_as({i: group.entity_id for i, group in groups.items()})


def _group(
    view: EvidenceView,
    start: Continuation,
    found: _Found,
    page: Sequence[Record],
    *,
    max_bytes: int | None,
    cursor: str | None,
) -> RecordGroup:
    """Return one group with its heading, its outcome and its rows."""
    request: _Request = start.arguments[0]
    passages = request.route is DiscoveryRoute.PASSAGES
    name = _NAMES[request.route]
    if request.document is not None:
        name += f" in {view.handle(HandleKind.DOCUMENT, request.document)} only"
    note = f" {found.note}" if found.note else ""
    lines = record_rows(view, page, query=request.query)
    blocks = [
        Block(
            line.split()[0],
            ItemStatus.OK,
            line,
            documents=row_documents(view, record),
        )
        for line, record in zip(lines, page, strict=True)
    ]
    total = len(found.records)

    def head(last: int) -> str:
        if not found.searched:
            return f"{name}.{note}"
        if not total:
            return f"{name}. No match.{note}"
        first, last = (request.before + i for i in (start.item + 1, last))
        size = "" if passages else f" of {total} ranked"
        return f"{name}. Rows {first} to {last}{size}, best first.{note}"

    reply: RecordReply = deliver(
        view,
        start,
        blocks,
        total=total,
        head=head,
        max_bytes=max_bytes,
        cursor=cursor if start.content else None,
        state=digest([_record_id(record) for record in found.records]),
        interrupted=not found.whole,
    )
    following = reply.next_cursor
    if cursor and not found.searched:
        following = cursor
    elif following is None and found.following is not None:
        rest = _Request(
            request.route,
            request.query,
            request.document,
            found.following,
            request.before + total,
            request.rows,
        )
        following = view.keep(Continuation("search", (rest,), 0, 0, ""))
    return RecordGroup(
        route=request.route,
        searched=found.searched,
        unavailable=found.unavailable,
        hits_complete=found.hits_complete,
        **reply.model_dump(exclude={"next_cursor"}),
        next_cursor=following,
    )
