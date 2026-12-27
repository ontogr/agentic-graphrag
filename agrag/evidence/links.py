"""List the links of known records by handle, one row for each linked record.

Every call reads the graph again under the scope of the caller, and checks the view
after its reads. A cursor keeps the request and not the answer.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.claim import ClaimRecord
from agrag.common.data_models.discovery import DiscoveryStatus
from agrag.common.data_models.expansion import (
    Connection,
    ConnectionKind,
    EntityRef,
    Expansion,
    RecordKey,
    RecordKind,
    RelationshipRef,
    SourceRef,
)
from agrag.common.data_models.inspection import Inventory
from agrag.common.data_models.record_view import (
    HandleKind,
    ItemStatus,
    RecordAddress,
    RecordReply,
)
from agrag.evidence._shared import chunk_reference
from agrag.evidence.claims import read_claims
from agrag.evidence.cursors import digest
from agrag.evidence.delivery import Block, deliver
from agrag.evidence.discovery import check_types, entities_by_id, relations_by_id
from agrag.evidence.entities import VisibleGroup, visible_groups
from agrag.evidence.expand import expand_many
from agrag.evidence.fetch import fetch_evidence
from agrag.evidence.ids import (
    encode_evidence_id,
)
from agrag.evidence.record_text import (
    Record,
    counted,
    record_rows,
    row_documents,
)
from agrag.evidence.records import FAILED_TEXT, NOT_OPEN_TEXT, passages_of, refusal
from agrag.evidence.view import Continuation, EvidenceView, check_view


_LOGGER = logging.getLogger(__name__)

_RECORD_KINDS = {
    HandleKind.ENTITY: RecordKind.ENTITY,
    HandleKind.RELATIONSHIP: RecordKind.RELATIONSHIP,
    HandleKind.CLAIM: RecordKind.CLAIM,
    HandleKind.PASSAGE: RecordKind.PASSAGE,
}

# The connections that hold the links of a record, by the kind of the linked record.
_LINKS: dict[HandleKind, dict[HandleKind, list[ConnectionKind]]] = {
    HandleKind.ENTITY: {
        HandleKind.RELATIONSHIP: [ConnectionKind.ASSERTION],
        HandleKind.CLAIM: [ConnectionKind.PARTICIPANT, ConnectionKind.HOLDER],
        HandleKind.PASSAGE: [ConnectionKind.MENTION],
    },
    HandleKind.RELATIONSHIP: {
        HandleKind.ENTITY: [ConnectionKind.ENDPOINT],
        HandleKind.SPAN: [ConnectionKind.SUPPORT],
        HandleKind.PASSAGE: [ConnectionKind.SUPPORT],
    },
    HandleKind.CLAIM: {
        HandleKind.ENTITY: [ConnectionKind.PARTICIPANT, ConnectionKind.HOLDER],
        HandleKind.SPAN: [ConnectionKind.CLAIM],
        HandleKind.PASSAGE: [ConnectionKind.CLAIM],
    },
    HandleKind.PASSAGE: {
        HandleKind.ENTITY: [ConnectionKind.MENTION],
        HandleKind.RELATIONSHIP: [ConnectionKind.SUPPORT],
        HandleKind.CLAIM: [ConnectionKind.CLAIM],
        HandleKind.DOCUMENT: [ConnectionKind.DOCUMENT],
    },
    HandleKind.DOCUMENT: {HandleKind.PASSAGE: []},
}

_NAMES = {
    HandleKind.ENTITY: "entity",
    HandleKind.RELATIONSHIP: "relationship",
    HandleKind.CLAIM: "claim",
    HandleKind.SPAN: "source",
    HandleKind.PASSAGE: "passage",
    HandleKind.DOCUMENT: "document",
}

KIND_WORDS = {kind: counted(2, name).split()[1] for kind, name in _NAMES.items()}

# How a linked record is counted when its kind alone does not say what the link is.
_LINK_NAMES = {
    (HandleKind.ENTITY, HandleKind.CLAIM): "claim about it or held by it",
    (HandleKind.ENTITY, HandleKind.PASSAGE): "passage naming it",
    (HandleKind.PASSAGE, HandleKind.ENTITY): "entity named in it",
    (HandleKind.PASSAGE, HandleKind.RELATIONSHIP): "relationship stated in it",
    (HandleKind.PASSAGE, HandleKind.CLAIM): "claim made in it",
}


async def list_connections(
    view: EvidenceView,
    handles: Sequence[str] = (),
    *,
    view_id: str,
    scope: frozenset[str],
    kinds: Collection[HandleKind] | None = None,
    relation_type: str | None = None,
    limit: int | None = None,
    max_bytes: int | None = None,
    cursor: str | None = None,
) -> RecordReply:
    """Return one row for each record that the graph links to each given record.

    An entity links to relationships, claims and passages. A relationship or a claim
    links to entities, passages and the exact sources in them. A passage links to
    entities, relationships, claims and its document. A span gives the links of its
    passage. A document links to its passages in reading order.

    The answer has one group for each handle, in the order of ``handles``. A group
    starts with a line that names the record and counts its links, and that line is an
    item of its own. Rows come in a fixed order, by kind and then by id or in reading
    order. The order does not depend on ``limit`` or ``max_bytes``. The links say what
    is stored. They do not show that the documents say nothing else.

    Args:
        view: The view that gave the handles.
        handles: The records to start from. One that cannot be used gives its reason
            and does not stop the others.
        view_id: The view id that came with the handles or the cursor.
        scope: Keys of the documents that the caller may read now.
        kinds: The kinds of linked record to list. None lists every kind.
        relation_type: Lists only the relationships of this type.
        limit: The most items of the reply. None sets no limit.
        max_bytes: The most bytes of ``text``, as JSON sends it. None sets no limit.
        cursor: The ``next_cursor`` of an earlier reply. It stands for the handles, the
            kinds and the type, so give none of them with it. The limits can change.

    Returns:
        The rows, or the part of them that fits.

    Raises:
        ValueError: Not exactly one of ``handles`` and ``cursor`` was given, a type is
            given with other kinds than relationships, or a limit is too small.
        UnknownSchemaNameError: The schema has no such relation type.
        ViewChangedError: The view is another one, or what it shows changed.
        SearchCursorError: The cursor is not of this view and operation, or the rows
            changed.
    """
    view.require(view_id, scope)
    if bool(handles) == (cursor is not None) or (
        cursor and (kinds is not None or relation_type)
    ):
        raise ValueError("give either handles or a cursor")
    if limit is not None and limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")
    if cursor is None:
        chosen = None if kinds is None else tuple(HandleKind(kind) for kind in kinds)
        if relation_type:
            check_types(view.schema, [], [relation_type])
            if chosen not in (None, (HandleKind.RELATIONSHIP,)):
                raise ValueError("a relation type selects relationships only")
            chosen = (HandleKind.RELATIONSHIP,)
        start = Continuation("list", (tuple(handles), chosen, relation_type), 0, 0, "")
    else:
        start = view.resume("list", cursor)
    asked, chosen, relation_type = start.arguments
    origins = await _read_origins(view, asked, chosen, relation_type)
    entries = [
        (origin, row) for origin in origins for row in (None, *range(len(origin.rows)))
    ]
    end = len(entries) if limit is None else start.item + limit
    page = entries[start.item : end]
    loaded = await load_rows(
        view,
        list(
            dict.fromkeys(
                origin.rows[row]
                for origin, row in page
                if row is not None and origin.rows[row][0] is not HandleKind.SPAN
            )
        ),
    )
    await check_view(view, view_id=view_id, scope=scope)
    blocks = []
    for origin, row in page:
        if row is None:
            blocks.append(Block(origin.handle, origin.status, origin.text))
            continue
        kind, record_id = origin.rows[row]
        if kind is HandleKind.SPAN:
            source = origin.sources[record_id]
            [text] = record_rows(view, [source])
            blocks.append(
                Block(
                    text.split(",")[0],
                    ItemStatus.OK,
                    text,
                    documents=row_documents(view, source),
                )
            )
        else:
            note = origin.notes.get((kind, record_id), "")
            blocks.append(
                row_block(view, kind, record_id, loaded.get((kind, record_id)), note)
            )
    goes_on = ""
    if page and page[0][1] is not None:
        goes_on = f" Going on with the links of {page[0][0].name}."
    return deliver(
        view,
        start,
        blocks,
        total=len(entries),
        head=lambda last: (
            f"Lines {start.item + 1} to {last} of {len(entries)}.{goes_on}"
        ),
        max_bytes=max_bytes,
        cursor=cursor,
        state=digest([[origin.handle, origin.rows] for origin in origins]),
        interrupted=any(origin.failed for origin in origins),
    )


@dataclass(frozen=True)
class _Origin:
    """One asked record with its links.

    Attributes:
        handle: The handle as it was asked for.
        text: The line above its rows, which tells what the rows are.
        status: What happened to the record.
        name: The name and handle of the record whose links these are.
        rows: The kind and id of each linked record, in order.
        notes: What part a linked record has in the link.
        sources: The places behind the rows of kind ``SPAN``, by evidence id.
        failed: Whether a read of a kind of link failed, which a retry may fix.
    """

    handle: str
    text: str
    status: ItemStatus = ItemStatus.OK
    name: str = ""
    rows: list[tuple[HandleKind, str]] = field(default_factory=list)
    notes: dict[tuple[HandleKind, str], str] = field(default_factory=dict)
    sources: dict[str, SourceRef] = field(default_factory=dict)
    failed: bool = False


async def _read_origins(
    view: EvidenceView,
    asked: Sequence[str],
    chosen: Collection[HandleKind] | None,
    relation_type: str | None,
) -> list[_Origin]:
    """Return the links of every asked record, without the linked records."""
    addresses: dict[str, RecordAddress] = {}
    for handle in dict.fromkeys(asked):
        address = view.address(handle)
        if address is not None and address.kind is HandleKind.SPAN:
            address = RecordAddress(
                HandleKind.PASSAGE, address.passage_id or address.id
            )
        if address is not None:
            addresses[handle] = address

    def kinds_of(address: RecordAddress) -> list[HandleKind]:
        return [k for k in _LINKS[address.kind] if chosen is None or k in chosen]

    wanted = [
        address for address in dict.fromkeys(addresses.values()) if kinds_of(address)
    ]
    documents = [item for item in wanted if item.kind is HandleKind.DOCUMENT]
    records = [item for item in wanted if item.kind is not HandleKind.DOCUMENT]
    expanded, listed = await asyncio.gather(
        expand_many(
            view.store,
            [RecordKey(kind=_RECORD_KINDS[item.kind], id=item.id) for item in records],
            scope=view.scope,
            connections={
                _RECORD_KINDS[item.kind]: [
                    link for kind in kinds_of(item) for link in _LINKS[item.kind][kind]
                ]
                for item in records
            },
            timeout=view.timeout,
        ),
        asyncio.gather(
            *(passages_of(view, item.id) for item in documents),
            return_exceptions=True,
        ),
    )
    found = dict(zip(records, expanded, strict=True))
    passages = dict(zip(documents, listed, strict=True))

    origins: list[_Origin] = []
    first: dict[RecordAddress, str] = {}
    for handle in asked:
        address = addresses.get(handle)
        if address is None:
            status, text = refusal(view, handle)
            origins.append(_Origin(handle, f"{handle}  {text}", status))
        elif address in first:
            text = f"{handle}  Its links are those of {first[address]} above."
            origins.append(_Origin(handle, text, ItemStatus.REPEATED))
        elif not (kinds := kinds_of(address)):
            words = ", ".join(KIND_WORDS[kind] for kind in _LINKS[address.kind])
            text = f"{handle}  It has no links of this kind. It links to {words}."
            if address.kind is HandleKind.ENTITY:
                text += " Its relationships name the entity at the other end."
            origins.append(_Origin(handle, text))
        elif address.kind is HandleKind.DOCUMENT:
            origins.append(_document_origin(view, handle, address, passages[address]))
        else:
            origins.append(
                _origin(
                    view,
                    handle,
                    address,
                    found[address],
                    kinds=kinds,
                    relation_type=relation_type,
                )
            )
        if address is not None:
            first.setdefault(address, handle)
    return origins


def _document_origin(
    view: EvidenceView,
    handle: str,
    address: RecordAddress,
    chunks: list[Chunk] | BaseException,
) -> _Origin:
    """Return the passages of a document in reading order."""
    name = f"{view.documents[address.id].title} [{handle}]"
    if isinstance(chunks, BaseException):
        if not isinstance(chunks, Exception):
            raise chunks
        _LOGGER.error("Reading the passages of a document failed", exc_info=chunks)
        text = f"Links of {name}: none read. {_read_failed('passages')}"
        return _Origin(handle, text, ItemStatus.PARTIAL, name, failed=True)
    rows = [
        (HandleKind.PASSAGE, encode_evidence_id(chunk_reference(chunk)))
        for chunk in chunks
    ]
    text = f"Links of {name}: {counted(len(rows), 'passage')}, in reading order."
    return _Origin(handle, text, name=name, rows=rows)


def _origin(
    view: EvidenceView,
    handle: str,
    address: RecordAddress,
    found: Expansion,
    *,
    kinds: Sequence[HandleKind],
    relation_type: str | None,
) -> _Origin:
    """Return the links of one entity, relationship, claim or passage."""
    if found.status is DiscoveryStatus.UNAVAILABLE:
        return _Origin(handle, f"{handle}  {NOT_OPEN_TEXT}", ItemStatus.UNAVAILABLE)
    if found.record is None:
        text = f"{handle}  {_read_failed('links')}"
        return _Origin(handle, text, ItemStatus.FAILED, failed=True)
    shown = view.handle(address.kind, address.id)
    name = getattr(found.record, "name", "")
    label = f"{name} [{shown}]" if name else shown
    counts, unread_kinds = [], []
    broken = False
    rows: list[tuple[HandleKind, str]] = []
    notes: dict[tuple[HandleKind, str], str] = {}
    sources: dict[str, SourceRef] = {}
    for kind in kinds:
        links, unread = _connections(found, _LINKS[address.kind][kind])
        if unread is not None:
            unread_kinds.append((KIND_WORDS[kind], unread))
            broken |= unread.status is DiscoveryStatus.FAILED
            continue
        if relation_type:
            links = [item for item in links if _relation_type(item) == relation_type]
        if kind is HandleKind.SPAN:
            places = {i.evidence_id: i for link in links for i in link.sources}
            sources |= places
            ids = list(places)
        else:
            ids = list(dict.fromkeys(_linked_id(item, kind) for item in links))
            for item in links:
                key = (kind, _linked_id(item, kind))
                if (part := _part(item)) and part not in notes.get(key, ""):
                    notes[key] = f"{notes.get(key, '')} {part}"
        noun, _, rest = _LINK_NAMES.get((address.kind, kind), _NAMES[kind]).partition(
            " "
        )
        counts.append(f"{counted(len(ids), noun)} {rest}".strip())
        rows += [(kind, i) for i in ids]
    text = f"Links of {label}: {', '.join(counts) or 'none read'}."
    if shown != handle:
        text = f"{handle} lies in passage {shown}. {text}"
    missing = _unread_texts(unread_kinds)
    return _Origin(
        handle,
        " ".join([text, *missing]),
        ItemStatus.PARTIAL if missing else ItemStatus.OK,
        label,
        rows,
        notes,
        sources,
        broken,
    )


def _read_failed(what: str) -> str:
    """Return the sentence for links that could not be read."""
    return f"The read of its {what} failed. This is not a zero."


def _unread_texts(unread: Sequence[tuple[str, Inventory[Connection]]]) -> list[str]:
    """Return a sentence for each reason that links were not read.

    Kinds that are not read for the same reason share one sentence. A failed read
    keeps its own sentence.
    """
    texts = []
    by_reason: dict[str | None, list[str]] = {}
    for what, inventory in unread:
        if inventory.status is DiscoveryStatus.UNAVAILABLE:
            by_reason.setdefault(inventory.detail, []).append(what)
        else:
            texts.append(_read_failed(what))
    for detail, whats in by_reason.items():
        if len(whats) == 1:
            names = whats[0]
        else:
            names = f"{', '.join(whats[:-1])} and {whats[-1]}"
        texts.append(f"Its {names} are not read: {detail}. This is not a zero.")
    return texts


def _connections(
    found: Expansion, wanted: Sequence[ConnectionKind]
) -> tuple[list[Connection], Inventory[Connection] | None]:
    """Return the connections of some kinds, and the first inventory not read whole.

    The second value is None when every kind was read. An inventory that is
    ``unavailable`` is not read whole, so it adds no connections and no zero.
    """
    records = []
    for item in wanted:
        inventory = getattr(found, item.value)
        if inventory is None:
            return [], Inventory[Connection](status=DiscoveryStatus.FAILED)
        if inventory.status in (DiscoveryStatus.FAILED, DiscoveryStatus.UNAVAILABLE):
            return [], inventory
        records += inventory.records
    return records, None


def _linked_id(connection: Connection, kind: HandleKind) -> str:
    """Return the id of the linked record of one kind.

    The connection of an entity over a relation names the other entity as its target
    and the relation as its backing.
    """
    if kind is HandleKind.RELATIONSHIP and connection.backing:
        return connection.backing.id
    return connection.target.id


def _relation_type(connection: Connection) -> str | None:
    """Return the type of the relation that a connection runs over or leads to."""
    if isinstance(connection.target, RelationshipRef):
        return connection.target.relation_type
    return connection.stored_edge


def _part(connection: Connection) -> str:
    """Return the part that an entity has in a relation or a claim."""
    if connection.role is not None:
        if connection.orientation == "symmetric":
            return "It is one end, and the relationship holds both ways."
        side = "left" if connection.role == "source" else "right"
        return f"It is on the {side} of the arrow."
    if not isinstance(connection.target, EntityRef):
        return ""
    if connection.kind is ConnectionKind.HOLDER:
        return "It holds the claim."
    if connection.kind is ConnectionKind.PARTICIPANT:
        return "The claim is about it."
    return ""


async def load_rows(
    view: EvidenceView, page: Sequence[tuple[HandleKind, str]]
) -> dict[tuple[HandleKind, str], Record]:
    """Return the records of one page of rows. A failed read leaves its kind out."""

    async def shown(ids: Collection[str]) -> dict[str, VisibleGroup]:
        return await visible_groups(
            view.store,
            sorted(ids),
            view.resolved,
            1,
            schema=view.schema,
            bodies=False,
            current_only=True,
            timeout=view.timeout,
        )

    async def claims(ids: Sequence[str]) -> dict[str, ClaimRecord]:
        found = await read_claims(
            view.store, "id", ids, view.resolved, shown=shown, timeout=view.timeout
        )
        return {claim.claim_id: claim for claim in found}

    async def passages(ids: Sequence[str]) -> dict[str, Record]:
        # One read for each passage of the page.
        result = await fetch_evidence(
            view.store, ids, scope=view.scope, timeout=view.timeout
        )
        return {i.evidence_id: i for i in result.outcomes if i.text is not None}

    async def documents(ids: Sequence[str]) -> dict[str, Record]:
        return {i: view.documents[i] for i in ids if i in view.documents}

    readers: dict[HandleKind, Callable[[Sequence[str]], Awaitable[Mapping[str, Any]]]]
    readers = {
        HandleKind.ENTITY: lambda ids: entities_by_id(
            view.store, view.resolved, view.schema, view.timeout, ids
        ),
        HandleKind.RELATIONSHIP: lambda ids: relations_by_id(
            view.store, view.resolved, view.schema, view.timeout, ids
        ),
        HandleKind.CLAIM: claims,
        HandleKind.PASSAGE: passages,
        HandleKind.DOCUMENT: documents,
    }
    wanted: dict[HandleKind, list[str]] = defaultdict(list)
    for kind, record_id in page:
        wanted[kind].append(record_id)
    results = await asyncio.gather(
        *(readers[kind](ids) for kind, ids in wanted.items()), return_exceptions=True
    )
    loaded = {}
    for kind, result in zip(wanted, results, strict=True):
        if isinstance(result, Exception):
            _LOGGER.error("Reading rows of %s failed", kind.value, exc_info=result)
        elif isinstance(result, BaseException):
            raise result
        else:
            loaded |= {(kind, i): record for i, record in result.items()}
    return loaded


def row_block(
    view: EvidenceView,
    kind: HandleKind,
    record_id: str,
    record: Record | None,
    note: str = "",
) -> Block:
    """Return the row of one linked record, with its part in the link."""
    handle = view.handle(kind, record_id)
    if record is None:
        return Block(handle, ItemStatus.FAILED, f"{handle}  {FAILED_TEXT}")
    return Block(
        handle,
        ItemStatus.OK,
        f"{record_rows(view, [record])[0]}{note}",
        documents=row_documents(view, record),
    )
