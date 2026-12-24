"""Read the immediate connections of entities, relations, claims and passages.

The operation takes one step from any number of records. Each kind of connection is
read once for all the records that need it, only when it is requested, and returned
whole in a fixed order for each record. The rules for what is visible are those of
inspection and discovery, and a passage keeps the neighbours that document
navigation gives it. The words of a passage are neither returned nor loaded.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from agrag.common.data_models.claim import CLAIM_ABOUT, HAS_CLAIM, ClaimRecord
from agrag.common.data_models.discovery import (
    DiscoveredRelation,
    DiscoveryStatus,
    RelationEndpoint,
    RelationSupport,
)
from agrag.common.data_models.entity_search import EntityKind, SupportingPassage
from agrag.common.data_models.evidence import (
    CONTENT_HASH_PREFIX_LENGTH,
    EvidenceKind,
    EvidenceReference,
    VersionStatus,
)
from agrag.common.data_models.expansion import (
    ClaimRef,
    Connection,
    ConnectionKind,
    Direction,
    DocumentRef,
    EntityRef,
    Expansion,
    PassageRef,
    RecordKey,
    RecordKind,
    RecordRef,
    RelationshipRef,
    SourceRef,
)
from agrag.common.data_models.inspection import Inventory
from agrag.common.data_models.structure import HAS_PART
from agrag.cypher.evidence import (
    adjacent_passages_query,
    chunk_mentions_query,
    passages_query,
)
from agrag.evidence._shared import (
    StoredChunk,
    choose_chunk_set,
    chunk_reference,
    resolve_document_scope,
    source_range,
    stored_chunk,
)
from agrag.evidence.claims import read_claims
from agrag.evidence.discovery import (
    Member,
    endpoints_of,
    other_names,
    read_members,
    read_relations,
    relations_by_id,
    stored_properties,
    without_mirrors,
)
from agrag.evidence.entities import (
    VisibleGroup,
    read_mentions,
    supporting_passage,
    visible_groups,
)
from agrag.evidence.ids import (
    MalformedEvidenceIdError,
    decode_evidence_id,
)
from agrag.evidence.inspection import (
    MALFORMED,
    NOT_VISIBLE,
    View,
    inventory_of,
    is_record_id,
)
from agrag.evidence.navigate import version_status_of
from agrag.graphdb.base import GraphStore
from agrag.schema.errors import StoredSchemaMissingError
from agrag.schema.stored import require_stored_schema


_LOGGER = logging.getLogger(__name__)
_MENTIONED_IN = "MENTIONED_IN"
_NEXT_CHUNK = "NEXT_CHUNK"


async def expand(
    store: GraphStore,
    record: RecordKey | RecordRef,
    *,
    scope: frozenset[str],
    connections: Collection[ConnectionKind] | None = None,
    direction: Direction = Direction.BOTH,
    timeout: float | None = None,
) -> Expansion:
    """Return the immediate connections of one record, one complete list a kind.

    An entity has ``assertion``, ``participant``, ``holder``, ``mention`` and
    ``member``. A relation has ``endpoint`` and ``support``. A claim has
    ``participant``, ``holder`` and ``claim``, which is its passage. A passage has
    ``mention``, ``support``, ``claim``, ``document``, ``previous`` and ``next``.

    Every record of a result can be passed back as ``record``, except a document. A
    record that may not be shown is left out without a sign, and asking for it
    gives the reply of a missing one.

    Args:
        store: The graph store to read.
        record: The record to start from.
        scope: Keys of the documents whose passages may be used.
        connections: The kinds to read. None reads every kind the record has.
        direction: Which asserted relations of an entity to return. A symmetric
            relation is returned for every direction. It changes no other kind.
        timeout: Timeout in seconds for each store read.

    Returns:
        The record and its connections. A kind that fails does not stop the others.

    Raises:
        ValueError: The record cannot be expanded, or does not have a requested kind.
    """
    [reply] = await expand_many(
        store,
        [record],
        scope=scope,
        connections=None if connections is None else {record.kind: connections},
        direction=direction,
        timeout=timeout,
    )
    return reply


async def expand_many(
    store: GraphStore,
    records: Sequence[RecordKey | RecordRef],
    *,
    scope: frozenset[str],
    connections: Mapping[RecordKind, Collection[ConnectionKind]] | None = None,
    direction: Direction = Direction.BOTH,
    timeout: float | None = None,
) -> list[Expansion]:
    """Return what ``expand`` returns for each record, with shared reads.

    Each connection is read once for all the records of a kind, and each entity once
    for the whole call. Nothing is kept after the call. A read that fails is reported
    by every record that needed it.

    Args:
        store: The graph store to read.
        records: The records to start from, of any kinds. A repeated one is read once.
        scope: Keys of the documents whose passages may be used.
        connections: The connections to read for each kind of record. A kind of record
            that is not listed gives the record alone. None reads every connection.
        direction: Which asserted relations of an entity to return.
        timeout: Timeout in seconds for each store read.

    Returns:
        One reply for each entry of ``records``, in the same order.

    Raises:
        ValueError: A record cannot be expanded, or does not have a requested kind.
    """
    direction = Direction(direction)
    kinds = {
        kind: _wanted(kind, connections)
        for kind in dict.fromkeys(r.kind for r in records)
    }
    ids = {
        kind: list(dict.fromkeys(r.id for r in records if r.kind is kind))
        for kind in kinds
    }
    asked = {
        kind: [i for i in ids[kind] if _KINDS[kind].well_formed(i)] for kind in kinds
    }
    malformed = Expansion(status=DiscoveryStatus.UNAVAILABLE, detail=MALFORMED)
    replies = {(kind, i): malformed for kind in kinds for i in ids[kind]}
    request = (
        await _open(store, scope, direction, timeout) if any(asked.values()) else None
    )
    if isinstance(request, _Request):
        found = await asyncio.gather(
            *(_expand_kind(request, _KINDS[k], asked[k], kinds[k]) for k in kinds)
        )
        for kind, expanded in zip(kinds, found, strict=True):
            replies |= {(kind, i): reply for i, reply in expanded.items()}
    elif request is not None:
        replies |= {(kind, i): request for kind in kinds for i in asked[kind]}
    return [replies[record.kind, record.id] for record in records]


def _wanted(
    kind: RecordKind,
    connections: Mapping[RecordKind, Collection[ConnectionKind]] | None,
) -> list[ConnectionKind]:
    """Return the connections to read for one kind of record.

    Raises:
        ValueError: The kind cannot be expanded, or lacks a requested connection.
    """
    if kind not in _KINDS:
        raise ValueError(f"a {kind.value} cannot be expanded")
    readers = _KINDS[kind].readers
    if connections is None:
        return list(readers)
    wanted = [ConnectionKind(item) for item in connections.get(kind, ())]
    if unknown := [item.value for item in wanted if item not in readers]:
        raise ValueError(
            f"{kind.value} has no connection {', '.join(unknown)}; it has "
            f"{', '.join(item.value for item in readers)}"
        )
    return list(dict.fromkeys(wanted))


# One request.


@dataclass(frozen=True)
class _Request(View):
    """The graph as one caller sees it during one call, with the entities read so far.

    Attributes:
        direction: Which asserted relations of an entity to return.
        unmatched: The scope entries that matched no document.
    """

    direction: Direction
    unmatched: list[str]
    _groups: dict[str, VisibleGroup | None] = field(default_factory=dict)
    _members: dict[str, Member] = field(default_factory=dict)
    _mentions: list[tuple[str, StoredChunk]] = field(default_factory=list)
    _mentions_of: set[str] = field(default_factory=set)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def groups(self, entity_ids: Collection[str]) -> dict[str, VisibleGroup]:
        """Return the visible group of each stored or resolved id, by that id."""
        async with self._lock:
            missing = sorted(set(entity_ids) - self._groups.keys())
            if missing:
                found = await visible_groups(
                    self.store,
                    missing,
                    self.resolved,
                    1,
                    schema=self.schema,
                    bodies=False,
                    current_only=True,
                    timeout=self.timeout,
                )
                members = {m for group in found.values() for m in group.member_ids}
                if unread := members - self._members.keys():
                    self._members.update(
                        await read_members(
                            self.store,
                            self.resolved,
                            self.timeout,
                            unread,
                            vectors=False,
                        )
                    )
                self._groups.update(dict.fromkeys(missing))
                for group in found.values():
                    self._groups.update(dict.fromkeys(group.member_ids, group))
                self._groups.update(found)
        return {i: group for i in entity_ids if (group := self._groups[i])}

    async def ends(self, stored_ids: Collection[str]) -> dict[str, RelationEndpoint]:
        """Return the visible entities that relations, claims or mentions name."""
        return endpoints_of(await self.groups(stored_ids), self._members)

    def member(self, stored_id: str) -> Member:
        """Return a member of a group that this request has read."""
        return self._members[stored_id]

    async def mentions(
        self, member_ids: Collection[str]
    ) -> list[tuple[str, StoredChunk]]:
        """Return the current passages of some members, in reading order.

        Every reader of a request asks for the same members, so one read serves all.
        """
        async with self._lock:
            if self._mentions_of != set(member_ids):
                self._mentions[:] = await read_mentions(
                    self.store,
                    sorted(member_ids),
                    self.resolved,
                    bodies=False,
                    timeout=self.timeout,
                )
                self._mentions_of.update(member_ids)
        return self._mentions


async def _open(
    store: GraphStore,
    scope: frozenset[str],
    direction: Direction,
    timeout: float | None,
) -> _Request | Expansion:
    """Return a new request, or the reply of every record when none can be read."""
    if not scope:
        return Expansion(status=DiscoveryStatus.EMPTY_SCOPE)
    unmatched: list[str] = []
    try:
        resolved = await resolve_document_scope(store, scope, timeout=timeout)
        unmatched = list(resolved.unmatched)
        if not resolved.all_documents and not resolved.node_ids:
            return Expansion(
                status=DiscoveryStatus.EMPTY_SCOPE, unmatched_scope=unmatched
            )
        schema = await require_stored_schema(store, timeout=timeout)
    except StoredSchemaMissingError as error:
        return Expansion(
            status=DiscoveryStatus.UNAVAILABLE,
            unmatched_scope=unmatched,
            detail=str(error),
        )
    except Exception as error:
        return _failed(error, unmatched)
    return _Request(store, schema, resolved, timeout, direction, unmatched)


def _failed(error: Exception, unmatched: list[str]) -> Expansion:
    """Return the reply for records that could not be read."""
    _LOGGER.error("Expansion failed", exc_info=error)
    return Expansion(
        status=DiscoveryStatus.FAILED,
        unmatched_scope=unmatched,
        detail=type(error).__name__,
    )


class AddressError(Exception):
    """An id of a visible document does not name one record. The message says why."""


_Links = Mapping[str, list[Connection]]


@dataclass(frozen=True)
class _Kind:
    """How the records of one kind are read.

    Attributes:
        find: Returns the public record and what the readers need for each visible id,
            or the error of an id that does not name one record.
        readers: The reader of each connection. It takes what ``find`` returned, by the
            id of the record, and returns the connections by the same id.
        well_formed: Whether a value can be an id of this kind.
    """

    find: Callable[
        [_Request, Sequence[str]],
        Awaitable[Mapping[str, tuple[RecordRef, Any] | AddressError]],
    ]
    readers: Mapping[
        ConnectionKind, Callable[[_Request, Mapping[str, Any]], Awaitable[_Links]]
    ]
    well_formed: Callable[[str], bool] = is_record_id


async def _expand_kind(
    request: _Request,
    kind: _Kind,
    record_ids: Sequence[str],
    wanted: Sequence[ConnectionKind],
) -> dict[str, Expansion]:
    """Find the records of one kind, then read each wanted connection once for all."""
    if not record_ids:
        return {}
    try:
        found = await kind.find(request, record_ids)
    except Exception as error:
        return dict.fromkeys(record_ids, _failed(error, request.unmatched))
    # Two ids can name one record.
    known = {
        item[0].id: item[1]
        for item in found.values()
        if not isinstance(item, AddressError)
    }
    inventories = dict(
        zip(
            wanted,
            await asyncio.gather(
                *(_read(request, kind, item, known) for item in wanted)
            ),
            strict=True,
        )
    )
    whole = {DiscoveryStatus.OK, DiscoveryStatus.EMPTY}
    replies = {}
    for record_id in record_ids:
        item = found.get(record_id)
        if item is None or isinstance(item, AddressError):
            replies[record_id] = Expansion(
                status=DiscoveryStatus.UNAVAILABLE,
                unmatched_scope=request.unmatched,
                detail=str(item) if item else NOT_VISIBLE,
            )
            continue
        record = item[0]
        fields: dict[str, Any] = {
            connection.value: by_id[record.id]
            for connection, by_id in inventories.items()
        }
        replies[record_id] = Expansion(
            status=DiscoveryStatus.OK
            if all(inventory.status in whole for inventory in fields.values())
            else DiscoveryStatus.PARTIAL,
            record=record,
            unmatched_scope=request.unmatched,
            **fields,
        )
    return replies


async def _read(
    request: _Request, kind: _Kind, connection: ConnectionKind, known: Mapping[str, Any]
) -> dict[str, Inventory[Connection]]:
    """Read one connection of many records, and report its failure as its own.

    Only a passage of the current version mentions, states or claims anything.
    """
    old = [
        i
        for i, item in known.items()
        if isinstance(item, _Passage)
        and connection in _STATED
        and item.ref.version_status is not VersionStatus.LATEST_INGEST
    ]
    read = {i: item for i, item in known.items() if i not in old}
    inventories = dict.fromkeys(
        old,
        Inventory[Connection](
            status=DiscoveryStatus.UNAVAILABLE, detail="the passage is not current"
        ),
    )
    try:
        links = await kind.readers[connection](request, read) if read else {}
    except Exception as error:
        _LOGGER.exception("Reading %s failed", connection.value)
        failure = Inventory[Connection](
            status=DiscoveryStatus.FAILED, detail=type(error).__name__
        )
        return inventories | dict.fromkeys(read, failure)
    return inventories | {i: inventory_of(links.get(i, [])) for i in read}


# References to records.


def _entity_ref(end: RelationEndpoint) -> EntityRef:
    """Return the entity that a stored relation, claim or mention names."""
    return EntityRef(
        id=end.entity_id,
        stored_id=end.stored_id,
        name=end.name,
        other_names=end.other_names,
        label=end.label,
    )


def _relation_ref(relation: DiscoveredRelation) -> RelationshipRef:
    """Return a stated relation without its passages."""
    return RelationshipRef(
        id=relation.relation_id,
        relation_type=relation.relation_type,
        meaning=relation.meaning,
        symmetric=relation.symmetric,
        mirror_id=relation.mirror_id,
        source=_entity_ref(relation.source),
        target=_entity_ref(relation.target),
        properties=relation.properties,
    )


def _claim_ref(claim: ClaimRecord) -> ClaimRef:
    """Return a claim without its passage."""
    return ClaimRef(
        id=claim.claim_id,
        text=claim.text,
        polarity=claim.polarity,
        modality=claim.modality,
        entity_ids=claim.entity_ids,
        holder_id=claim.holder_id,
        participants=claim.participants,
    )


def _passage_ref(
    passage: SupportingPassage,
    version_id: str | None,
    version_status: VersionStatus = VersionStatus.LATEST_INGEST,
) -> PassageRef:
    """Return a passage without its text. A supporting passage is always current."""
    return PassageRef(
        id=passage.evidence_id,
        document_key=passage.document_key,
        version_id=version_id,
        location=passage.location,
        heading_path=passage.heading_path,
        version_status=version_status,
    )


def _stored_passage_ref(stored: StoredChunk) -> PassageRef:
    """Return a stored chunk as a passage without its text."""
    return _passage_ref(
        supporting_passage(stored.chunk, stored.document_key),
        stored.version_id,
        version_status_of(stored),
    )


def _key(kind: RecordKind, record_id: str, stored_id: str | None = None) -> RecordKey:
    """Return the address of a record."""
    return RecordKey(kind=kind, id=record_id, stored_id=stored_id)


# Places in passages.


def _relation_source(support: RelationSupport) -> SourceRef:
    """Return where one passage states a relation."""
    return SourceRef(
        evidence_id=support.quote_source.evidence_id,
        exact=support.quote_source.exact,
        passage_id=support.evidence_id,
        document_key=support.document_key,
        version_id=support.version_id,
        quote=support.quote,
    )


def _claim_sources(claim: ClaimRecord) -> list[SourceRef]:
    """Return every place that a claim cites."""
    return [
        SourceRef(
            evidence_id=source.evidence_id,
            exact=source.exact,
            passage_id=claim.chunk_evidence_id,
            document_key=claim.document_key,
            version_id=claim.version_id,
        )
        for source in claim.sources
    ]


def _whole_passage(passage: PassageRef) -> SourceRef:
    """Return a passage as the source of a mention, whose exact place is not stored."""
    return SourceRef(
        evidence_id=passage.id,
        exact=False,
        passage_id=passage.id,
        document_key=passage.document_key,
        version_id=passage.version_id,
    )


# Entity.


def _owners(groups: Mapping[str, VisibleGroup]) -> dict[str, str]:
    """Return the shown id of the group that holds each member."""
    return {
        member_id: shown_id
        for shown_id, group in groups.items()
        for member_id in group.member_ids
    }


async def _find_entities(
    request: _Request, entity_ids: Sequence[str]
) -> dict[str, tuple[RecordRef, VisibleGroup]]:
    """Return the visible group of each entity."""
    return {
        entity_id: (
            EntityRef(
                id=group.entity_id,
                stored_id=group.entity_id,
                name=group.name,
                other_names=other_names(
                    group, {i: request.member(i) for i in group.member_ids}
                ),
                label=group.label,
                description=str(group.properties.get("description") or ""),
                properties=stored_properties(group),
                current=group.kind is EntityKind.SUPPORTED,
            ),
            group,
        )
        for entity_id, group in (await request.groups(entity_ids)).items()
    }


async def _assertions(request: _Request, groups: Mapping[str, VisibleGroup]) -> _Links:
    """Return the stated relations of the members, by id.

    A relation between two members runs both ways, so it gives two connections.
    """
    # Both directions are read, also when only one is asked for.
    owner = _owners(groups)
    found = defaultdict(list)
    relations = await read_relations(
        request.store,
        request.resolved,
        request.schema,
        request.timeout,
        choice="either",
        ids=owner,
        ends_of=request.ends,
    )
    for relation in without_mirrors(relations):
        source, target = relation.source, relation.target
        for shown_id in dict.fromkeys(
            owner[end.stored_id] for end in (source, target) if end.stored_id in owner
        ):
            out, into = (
                owner.get(end.stored_id) == shown_id for end in (source, target)
            )
            ways: list[
                tuple[
                    Literal["outgoing", "incoming", "symmetric"],
                    RelationEndpoint,
                    RelationEndpoint,
                ]
            ] = []
            if relation.symmetric:
                ways.append(
                    ("symmetric", *((source, target) if out else (target, source)))
                )
            else:
                if out and request.direction != Direction.INCOMING:
                    ways.append(("outgoing", source, target))
                if into and request.direction != Direction.OUTGOING:
                    ways.append(("incoming", target, source))
            found[shown_id] += [
                Connection(
                    kind=ConnectionKind.ASSERTION,
                    basis="assertion",
                    orientation=orientation,
                    origin=_key(RecordKind.ENTITY, shown_id, near.stored_id),
                    target=_entity_ref(far),
                    backing=_key(RecordKind.RELATIONSHIP, relation.relation_id),
                    stored_edge=relation.relation_type,
                    sources=[_relation_source(item) for item in relation.support],
                )
                for orientation, near, far in ways
            ]
    return found


async def _claims_naming(
    request: _Request, groups: Mapping[str, VisibleGroup], kind: ConnectionKind
) -> _Links:
    """Return the claims that are about each entity, or that it holds."""
    held = kind is ConnectionKind.HOLDER
    owner = _owners(groups)
    found = defaultdict(list)
    for claim in await read_claims(
        request.store,
        "holder" if held else "about",
        owner,
        request.resolved,
        shown=request.groups,
        timeout=request.timeout,
    ):
        for stored_id in [claim.holder_id] if held else claim.entity_ids:
            if stored_id in owner:
                found[owner[stored_id]].append(
                    Connection(
                        kind=kind,
                        basis="claim",
                        orientation="incoming",
                        origin=_key(RecordKind.ENTITY, owner[stored_id], stored_id),
                        target=_claim_ref(claim),
                        backing=_key(RecordKind.CLAIM, claim.claim_id),
                        stored_edge=CLAIM_ABOUT,
                        sources=_claim_sources(claim),
                    )
                )
    return found


async def _claims_about(
    request: _Request, groups: Mapping[str, VisibleGroup]
) -> _Links:
    """Return the claims that name a member as a participant."""
    return await _claims_naming(request, groups, ConnectionKind.PARTICIPANT)


async def _claims_held(request: _Request, groups: Mapping[str, VisibleGroup]) -> _Links:
    """Return the claims that a member holds."""
    return await _claims_naming(request, groups, ConnectionKind.HOLDER)


async def _entity_mentions(
    request: _Request, groups: Mapping[str, VisibleGroup]
) -> _Links:
    """Return every current passage that mentions a member."""
    owner = _owners(groups)
    found = defaultdict(list)
    for member_id, stored in await request.mentions(owner):
        passage = _stored_passage_ref(stored)
        found[owner[member_id]].append(
            Connection(
                kind=ConnectionKind.MENTION,
                basis="navigation",
                orientation="incoming",
                origin=_key(RecordKind.ENTITY, owner[member_id], member_id),
                target=passage,
                stored_edge=_MENTIONED_IN,
                sources=[_whole_passage(passage)],
            )
        )
    return found


async def _members(request: _Request, groups: Mapping[str, VisibleGroup]) -> _Links:
    """Return every visible stored entity of each group, the shown one first."""
    current = {member_id for member_id, _ in await request.mentions(_owners(groups))}
    return {
        shown_id: [
            Connection(
                kind=ConnectionKind.MEMBER,
                basis="navigation",
                orientation="outgoing",
                origin=_key(RecordKind.ENTITY, shown_id),
                target=EntityRef(
                    id=shown_id,
                    stored_id=member_id,
                    name=request.member(member_id).name,
                    label=group.label,
                    aliases=request.member(member_id).aliases,
                    description=request.member(member_id).description,
                    current=member_id in current,
                ),
            )
            for member_id in group.member_ids
        ]
        for shown_id, group in groups.items()
    }


# Relation.


async def _find_relations(
    request: _Request, relation_ids: Sequence[str]
) -> dict[str, tuple[RecordRef, DiscoveredRelation]]:
    """Return the relations that a current passage in scope states."""
    found = await relations_by_id(
        request.store,
        request.resolved,
        request.schema,
        request.timeout,
        relation_ids,
        ends_of=request.ends,
    )
    return {i: (_relation_ref(item), item) for i, item in found.items()}


async def _endpoints(
    request: _Request,  # noqa: ARG001
    relations: Mapping[str, DiscoveredRelation],
) -> _Links:
    """Return the stored source and the stored target, in that order."""

    def link(
        relation: DiscoveredRelation,
        role: Literal["source", "target"],
        orientation: Literal["incoming", "outgoing"],
        end: RelationEndpoint,
    ) -> Connection:
        return Connection(
            kind=ConnectionKind.ENDPOINT,
            basis="assertion",
            orientation="symmetric" if relation.symmetric else orientation,
            origin=_key(RecordKind.RELATIONSHIP, relation.relation_id),
            target=_entity_ref(end),
            role=role,
            backing=_key(RecordKind.RELATIONSHIP, relation.relation_id),
            sources=[_relation_source(item) for item in relation.support],
        )

    return {
        relation_id: [
            link(relation, "source", "incoming", relation.source),
            link(relation, "target", "outgoing", relation.target),
        ]
        for relation_id, relation in relations.items()
    }


async def _relation_passages(
    request: _Request,  # noqa: ARG001
    relations: Mapping[str, DiscoveredRelation],
) -> _Links:
    """Return every visible passage that states each relation, with its quote."""
    return {
        relation_id: [
            Connection(
                kind=ConnectionKind.SUPPORT,
                basis="navigation",
                orientation="incoming",
                origin=_key(RecordKind.RELATIONSHIP, relation_id),
                target=_passage_ref(support, support.version_id),
                backing=_key(RecordKind.RELATIONSHIP, relation_id),
                sources=[_relation_source(support)],
            )
            for support in relation.support
        ]
        for relation_id, relation in relations.items()
    }


# Claim.


async def _find_claims(
    request: _Request, claim_ids: Sequence[str]
) -> dict[str, tuple[RecordRef, ClaimRecord]]:
    """Return the visible claims."""
    return {
        claim.claim_id: (_claim_ref(claim), claim)
        for claim in await read_claims(
            request.store,
            "id",
            claim_ids,
            request.resolved,
            shown=request.groups,
            timeout=request.timeout,
        )
    }


async def _named_by_claims(
    request: _Request, claims: Mapping[str, ClaimRecord], kind: ConnectionKind
) -> _Links:
    """Return the entities that each claim is about, or its holder."""
    linked = {
        claim_id: claim.entity_ids
        if kind is ConnectionKind.PARTICIPANT
        else [claim.holder_id]
        if claim.holder_id
        else []
        for claim_id, claim in claims.items()
    }
    ends = await request.ends({i for ids in linked.values() for i in ids})
    return {
        claim_id: [
            Connection(
                kind=kind,
                basis="claim",
                orientation="outgoing",
                origin=_key(RecordKind.CLAIM, claim_id),
                target=_entity_ref(ends[stored_id]),
                backing=_key(RecordKind.CLAIM, claim_id),
                stored_edge=CLAIM_ABOUT,
                sources=_claim_sources(claims[claim_id]),
            )
            for stored_id in ids
            if stored_id in ends
        ]
        for claim_id, ids in linked.items()
    }


async def _participants(request: _Request, claims: Mapping[str, ClaimRecord]) -> _Links:
    """Return the entities that each claim is about."""
    return await _named_by_claims(request, claims, ConnectionKind.PARTICIPANT)


async def _holders(request: _Request, claims: Mapping[str, ClaimRecord]) -> _Links:
    """Return the entity that holds each claim."""
    return await _named_by_claims(request, claims, ConnectionKind.HOLDER)


async def _claim_passages(
    request: _Request, claims: Mapping[str, ClaimRecord]
) -> _Links:
    """Return the passage that makes each claim."""
    passages = await _find_passages(
        request, list(dict.fromkeys(c.chunk_evidence_id for c in claims.values()))
    )
    found = {}
    for claim_id, claim in claims.items():
        passage = passages.get(claim.chunk_evidence_id)
        if isinstance(passage, AddressError):
            raise passage
        if passage is None:
            continue
        found[claim_id] = [
            Connection(
                kind=ConnectionKind.CLAIM,
                basis="navigation",
                orientation="incoming",
                origin=_key(RecordKind.CLAIM, claim_id),
                target=passage[0],
                backing=_key(RecordKind.CLAIM, claim_id),
                stored_edge=HAS_CLAIM,
                sources=_claim_sources(claim),
            )
        ]
    return found


# Passage.


@dataclass(frozen=True)
class _Passage:
    """A starting passage with its chunk."""

    ref: PassageRef
    stored: StoredChunk


def _is_evidence_id(value: str) -> bool:
    """Return whether a value decodes as an evidence id."""
    try:
        decode_evidence_id(value)
    except MalformedEvidenceIdError:
        return False
    return True


async def _find_passages(
    request: _Request, evidence_ids: Sequence[str]
) -> dict[str, tuple[RecordRef, _Passage] | AddressError]:
    """Return the one passage that each evidence id names, or that holds its span."""
    references = {
        evidence_id: reference
        for evidence_id in evidence_ids
        if request.resolved.allows(
            str((reference := decode_evidence_id(evidence_id)).document_node_id)
        )
    }

    async def rows_of(
        kind: EvidenceKind,
    ) -> dict[tuple[str, ...], list[StoredChunk]]:
        """Return the chunks that the ids of one kind may name, by version or chunk."""
        by_id = kind is EvidenceKind.CHUNK
        names = ("document_node_id", "content_hash_prefix", *(["chunk_id"] * by_id))
        wanted = {
            tuple(str(getattr(reference, name)) for name in names)
            for reference in references.values()
            if reference.kind is kind
        }
        found = defaultdict(list)
        if not wanted:
            return found
        # A span reads every chunk of its version, without its text, to see whether
        # two of them hold it.
        for row in await request.store.execute_read(
            passages_query(by_chunk_id=by_id),
            {"wanted": [dict(zip(names, key, strict=True)) for key in sorted(wanted)]},
            timeout=request.timeout,
        ):
            stored = stored_chunk(row)
            prefix = stored.chunk.content_hash[:CONTENT_HASH_PREFIX_LENGTH]
            key = (str(row["document_node_id"]), prefix)
            found[(*key, str(stored.chunk.id)) if by_id else key].append(stored)
        return found

    spans, chunks = await asyncio.gather(
        rows_of(EvidenceKind.SPAN), rows_of(EvidenceKind.CHUNK)
    )
    found: dict[str, tuple[RecordRef, _Passage] | AddressError] = {}
    for evidence_id, reference in references.items():
        key = (str(reference.document_node_id), reference.content_hash_prefix)
        if reference.kind is EvidenceKind.CHUNK:
            chosen = choose_chunk_set(chunks.get((*key, str(reference.chunk_id)), []))
        else:
            chosen = choose_chunk_set(
                [row for row in spans.get(key, []) if source_range(row.chunk)]
            )
            if chosen is not None:
                chosen = _holding(chosen, reference)
                if len(chosen) != 1:
                    found[evidence_id] = AddressError(
                        "the span lies in more than one passage"
                        if chosen
                        else "the span does not lie in one passage"
                    )
                    continue
        if chosen:
            ref = _stored_passage_ref(chosen[0])
            found[evidence_id] = ref, _Passage(ref, chosen[0])
    return found


def _holding(
    chunks: Sequence[StoredChunk], reference: EvidenceReference
) -> list[StoredChunk]:
    """Return the chunk that is a span, or else every chunk that holds all of it."""
    return [row for row in chunks if chunk_reference(row.chunk) == reference] or [
        row
        for row in chunks
        if (bounds := source_range(row.chunk))
        and bounds[0] <= (reference.char_start or 0)
        and (reference.char_end or 0) <= bounds[1]
    ]


def _by_chunk(passages: Mapping[str, _Passage]) -> dict[str, _Passage]:
    """Return the passages by the id of their chunk."""
    return {str(passage.stored.chunk.id): passage for passage in passages.values()}


async def _passage_mentions(
    request: _Request, passages: Mapping[str, _Passage]
) -> _Links:
    """Return every visible stored entity that each passage mentions, by id."""
    by_chunk = _by_chunk(passages)
    rows = await request.store.execute_read(
        chunk_mentions_query(),
        {"chunk_ids": sorted(by_chunk)},
        timeout=request.timeout,
    )
    ends = await request.ends({str(row["entity_id"]) for row in rows})
    found = defaultdict(list)
    for row in rows:
        passage, end = by_chunk[str(row["chunk_id"])], ends.get(str(row["entity_id"]))
        if end is not None:
            found[passage.ref.id].append(
                Connection(
                    kind=ConnectionKind.MENTION,
                    basis="navigation",
                    orientation="outgoing",
                    origin=_key(RecordKind.PASSAGE, passage.ref.id),
                    target=_entity_ref(end),
                    stored_edge=_MENTIONED_IN,
                    sources=[_whole_passage(passage.ref)],
                )
            )
    return found


async def _passage_relations(
    request: _Request, passages: Mapping[str, _Passage]
) -> _Links:
    """Return every relation that each passage states, by id, with its own quote."""
    found = defaultdict(list)
    relations = await read_relations(
        request.store,
        request.resolved,
        request.schema,
        request.timeout,
        choice="passage",
        ids=_by_chunk(passages),
        ends_of=request.ends,
    )
    for relation in without_mirrors(relations):
        for passage_id in dict.fromkeys(item.evidence_id for item in relation.support):
            if passage_id in passages:
                found[passage_id].append(
                    Connection(
                        kind=ConnectionKind.SUPPORT,
                        basis="navigation",
                        orientation="outgoing",
                        origin=_key(RecordKind.PASSAGE, passage_id),
                        target=_relation_ref(relation),
                        backing=_key(RecordKind.RELATIONSHIP, relation.relation_id),
                        sources=[
                            _relation_source(item)
                            for item in relation.support
                            if item.evidence_id == passage_id
                        ],
                    )
                )
    return found


async def _passage_claims(
    request: _Request, passages: Mapping[str, _Passage]
) -> _Links:
    """Return every claim that each passage makes, by id."""
    found = defaultdict(list)
    for claim in await read_claims(
        request.store,
        "passage",
        _by_chunk(passages),
        request.resolved,
        shown=request.groups,
        timeout=request.timeout,
    ):
        found[claim.chunk_evidence_id].append(
            Connection(
                kind=ConnectionKind.CLAIM,
                basis="navigation",
                orientation="outgoing",
                origin=_key(RecordKind.PASSAGE, claim.chunk_evidence_id),
                target=_claim_ref(claim),
                backing=_key(RecordKind.CLAIM, claim.claim_id),
                stored_edge=HAS_CLAIM,
                sources=_claim_sources(claim),
            )
        )
    return found


async def _passage_documents(
    request: _Request,  # noqa: ARG001
    passages: Mapping[str, _Passage],
) -> _Links:
    """Return the version of the document that each passage belongs to."""
    return {
        passage_id: [
            Connection(
                kind=ConnectionKind.DOCUMENT,
                basis="navigation",
                orientation="incoming",
                origin=_key(RecordKind.PASSAGE, passage_id),
                target=DocumentRef(
                    id=passage.stored.document_key,
                    title=passage.stored.title or "",
                    content_hash=passage.stored.chunk.content_hash,
                    version_id=passage.stored.version_id,
                    version_status=passage.ref.version_status,
                ),
                stored_edge=HAS_PART,
            )
        ]
        for passage_id, passage in passages.items()
    }


async def _neighbors(
    request: _Request, passages: Mapping[str, _Passage], kind: ConnectionKind
) -> _Links:
    """Return the passage before or after each one, as navigation finds it."""
    previous = kind is ConnectionKind.PREVIOUS
    by_chunk = _by_chunk(passages)
    found = defaultdict(list)
    for row in await request.store.execute_read(
        adjacent_passages_query(previous=previous),
        {
            "anchors": [
                {
                    "chunk_id": chunk_id,
                    "document_node_id": str(passage.stored.chunk.document_node_id),
                    "version_id": passage.stored.version_id,
                }
                for chunk_id, passage in by_chunk.items()
            ]
        },
        timeout=request.timeout,
    ):
        passage_id = by_chunk[str(row["anchor_id"])].ref.id
        found[passage_id].append(
            Connection(
                kind=kind,
                basis="navigation",
                orientation="incoming" if previous else "outgoing",
                origin=_key(RecordKind.PASSAGE, passage_id),
                target=_stored_passage_ref(stored_chunk(row)),
                stored_edge=_NEXT_CHUNK,
            )
        )
    return found


async def _previous(request: _Request, passages: Mapping[str, _Passage]) -> _Links:
    """Return the passage before each one."""
    return await _neighbors(request, passages, ConnectionKind.PREVIOUS)


async def _next(request: _Request, passages: Mapping[str, _Passage]) -> _Links:
    """Return the passage after each one."""
    return await _neighbors(request, passages, ConnectionKind.NEXT)


_STATED = {ConnectionKind.MENTION, ConnectionKind.SUPPORT, ConnectionKind.CLAIM}
_KINDS: Mapping[RecordKind, _Kind] = {
    RecordKind.ENTITY: _Kind(
        _find_entities,
        {
            ConnectionKind.ASSERTION: _assertions,
            ConnectionKind.PARTICIPANT: _claims_about,
            ConnectionKind.HOLDER: _claims_held,
            ConnectionKind.MENTION: _entity_mentions,
            ConnectionKind.MEMBER: _members,
        },
    ),
    RecordKind.RELATIONSHIP: _Kind(
        _find_relations,
        {
            ConnectionKind.ENDPOINT: _endpoints,
            ConnectionKind.SUPPORT: _relation_passages,
        },
    ),
    RecordKind.CLAIM: _Kind(
        _find_claims,
        {
            ConnectionKind.PARTICIPANT: _participants,
            ConnectionKind.HOLDER: _holders,
            ConnectionKind.CLAIM: _claim_passages,
        },
    ),
    RecordKind.PASSAGE: _Kind(
        _find_passages,
        {
            ConnectionKind.MENTION: _passage_mentions,
            ConnectionKind.SUPPORT: _passage_relations,
            ConnectionKind.CLAIM: _passage_claims,
            ConnectionKind.DOCUMENT: _passage_documents,
            ConnectionKind.PREVIOUS: _previous,
            ConnectionKind.NEXT: _next,
        },
        _is_evidence_id,
    ),
}
