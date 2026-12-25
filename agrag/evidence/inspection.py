"""Read what the graph holds about one entity, relation or claim.

Each category is read by its own queries, only when it is requested, and returned
in a fixed order, whole unless the call sets a limit. A category that fails does not
stop the others. The rules for what is visible are those of discovery. Nothing is
followed any further: a record that an inspection returns is not inspected in turn.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Generic, TypeVar
from uuid import UUID

from agrag.common.data_models.claim import ClaimRecord
from agrag.common.data_models.discovery import DiscoveredRelation, DiscoveryStatus
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.inspection import (
    ClaimCategory,
    ClaimInspection,
    ClaimParticipant,
    ClaimSentence,
    EntityCategory,
    EntityInspection,
    EntityMember,
    EntityMention,
    InspectedClaim,
    InspectedEntity,
    Inspection,
    Inventory,
    QuotedClaim,
    RelationshipCategory,
    RelationshipInspection,
    SameNameEntity,
    SharedClaim,
)
from agrag.cypher.discovery import RelationChoice
from agrag.evidence._shared import (
    ResolvedScope,
    resolve_document_scope,
)
from agrag.evidence.claims import read_claim_sentences, read_linked_claims
from agrag.evidence.cursors import (
    SearchCursorError,
    cursor_request,
    digest,
    take_page,
)
from agrag.evidence.discovery import (
    group_of,
    name_key,
    read_members,
    read_relations,
    relations_by_id,
    without_mirrors,
)
from agrag.evidence.entities import (
    VisibleGroup,
    read_mentions,
    supporting_passage,
    visible_groups,
)
from agrag.evidence.ids import decode_evidence_id
from agrag.graphdb.base import GraphStore
from agrag.schema.errors import StoredSchemaMissingError
from agrag.schema.stored import require_stored_schema


_ResultT = TypeVar("_ResultT", bound=Inspection[Any])

_LOGGER = logging.getLogger(__name__)
_EVERY_PASSAGE = 2**31 - 1
MALFORMED = "not a record id"
NOT_VISIBLE = "missing or not in scope"


@dataclass(frozen=True)
class View:
    """The graph as one caller may see it."""

    store: GraphStore
    schema: GraphSchema
    resolved: ResolvedScope
    timeout: float | None


Reader = Callable[[View, Any], Awaitable[Inventory[Any]]]


def is_record_id(value: str) -> bool:
    """Return whether a value is a UUID as the graph writes it."""
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


@dataclass(frozen=True)
class RecordReader(Generic[_ResultT]):
    """How one kind of record is read.

    Attributes:
        result: The model of the outcome.
        find: Returns the public record and what the readers need, or None when
            the record is not visible.
        readers: The reader of each category.
    """

    result: type[_ResultT]
    find: Callable[[View, str], Awaitable[tuple[Any, Any] | None]]
    readers: Mapping[Any, Reader]


async def inspect_entity(
    store: GraphStore,
    entity_id: str,
    *,
    scope: frozenset[str],
    categories: Collection[EntityCategory] = tuple(EntityCategory),
    limit: int | None = None,
    cursor: str | None = None,
    timeout: float | None = None,
) -> EntityInspection:
    """Return the identity of one entity, and the requested categories about it.

    The id may be that of any member or of the resolved entity, and all give the
    same result. Relations and claims of every member are included. A relation
    whose two ends are members of the group is both outgoing and incoming.

    Args:
        store: The graph store to read.
        entity_id: The id of the entity, as a canonical UUID string.
        scope: Keys of the documents whose passages may be used.
        categories: What to read. The other categories are not read.
        limit: The most records of each category. None returns all of them.
        cursor: The ``next_cursor`` of one category in an earlier result for the same
            id and scope. Only that category is read on, with any limit.
        timeout: Timeout in seconds for each store read.

    Returns:
        The entity with one inventory for each requested category.

    Raises:
        ValueError: A category is unknown, or the limit is not positive.
        SearchCursorError: The cursor is malformed, belongs to another request, or
            names a category whose records changed.
    """
    return await read_record(
        _ENTITY,
        store,
        entity_id,
        [EntityCategory(item) for item in categories],
        scope=scope,
        limit=limit,
        cursor=cursor,
        timeout=timeout,
    )


async def inspect_relationship(
    store: GraphStore,
    relation_id: str,
    *,
    scope: frozenset[str],
    categories: Collection[RelationshipCategory] = tuple(RelationshipCategory),
    limit: int | None = None,
    cursor: str | None = None,
    timeout: float | None = None,
) -> RelationshipInspection:
    """Return one stated relation, and the requested categories about it.

    The relation always comes with its direction, its meaning in the schema and
    every current passage that states it, with quotes. The passages are read in any
    case, because a relation without one is not visible.

    Args:
        store: The graph store to read.
        relation_id: The id of the relation, as a canonical UUID string.
        scope: Keys of the documents whose passages may be used.
        categories: What to read besides the relation.
        limit: The most records of each category. None returns all of them.
        cursor: The ``next_cursor`` of one category in an earlier result for the same
            id and scope. Only that category is read on, with any limit.
        timeout: Timeout in seconds for each store read.

    Returns:
        The relation with one inventory for each requested category.

    Raises:
        ValueError: A category is unknown, or the limit is not positive.
        SearchCursorError: The cursor is malformed, belongs to another request, or
            names a category whose records changed.
    """
    return await read_record(
        _RELATIONSHIP,
        store,
        relation_id,
        [RelationshipCategory(item) for item in categories],
        scope=scope,
        limit=limit,
        cursor=cursor,
        timeout=timeout,
    )


async def inspect_claim(
    store: GraphStore,
    claim_id: str,
    *,
    scope: frozenset[str],
    categories: Collection[ClaimCategory] = tuple(ClaimCategory),
    limit: int | None = None,
    cursor: str | None = None,
    timeout: float | None = None,
) -> ClaimInspection:
    """Return one claim, and the requested categories about it.

    The claim always comes with the exact text of the sentences it cites and the id
    of the passage that owns it. A holder is reported apart from the participants,
    and what it says is not a fact about them.

    Args:
        store: The graph store to read.
        claim_id: The id of the claim, as a canonical UUID string.
        scope: Keys of the documents whose passages may be used.
        categories: What to read besides the claim.
        limit: The most records of each category. None returns all of them.
        cursor: The ``next_cursor`` of one category in an earlier result for the same
            id and scope. Only that category is read on, with any limit.
        timeout: Timeout in seconds for each store read.

    Returns:
        The claim with one inventory for each requested category.

    Raises:
        ValueError: A category is unknown, or the limit is not positive.
        SearchCursorError: The cursor is malformed, belongs to another request, or
            names a category whose records changed.
    """
    return await read_record(
        _CLAIM,
        store,
        claim_id,
        [ClaimCategory(item) for item in categories],
        scope=scope,
        limit=limit,
        cursor=cursor,
        timeout=timeout,
    )


async def read_record(  # noqa: PLR0911
    kind: RecordReader[_ResultT],
    store: GraphStore,
    record_id: str,
    categories: Sequence[StrEnum],
    *,
    scope: frozenset[str],
    limit: int | None,
    cursor: str | None,
    timeout: float | None,
) -> _ResultT:
    """Find one record, then read each requested category by itself."""
    if limit is not None and limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")
    requests = {
        category: digest(["inspect", record_id, sorted(scope), category.value])
        for category in categories
    }
    if cursor is not None:
        wanted = cursor_request(cursor)
        requests = {c: request for c, request in requests.items() if request == wanted}
        if not requests:
            raise SearchCursorError("different_search", listing=True)
    result = kind.result
    if not is_record_id(record_id):
        return result(status=DiscoveryStatus.UNAVAILABLE, detail=MALFORMED)
    if not scope:
        return result(status=DiscoveryStatus.EMPTY_SCOPE)
    unmatched: list[str] = []
    try:
        resolved = await resolve_document_scope(store, scope, timeout=timeout)
        unmatched = list(resolved.unmatched)
        if not resolved.all_documents and not resolved.node_ids:
            return result(status=DiscoveryStatus.EMPTY_SCOPE, unmatched_scope=unmatched)
        schema = await require_stored_schema(store, timeout=timeout)
        view = View(store, schema, resolved, timeout)
        found = await kind.find(view, record_id)
    except StoredSchemaMissingError as error:
        return result(
            status=DiscoveryStatus.UNAVAILABLE,
            unmatched_scope=unmatched,
            detail=str(error),
        )
    except Exception as error:
        _LOGGER.exception("Inspection failed")
        return result(
            status=DiscoveryStatus.FAILED,
            unmatched_scope=unmatched,
            detail=type(error).__name__,
        )
    if found is None:
        return result(
            status=DiscoveryStatus.UNAVAILABLE,
            unmatched_scope=unmatched,
            detail=NOT_VISIBLE,
        )
    record, known = found
    read = await asyncio.gather(
        *(_read(kind.readers[item], view, known, item) for item in requests)
    )
    inventories = [
        _page(inventory, request, limit, cursor)
        for inventory, request in zip(read, requests.values(), strict=True)
    ]
    fields: dict[str, Any] = {
        category.value: inventory
        for category, inventory in zip(requests, inventories, strict=True)
    }
    whole = {DiscoveryStatus.OK, DiscoveryStatus.EMPTY}
    return result(
        status=DiscoveryStatus.OK
        if all(item.status in whole for item in inventories)
        else DiscoveryStatus.PARTIAL,
        record=record,
        unmatched_scope=unmatched,
        **fields,
    )


async def _read(
    reader: Reader, view: View, known: Any, category: StrEnum
) -> Inventory[Any]:
    """Read one category, and report its failure as its own."""
    try:
        return await reader(view, known)
    except Exception as error:
        _LOGGER.exception("Inspection of %s failed", category.value)
        return Inventory(status=DiscoveryStatus.FAILED, detail=type(error).__name__)


def inventory_of(records: list[Any]) -> Inventory[Any]:
    """Return a complete inventory."""
    return Inventory(
        status=DiscoveryStatus.OK if records else DiscoveryStatus.EMPTY,
        records=records,
        total=len(records),
    )


def _page(
    inventory: Inventory[Any], request: str, limit: int | None, cursor: str | None
) -> Inventory[Any]:
    """Return the part of an inventory that the caller asked for."""
    if inventory.status is DiscoveryStatus.FAILED:
        return inventory
    page = take_page(inventory.records, request=request, limit=limit, cursor=cursor)
    return inventory.model_copy(
        update={"records": page.records, "next_cursor": page.next_cursor}
    )


async def _find_entity(
    view: View, entity_id: str
) -> tuple[InspectedEntity, VisibleGroup] | None:
    """Return the identity of an entity and its visible group."""
    group = await group_of(
        view.store, entity_id, view.resolved, view.schema, view.timeout
    )
    if group is None:
        return None
    record = InspectedEntity(
        entity_id=group.entity_id,
        label=group.label,
        name=group.name,
        description=_description(group),
        kind=group.kind,
        member_ids=group.member_ids,
    )
    return record, group


def _description(group: VisibleGroup) -> str:
    """Return the distinct member descriptions of a group."""
    return str(group.properties.get("description") or "")


async def _members(view: View, group: VisibleGroup) -> Inventory[EntityMember]:
    """Return the stored entities of the group, the shown one first."""
    members = await read_members(
        view.store, view.resolved, view.timeout, group.member_ids
    )
    return inventory_of(
        [
            EntityMember(
                entity_id=member_id,
                name=members[member_id].name,
                aliases=members[member_id].aliases,
                description=members[member_id].description,
            )
            for member_id in group.member_ids
        ]
    )


async def _same_name(view: View, group: VisibleGroup) -> Inventory[SameNameEntity]:
    """Return the other groups that carry a name or alias of this one."""
    # This reads every entity in scope, so its cost grows with the graph.
    everyone = await read_members(
        view.store, view.resolved, view.timeout, vectors=False
    )
    names = {
        member_id: {name_key(name): name for name in (member.name, *member.aliases)}
        for member_id, member in everyone.items()
    }
    own = {
        key for member_id in group.member_ids for key in names[member_id] if key.strip()
    }
    matching = {
        member_id: [name for key, name in keyed.items() if key in own]
        for member_id, keyed in names.items()
        if member_id not in group.member_ids and own & keyed.keys()
    }
    if not matching:
        return inventory_of([])
    groups = await visible_groups(
        view.store,
        list(matching),
        view.resolved,
        _EVERY_PASSAGE,
        schema=view.schema,
        bodies=False,
        current_only=True,
        timeout=view.timeout,
    )
    shown = {other.entity_id: other for other in groups.values()}
    return inventory_of(
        [
            SameNameEntity(
                entity_id=other_id,
                label=other.label,
                name=other.name,
                description=_description(other),
                shared_names=list(
                    dict.fromkeys(
                        name
                        for member_id in other.member_ids
                        for name in matching.get(member_id, [])
                    )
                ),
                support=other.supports,
            )
            for other_id, other in sorted(shown.items())
        ]
    )


def _relations(choice: RelationChoice, *, symmetric: bool) -> Reader:
    """Return the reader of the relations at one side of an entity."""

    async def read(view: View, group: VisibleGroup) -> Inventory[DiscoveredRelation]:
        found = await read_relations(
            view.store,
            view.resolved,
            view.schema,
            view.timeout,
            choice=choice,
            ids=group.member_ids,
            symmetric=symmetric,
        )
        return inventory_of(without_mirrors(found))

    return read


async def _claims_about(view: View, group: VisibleGroup) -> Inventory[ClaimRecord]:
    """Return the claims that name a member as a participant."""
    return inventory_of(
        await read_linked_claims(
            view.store, group.member_ids, view.resolved, timeout=view.timeout
        )
    )


async def _claims_held(view: View, group: VisibleGroup) -> Inventory[ClaimRecord]:
    """Return the claims that a member holds."""
    return inventory_of(
        await read_linked_claims(
            view.store,
            group.member_ids,
            view.resolved,
            role="holder",
            timeout=view.timeout,
        )
    )


async def _mentions(view: View, group: VisibleGroup) -> Inventory[EntityMention]:
    """Return every current passage that mentions a member, with the member."""
    found = await read_mentions(
        view.store, group.member_ids, view.resolved, timeout=view.timeout
    )
    return inventory_of(
        [
            EntityMention(
                **dict(supporting_passage(stored.chunk, stored.document_key)),
                version_id=stored.version_id,
                member_id=member_id,
            )
            for member_id, stored in found
        ]
    )


async def _find_relation(
    view: View, relation_id: str
) -> tuple[DiscoveredRelation, DiscoveredRelation] | None:
    """Return a relation that a current passage in scope states."""
    found = await relations_by_id(
        view.store, view.resolved, view.schema, view.timeout, [relation_id]
    )
    relation = found.get(relation_id)
    return (relation, relation) if relation else None


async def _members_of(view: View, entity_ids: Collection[str]) -> dict[str, str]:
    """Return the shown id of every visible member of the groups of some entities."""
    groups = await visible_groups(
        view.store,
        sorted(set(entity_ids)),
        view.resolved,
        1,
        schema=view.schema,
        current_only=True,
        timeout=view.timeout,
    )
    return {
        member_id: group.entity_id
        for group in groups.values()
        for member_id in group.member_ids
    }


async def _parallel(
    view: View, relation: DiscoveredRelation
) -> Inventory[DiscoveredRelation]:
    """Return the other relations between the two ends, of any type and direction."""
    ends = {relation.source.entity_id, relation.target.entity_id}
    found = await read_relations(
        view.store,
        view.resolved,
        view.schema,
        view.timeout,
        choice="between",
        ids=await _members_of(view, ends),
    )
    return inventory_of(
        [
            other
            for other in without_mirrors(found)
            if other.relation_id != relation.relation_id
            and {other.source.entity_id, other.target.entity_id} == ends
        ]
    )


async def _quoted_claims(
    view: View, relation: DiscoveredRelation
) -> Inventory[QuotedClaim]:
    """Return the claims that link an end and cite words that the relation quotes.

    Only exact places are compared. A quote or a sentence without one joins nothing.
    """
    # This reads every claim of both ends to keep the few that share words.
    shown = await _members_of(
        view, {relation.source.entity_id, relation.target.entity_id}
    )
    ends: dict[str, set[str]] = defaultdict(set)
    claims: dict[str, ClaimRecord] = {}
    for role in ("about", "holder"):
        for claim in await read_linked_claims(
            view.store, sorted(shown), view.resolved, role=role, timeout=view.timeout
        ):
            claims[claim.claim_id] = claim
            linked = claim.entity_ids if role == "about" else [claim.holder_id]
            ends[claim.claim_id] |= {shown[item] for item in linked if item in shown}
    quotes = [
        item.quote_source.evidence_id
        for item in relation.support
        if item.quote_source.exact
    ]
    found = []
    for claim_id, claim in sorted(claims.items()):
        shared = [
            source.evidence_id
            for source in claim.sources
            if source.exact
            and any(_overlap(source.evidence_id, quote) for quote in quotes)
        ]
        if shared:
            found.append(
                QuotedClaim(
                    claim=claim, end_ids=sorted(ends[claim_id]), source_ids=shared
                )
            )
    return inventory_of(found)


def _overlap(left: str, right: str) -> bool:
    """Return whether two span ids name common text of one document version."""
    a, b = decode_evidence_id(left), decode_evidence_id(right)
    if a.char_start is None or a.char_end is None:
        return False
    if b.char_start is None or b.char_end is None:
        return False
    return (
        a.document_node_id == b.document_node_id
        and a.content_hash_prefix == b.content_hash_prefix
        and a.char_start < b.char_end
        and b.char_start < a.char_end
    )


async def _find_claim(
    view: View, claim_id: str
) -> tuple[InspectedClaim, ClaimRecord] | None:
    """Return a visible claim with the text of the sentences it cites."""
    found = await read_claim_sentences(
        view.store, claim_id, view.resolved, timeout=view.timeout
    )
    if found is None:
        return None
    claim, texts = found
    sentences = [
        ClaimSentence(**dict(source), text=text)
        for source, text in zip(claim.sources, texts, strict=True)
    ]
    return InspectedClaim(**dict(claim), sentences=sentences), claim


async def _participants(
    view: View,  # noqa: ARG001
    claim: ClaimRecord,
) -> Inventory[ClaimParticipant]:
    """Return the visible entities that the claim links, each with its roles."""
    return inventory_of(claim.participants)


async def _shared(view: View, claim: ClaimRecord) -> Inventory[SharedClaim]:
    """Return the other claims about a participant, with the ones they share."""
    shown = await _members_of(view, claim.entity_ids)
    others = await read_linked_claims(
        view.store, sorted(shown), view.resolved, timeout=view.timeout
    )
    return inventory_of(
        [
            SharedClaim(
                claim=other,
                shared_entity_ids=sorted(
                    {shown[item] for item in other.entity_ids if item in shown}
                ),
            )
            for other in others
            if other.claim_id != claim.claim_id
        ]
    )


_ENTITY = RecordReader(
    EntityInspection,
    _find_entity,
    {
        EntityCategory.MEMBERS: _members,
        EntityCategory.SAME_NAME: _same_name,
        EntityCategory.OUTGOING: _relations("source", symmetric=False),
        EntityCategory.INCOMING: _relations("target", symmetric=False),
        EntityCategory.SYMMETRIC: _relations("either", symmetric=True),
        EntityCategory.CLAIMS_ABOUT: _claims_about,
        EntityCategory.CLAIMS_HELD: _claims_held,
        EntityCategory.MENTIONS: _mentions,
    },
)
_RELATIONSHIP = RecordReader(
    RelationshipInspection,
    _find_relation,
    {
        RelationshipCategory.PARALLEL: _parallel,
        RelationshipCategory.CLAIMS: _quoted_claims,
    },
)
_CLAIM = RecordReader(
    ClaimInspection,
    _find_claim,
    {
        ClaimCategory.PARTICIPANTS: _participants,
        ClaimCategory.SHARED: _shared,
    },
)
