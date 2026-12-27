"""Open records and list their links by handle, and deliver the answer in parts.

Every call reads the graph again under the scope of the caller, and checks the view
after its reads. A cursor keeps the request and not the answer.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Mapping, Sequence
from typing import Any, cast

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.evidence import (
    EvidenceLocation,
    FetchOutcome,
    FetchStatus,
    VersionStatus,
)
from agrag.common.data_models.expansion import (
    ConnectionKind,
    RecordKey,
    RecordKind,
)
from agrag.common.data_models.navigation import (
    NavigationItem,
    NavigationRelation,
    NavigationStatus,
)
from agrag.common.data_models.record_view import (
    HandleKind,
    ItemStatus,
    RecordAddress,
    RecordReply,
    SourceScope,
)
from agrag.common.text import sentence_spans
from agrag.cypher.evidence import passages_query
from agrag.evidence._shared import choose_chunk_set, stored_chunk
from agrag.evidence.claims import read_claim_sentences
from agrag.evidence.delivery import Block, deliver
from agrag.evidence.discovery import entities_by_id, relations_by_id
from agrag.evidence.expand import expand_many
from agrag.evidence.fetch import fetch_evidence
from agrag.evidence.ids import (
    MalformedEvidenceIdError,
    decode_evidence_id,
)
from agrag.evidence.navigate import navigate_document_tree
from agrag.evidence.record_text import (
    claim_text,
    document_text,
    entity_text,
    place,
    relation_text,
    row_documents,
)
from agrag.evidence.view import Continuation, EvidenceView, check_view, is_handle


_LOGGER = logging.getLogger(__name__)
FAILED_TEXT = "Not read. The read failed for now. Ask for it again."
NOT_OPEN_TEXT = "Not opened. No such id is open to you in this view."
_LASTING = "Lasting id:"
_SHORT_ITEM = 200
_SOURCES = (HandleKind.SPAN, HandleKind.PASSAGE)


async def open_records(
    view: EvidenceView,
    handles: Sequence[str] = (),
    *,
    view_id: str,
    scope: frozenset[str],
    source_scope: SourceScope | None = None,
    max_bytes: int | None = None,
    cursor: str | None = None,
) -> RecordReply:
    """Return the full stored record or the original text behind each handle.

    Handles of all kinds can be mixed. One that cannot be opened gives its reason and
    not stop the others. A record that is hidden from the caller gives the same
    answer as one that does not exist.

    An evidence id can stand in the place of a handle. It names original text of one
    version of a document and outlives the view, and the reply gives it a handle.

    Args:
        view: The view that gave the handles.
        handles: The handles or evidence ids to open, in the order of the answer.
        view_id: The view id that came with the handles or the cursor.
        scope: Keys of the documents that the caller may read now.
        source_scope: How much original text to return for spans and passages. None
            gives the exact words of a span and the whole of a passage. Other records
            ignore it and say so.
        max_bytes: The most bytes of ``text``, as JSON sends it. None sets no limit.
        cursor: The ``next_cursor`` of an earlier reply. It stands for the handles and
            the source scope, so give neither with it.

    Returns:
        The records, or the part of them that fits.

    Raises:
        ValueError: Not exactly one of ``handles`` and ``cursor`` was given, or the
            limit is too small to hold any text.
        ViewChangedError: The view is another one, or what it shows changed.
        SearchCursorError: The cursor is not of this view and operation, or the rest
            of the answer changed.
    """
    view.require(view_id, scope)
    if bool(handles) == (cursor is not None) or (cursor and source_scope):
        raise ValueError("give either handles or a cursor")
    if cursor is None:
        wanted = SourceScope(source_scope) if source_scope else None
        handles = await _with_handles(view, handles)
        start = Continuation("open", (tuple(handles), wanted), 0, 0, "")
    else:
        start = view.resume("open", cursor)
    asked, wanted = start.arguments
    # Few items are shorter than this, so a reply seldom has room for more of them.
    most = None if max_bytes is None else start.item + max_bytes // _SHORT_ITEM + 1
    rest = asked[start.item : most]
    addresses = {
        handle: address
        for handle in dict.fromkeys(rest)
        if (address := view.address(handle))
    }
    loaded = await _load_full(view, addresses, wanted)
    await check_view(view, view_id=view_id, scope=scope)
    first: dict[str, int] = {}
    for number, handle in enumerate(asked, start=1):
        first.setdefault(handle, number)
    blocks = []
    for number, handle in enumerate(rest, start=start.item + 1):
        if first[handle] < number:
            text = f"Same as item {first[handle]}."
            status = ItemStatus.REPEATED
        elif handle not in addresses:
            status, text = refusal(view, handle)
        else:
            status, text = _full_text(view, addresses[handle], loaded[handle], wanted)
        documents, evidence_id = _delivered_extras(
            view, addresses.get(handle), loaded.get(handle), status
        )
        blocks.append(
            Block(
                handle,
                status,
                f"{handle}  {text}",
                documents=documents,
                evidence_id=evidence_id,
            )
        )
    return deliver(
        view,
        start,
        blocks,
        total=len(asked),
        head=lambda last: f"Items {start.item + 1} to {last} of {len(asked)}.",
        max_bytes=max_bytes,
        cursor=cursor,
    )


async def _with_handles(view: EvidenceView, handles: Sequence[str]) -> list[str]:
    """Return the handles, with one in the place of each evidence id.

    The passage that holds a place in the text is looked up, so that the place can be
    widened. When it cannot be found, the place alone is opened.
    """
    lasting = []
    for item in dict.fromkeys(handles):
        try:
            decode_evidence_id(item)
        except MalformedEvidenceIdError:
            continue
        lasting.append(item)
    if not lasting:
        return list(handles)
    found = await expand_many(
        view.store,
        [RecordKey(kind=RecordKind.PASSAGE, id=item) for item in lasting],
        scope=view.scope,
        connections={},
        timeout=view.timeout,
    )
    given = {}
    for item, passage in zip(lasting, found, strict=True):
        passage_id = passage.record.id if passage.record else None
        given[item] = (
            view.handle(HandleKind.PASSAGE, item)
            if passage_id == item
            else view.handle(HandleKind.SPAN, item, passage_id)
        )
    return [given.get(item, item) for item in handles]


def refusal(view: EvidenceView, handle: str) -> tuple[ItemStatus, str]:
    """Return why a handle stands for nothing here, without a sign of hidden records."""
    if not is_handle(handle):
        return ItemStatus.MALFORMED, "Not opened. This is not an id from these tools."
    if view.is_earlier(handle):
        return (
            ItemStatus.STALE,
            "Not opened. This id is not of the current view. Copy ids whole, or find "
            "the record again.",
        )
    return ItemStatus.UNAVAILABLE, NOT_OPEN_TEXT


# Full records.


async def _load_full(
    view: EvidenceView,
    addresses: Mapping[str, RecordAddress],
    source_scope: SourceScope | None,
) -> dict[str, Any]:
    """Read what the text of each handle needs. A failed read gives its exception.

    Nothing is written here, so the order in which reads finish gives no handle.
    """
    by_kind: dict[HandleKind, dict[str, RecordAddress]] = defaultdict(dict)
    for handle, address in addresses.items():
        by_kind[address.kind][handle] = address
    jobs: list[tuple[list[str], Awaitable[Mapping[str, Any]]]] = []
    if entities := by_kind[HandleKind.ENTITY]:
        jobs.append((list(entities), _full_entities(view, entities)))
    if relations := by_kind[HandleKind.RELATIONSHIP]:
        jobs.append((list(relations), _full_relations(view, relations)))
    for handle, address in addresses.items():
        if address.kind is HandleKind.CLAIM:
            jobs.append(([handle], _full_claim(view, handle, address)))
        elif address.kind is HandleKind.DOCUMENT:
            jobs.append(([handle], _full_document(view, handle, address)))
        elif address.kind in _SOURCES:
            jobs.append(([handle], _original(view, handle, address, source_scope)))
    results = await asyncio.gather(*(job for _, job in jobs), return_exceptions=True)
    loaded: dict[str, Any] = {}
    for (handles, _), result in zip(jobs, results, strict=True):
        if isinstance(result, Exception):
            _LOGGER.error("Opening records failed", exc_info=result)
            loaded |= dict.fromkeys(handles, result)
        elif isinstance(result, BaseException):
            raise result
        else:
            loaded |= {handle: result.get(handle) for handle in handles}
    return loaded


async def _full_entities(
    view: EvidenceView, addresses: Mapping[str, RecordAddress]
) -> dict[str, Any]:
    """Return each visible entity with its links."""
    ids = [address.id for address in addresses.values()]
    found, links = await asyncio.gather(
        entities_by_id(view.store, view.resolved, view.schema, view.timeout, ids),
        expand_many(
            view.store,
            [RecordKey(kind=RecordKind.ENTITY, id=i) for i in ids],
            scope=view.scope,
            connections={
                RecordKind.ENTITY: [
                    ConnectionKind.ASSERTION,
                    ConnectionKind.PARTICIPANT,
                    ConnectionKind.HOLDER,
                    ConnectionKind.MENTION,
                ]
            },
            timeout=view.timeout,
        ),
    )
    return {
        handle: (found[address.id], linked)
        for (handle, address), linked in zip(addresses.items(), links, strict=True)
        if address.id in found
    }


async def _full_relations(
    view: EvidenceView, addresses: Mapping[str, RecordAddress]
) -> dict[str, Any]:
    """Return each visible relation."""
    found = await relations_by_id(
        view.store,
        view.resolved,
        view.schema,
        view.timeout,
        [address.id for address in addresses.values()],
    )
    return {handle: found.get(address.id) for handle, address in addresses.items()}


async def _full_claim(
    view: EvidenceView, handle: str, address: RecordAddress
) -> dict[str, Any]:
    """Return a claim with the sentences it cites."""
    return {
        handle: await read_claim_sentences(
            view.store, address.id, view.resolved, timeout=view.timeout
        )
    }


async def _full_document(
    view: EvidenceView, handle: str, address: RecordAddress
) -> dict[str, Any]:
    """Return a document with its passages."""
    return {handle: (view.documents[address.id], await passages_of(view, address.id))}


async def passages_of(view: EvidenceView, document_key: str) -> list[Chunk]:
    """Return the current passages of a document, in reading order."""
    document = view.documents[document_key]
    rows = await view.store.execute_read(
        passages_query(by_chunk_id=False),
        {
            "wanted": [
                {
                    "document_node_id": document.node_id,
                    "content_hash_prefix": document.content_hash,
                }
            ]
        },
        timeout=view.timeout,
    )
    chunks = [
        row.chunk
        for row in choose_chunk_set([stored_chunk(row) for row in rows]) or []
        if row.closed_at is None
    ]
    return sorted(chunks, key=lambda chunk: (chunk.index, str(chunk.id)))


async def _original(
    view: EvidenceView,
    handle: str,
    address: RecordAddress,
    source_scope: SourceScope | None,
) -> dict[str, FetchOutcome | NavigationItem | ItemStatus | None]:
    """Return the passage or the span that a source handle and a scope ask for.

    A neighbour that does not exist gives ``ItemStatus.OK`` in place of a text.
    """
    passage_id = address.passage_id or address.id
    if source_scope in (SourceScope.PREVIOUS, SourceScope.NEXT):
        found = await navigate_document_tree(
            view.store,
            passage_id,
            NavigationRelation(source_scope.value),
            scope=view.scope,
            limit=1,
            timeout=view.timeout,
        )
        if found.status is NavigationStatus.FAILED:
            raise RuntimeError(found.detail)
        if found.status is NavigationStatus.NO_MATCH:
            return {handle: ItemStatus.OK}
        return {handle: found.items[0] if found.items else None}
    exact = source_scope in (None, SourceScope.EXACT)
    outcome = await _fetch(view, address.id if exact else passage_id)
    return {handle: outcome}


async def _fetch(view: EvidenceView, evidence_id: str) -> FetchOutcome | None:
    """Return stored text, or None when none is visible.

    Raises:
        RuntimeError: The read failed.
    """
    result = await fetch_evidence(
        view.store, [evidence_id], scope=view.scope, timeout=view.timeout
    )
    [outcome] = result.outcomes
    if outcome.status is FetchStatus.FAILED:
        raise RuntimeError(outcome.detail)
    return outcome if outcome.text is not None else None


def _delivered_extras(
    view: EvidenceView,
    address: RecordAddress | None,
    loaded: Any,
    status: ItemStatus,
) -> tuple[tuple[str, ...], str | None]:
    """Return the documents and the printed evidence id of one delivered item.

    Original text prints the evidence id of the passage or span that it shows. A
    navigation item prints the id of the neighbouring passage instead.
    """
    if address is None or status not in (ItemStatus.OK, ItemStatus.PARTIAL):
        return (), None
    if address.kind in (HandleKind.ENTITY, HandleKind.CLAIM):
        return row_documents(view, loaded[0]), None
    if address.kind is HandleKind.RELATIONSHIP:
        return row_documents(view, loaded), None
    if address.kind not in _SOURCES or isinstance(loaded, ItemStatus):
        return (), None
    if isinstance(loaded, NavigationItem):
        return (), loaded.evidence_id
    return (), address.id


def _full_text(
    view: EvidenceView,
    address: RecordAddress,
    loaded: Any,
    source_scope: SourceScope | None,
) -> tuple[ItemStatus, str]:
    """Return the text of one opened record."""
    if isinstance(loaded, Exception):
        return ItemStatus.FAILED, FAILED_TEXT
    if loaded is None:
        return ItemStatus.UNAVAILABLE, NOT_OPEN_TEXT
    if address.kind in _SOURCES:
        return _original_text(view, address, loaded, source_scope)
    whole = True
    match address.kind:
        case HandleKind.ENTITY:
            entity, links = loaded
            text, whole = entity_text(view, entity, links)
        case HandleKind.RELATIONSHIP:
            text = relation_text(view, loaded)
        case HandleKind.CLAIM:
            text = claim_text(view, *loaded)
        case _:
            text = document_text(view, *loaded)
    if source_scope:
        text += (
            f"\nScope {source_scope.value} was not used here. It applies to S and P "
            "ids only."
        )
    return (ItemStatus.OK if whole else ItemStatus.PARTIAL), text


def _original_text(
    view: EvidenceView,
    address: RecordAddress,
    loaded: FetchOutcome | NavigationItem | ItemStatus,
    source_scope: SourceScope | None,
) -> tuple[ItemStatus, str]:
    """Return original text with its place."""
    if isinstance(loaded, ItemStatus):
        # Only a read of a neighbouring passage gives a status or a navigation item.
        wanted = cast(SourceScope, source_scope).value
        return loaded, f"There is no {wanted} passage in this version of the document."
    if isinstance(loaded, NavigationItem):
        wanted = cast(SourceScope, source_scope).value
        handle = view.handle(HandleKind.PASSAGE, loaded.evidence_id)
        return ItemStatus.OK, (
            f"The {wanted} passage is {handle}, {place(view, loaded)}. "
            f'Original text.\n"{loaded.text}"\n{_LASTING} {loaded.evidence_id}'
        )
    span = address.kind is HandleKind.SPAN
    text, note, location = loaded.text or "", "", loaded.location
    if source_scope is SourceScope.WINDOW:
        if span:
            text, location = _window(loaded, address.id)
            note = " With the sentence before and the one after, where they exist."
        else:
            note = " A passage id names no sentence, so this is the whole passage."
    elif source_scope is SourceScope.PASSAGE and span:
        note = " This is the whole passage."
    if loaded.version_status is VersionStatus.EARLIER_INGEST:
        note += " It is of an earlier version of the document."
    where = place(view, loaded, location)
    if span:
        passage_id = address.passage_id or address.id
        where += f", in passage {view.handle(HandleKind.PASSAGE, passage_id)}"
    if loaded.partial:
        return ItemStatus.PARTIAL, (
            f"{where}. Original text. Only this part of the named place is stored."
            f'\n"{text}"\n{_LASTING} {address.id}'
        )
    return ItemStatus.OK, (
        f'{where}. Original text.{note}\n"{text}"\n{_LASTING} {address.id}'
    )


def _window(passage: FetchOutcome, span_id: str) -> tuple[str, EvidenceLocation]:
    """Return the sentences that hold a span, with one more on each side.

    The text of a passage can start with headings that its offsets do not count.
    """
    text, location = passage.text or "", passage.location
    span = decode_evidence_id(span_id)
    if (
        location is None
        or location.char_start is None
        or location.char_end is None
        or span.char_start is None
        or span.char_end is None
    ):
        return text, location or EvidenceLocation()
    shift = len(text) - location.char_end
    first, last = span.char_start + shift, span.char_end + shift
    sentences = sentence_spans(text)
    held = [
        number
        for number, (start, end) in enumerate(sentences)
        if start < last and first < end
    ]
    if not held:
        return text, location
    start = min(first, sentences[max(held[0] - 1, 0)][0])
    end = max(last, sentences[min(held[-1] + 1, len(sentences) - 1)][1])
    return text[start:end], EvidenceLocation(
        char_start=max(start - shift, location.char_start), char_end=end - shift
    )
