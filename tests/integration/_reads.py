"""Read matched entities and their links for assertions in integration tests.

Each helper runs one read and raises when the read is partial, failed or
unavailable. An empty answer therefore means that the graph holds no match.
"""

from collections.abc import Collection, Sequence

from agrag.common.data_models.discovery import (
    DiscoveredEntity,
    DiscoveryRoute,
    DiscoveryStatus,
)
from agrag.common.data_models.expansion import (
    Connection,
    ConnectionKind,
    Direction,
    EntityRef,
    RecordKey,
    RecordKind,
)
from agrag.embedding.base import Embedder
from agrag.evidence import discover, expand_many
from agrag.evidence.contract import DEFAULT_SEARCH_LIMIT
from agrag.graphdb.base import GraphStore


_CLEAN = frozenset({DiscoveryStatus.OK, DiscoveryStatus.EMPTY})
_CLEAN_OR_NO_SCOPE = _CLEAN | {DiscoveryStatus.EMPTY_SCOPE}


async def matched_entities(
    store: GraphStore,
    embedder: Embedder,
    query: str,
    *,
    scope: Collection[str],
    labels: Collection[str] | None = None,
    limit: int | None = DEFAULT_SEARCH_LIMIT,
) -> list[DiscoveredEntity]:
    """Return the matched entity groups of a question, once each, best first.

    Args:
        store: The graph store to read.
        embedder: Embeds the question.
        query: The name or words to find.
        scope: Keys of the documents the read may use.
        labels: Keep only groups of these labels. None keeps every label.
        limit: The most groups to return. None returns every match.

    Returns:
        The groups, each listed once at its best rank.

    Raises:
        AssertionError: The entity route or one of its lists did not read cleanly.
    """
    result = await discover(
        store,
        embedder,
        query,
        scope=frozenset(scope),
        routes=(DiscoveryRoute.ENTITIES,),
    )
    route = result.entities
    if route is None or route.status not in _CLEAN_OR_NO_SCOPE:
        raise AssertionError(f"entity route did not read cleanly: {route}")
    seen: dict[str, DiscoveredEntity] = {}
    for ranked in route.lists:
        if ranked.status not in _CLEAN:
            raise AssertionError(f"entity list did not read cleanly: {ranked}")
        for hit in ranked.hits:
            seen.setdefault(hit.record.entity_id, hit.record)
    found = list(seen.values())
    if labels is not None:
        found = [entity for entity in found if entity.label in labels]
    return found if limit is None else found[:limit]


async def linked(
    store: GraphStore,
    record: RecordKey,
    *,
    scope: Collection[str],
    kind: ConnectionKind,
    direction: Direction = Direction.BOTH,
) -> list[Connection]:
    """Return every connection of one kind from a record.

    Args:
        store: The graph store to read.
        record: The record to expand.
        scope: Keys of the documents the read may use.
        kind: The connection kind to return.
        direction: Which asserted relations of an entity to return.

    Returns:
        The connections of the kind, in their stored order.

    Raises:
        AssertionError: The connection list did not read cleanly or has more pages.
    """
    [expansion] = await expand_many(
        store,
        [record],
        scope=frozenset(scope),
        connections={record.kind: [kind]},
        direction=direction,
    )
    inventories = {
        ConnectionKind.ASSERTION: expansion.assertion,
        ConnectionKind.ENDPOINT: expansion.endpoint,
        ConnectionKind.PARTICIPANT: expansion.participant,
        ConnectionKind.HOLDER: expansion.holder,
        ConnectionKind.MENTION: expansion.mention,
        ConnectionKind.MEMBER: expansion.member,
        ConnectionKind.SUPPORT: expansion.support,
        ConnectionKind.CLAIM: expansion.claim,
        ConnectionKind.DOCUMENT: expansion.document,
        ConnectionKind.PREVIOUS: expansion.previous,
        ConnectionKind.NEXT: expansion.next,
    }
    inventory = inventories[kind]
    if inventory is None or inventory.status not in _CLEAN:
        raise AssertionError(f"{kind} did not read cleanly: {expansion}")
    if inventory.next_cursor is not None:
        raise AssertionError(f"{kind} has more pages than one read returns")
    return inventory.records


async def linked_entities(
    store: GraphStore,
    entity_id: str,
    *,
    scope: Collection[str],
) -> list[tuple[EntityRef, Connection]]:
    """Return each entity that an asserted relation leads to, with its connection."""
    links = await linked(
        store,
        RecordKey(kind=RecordKind.ENTITY, id=entity_id),
        scope=scope,
        kind=ConnectionKind.ASSERTION,
    )
    return [(link.target, link) for link in links if isinstance(link.target, EntityRef)]


def names(entities: Sequence[DiscoveredEntity]) -> list[str]:
    """Return the shown name of each group, in order."""
    return [entity.name for entity in entities]
