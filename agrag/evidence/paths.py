"""Find the shortest chains of stated relations between two entities.

Only a relation that a visible passage states joins two entities here, in either
direction. A shared passage, a shared claim or a possible match joins nothing. A
matched group is one entity, as everywhere in a view.

The search goes out from the start one step at a time. It keeps what it has read, so
a search that runs out of time goes on from there. The chains are counted and picked
by number, and never all built, because their number can grow much faster than the
graph.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field
from itertools import pairwise
from typing import cast

from agrag.common.data_models.discovery import DiscoveredRelation, RelationEndpoint
from agrag.common.data_models.evidence import EvidenceCoverage
from agrag.common.data_models.record_view import (
    HandleKind,
    ItemStatus,
    RecordAddress,
    RecordReply,
)
from agrag.cypher.discovery import asserted_relation_ends_query
from agrag.evidence.cursors import digest
from agrag.evidence.delivery import Block, deliver
from agrag.evidence.discovery import read_relations, without_mirrors
from agrag.evidence.entities import visible_groups
from agrag.evidence.links import load_rows, row_block
from agrag.evidence.record_text import counted
from agrag.evidence.records import refusal
from agrag.evidence.view import (
    Continuation,
    EvidenceView,
    ViewChangedError,
    check_view,
)


_LOGGER = logging.getLogger(__name__)
# Entities whose relations one read asks for. The time limit is checked between reads.
_READ_TOGETHER = 200
# Chains that one reply loads at most. The size of the reply can keep it to fewer.
_CHAINS_TOGETHER = 20


@dataclass
class _Search:
    """What a search has read so far.

    Attributes:
        start: The id that shows the entity at the start.
        end: The id that shows the entity at the end.
        revision: The digest of the relationships in scope before the first read. A
            change to any of them ends the search.
        looked_at: The number of entities whose relations were read.
        steps: The number of steps from the start, for each entity that was reached.
        before: For each reached entity, the entities one step nearer to the start,
            with the ids of the relations between the two.
        members: The stored ids of each reached entity.
        waiting: The entities of the present step whose relations are still unread.
        lock: Held while the search reads. All cursors of one search share it, so an
            early cursor goes on from the furthest place and nothing is kept twice.
    """

    start: str
    end: str
    revision: str
    looked_at: int = 0
    steps: dict[str, int] = field(default_factory=dict, repr=False)
    before: dict[str, dict[str, list[str]]] = field(default_factory=dict, repr=False)
    members: dict[str, list[str]] = field(default_factory=dict, repr=False)
    waiting: list[str] = field(default_factory=list, repr=False)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    @property
    def found(self) -> bool:
        """Return whether the end was reached. More chains may still be unread."""
        return self.end in self.steps

    @property
    def done(self) -> bool:
        """Return whether every shortest chain is read, or there is none."""
        return not self.waiting


async def find_paths(
    view: EvidenceView,
    start: str | None = None,
    end: str | None = None,
    *,
    view_id: str,
    scope: frozenset[str],
    seconds: float | None = None,
    max_bytes: int | None = None,
    cursor: str | None = None,
) -> RecordReply:
    """Return the shortest chains of stated relations between two entities.

    A chain is a row of entities. Each of its steps lists every relation between its
    two entities, with the arrow as stored and the places that state it. Every chain
    has the same number of steps, and no shorter one exists in what the caller may
    see. The order of the chains is fixed and says nothing about their worth. No limit
    on the number of steps is applied.

    Args:
        view: The view that gave the handles.
        start: The handle of one entity.
        end: The handle of the other entity.
        view_id: The view id that came with the handles or the cursor.
        scope: Keys of the documents that the caller may read now.
        seconds: Stop after the read during which this time runs out. The reply then
            says that the search is not finished, and its cursor goes on. None sets no
            limit.
        max_bytes: The most bytes of ``text``, as JSON sends it. None sets no limit.
        cursor: The ``next_cursor`` of an earlier reply. It stands for both handles, so
            give neither with it.

    Returns:
        The chains, or the part of them that fits. ``total`` is their number once the
        search is finished.

    Raises:
        ValueError: Not exactly two handles or one cursor were given, a handle does not
            name an entity that is open here, or ``max_bytes`` is too small.
        ViewChangedError: The view is another one, what it shows changed, or a
            relationship in scope changed since the search began.
        SearchCursorError: The cursor is not of this view and operation.
    """
    view.require(view_id, scope)
    if (cursor is None) != bool(start and end) or (cursor and (start or end)):
        raise ValueError("give either a start and an end or a cursor")
    if cursor is None:
        ends = [_entity(view, cast(str, handle)) for handle in (start, end)]
        search = await _begin(view, *(item.id for item in ends))
        place = Continuation("path", (start, end, search), 0, 0, "")
    else:
        place = view.resume("path", cursor)
        start, end, search = place.arguments
        if not place.content:
            # No chain was delivered yet, so the reply starts with the first one.
            cursor = None
    if search is None:
        await check_view(view, view_id=view_id, scope=scope)
        raise ValueError(f"{start} or {end} is not open to you in this view")
    if search.start == search.end:
        await check_view(view, view_id=view_id, scope=scope)
        text = f"{start} and {end} are the same entity, so there is no path to show."
        return deliver(
            view, place, [], total=0, head=lambda _: text, max_bytes=max_bytes
        )
    failed = False
    try:
        async with search.lock:
            await _advance(view, search, seconds)
    except Exception:
        _LOGGER.exception("Reading the relations of a path search failed")
        failed = True
    if not search.done:
        await _check(view, search, view_id=view_id, scope=scope)
        return _unfinished(view, place, search, failed=failed)
    if not search.found:
        await _check(view, search, view_id=view_id, scope=scope)
        text = (
            f"No chain of stored relationships joins {start} and {end} in what is open "
            f"to you. The search is finished. It read the relationships of every "
            f"entity that can be reached from {start}, {search.looked_at} in all. "
            "The documents can still connect the two in words."
        )
        return deliver(
            view, place, [], total=0, head=lambda _: text, max_bytes=max_bytes
        )
    return await _show(
        view,
        place,
        search,
        view_id=view_id,
        scope=scope,
        max_bytes=max_bytes,
        cursor=cursor,
    )


def _entity(view: EvidenceView, handle: str) -> RecordAddress:
    """Return the entity behind a handle.

    Raises:
        ValueError: The handle stands for no entity here.
    """
    address = view.address(handle)
    if address is None:
        raise ValueError(f"{handle}: {refusal(view, handle)[1]}")
    if address.kind is not HandleKind.ENTITY:
        raise ValueError(f"{handle} is not an entity. A path runs between two E ids.")
    return address


async def _begin(view: EvidenceView, start: str, end: str) -> _Search | None:
    """Return a new search, or None when an entity is not visible."""
    revision = await _relations_revision(view)
    groups = await visible_groups(
        view.store,
        [start, end],
        view.resolved,
        1,
        schema=view.schema,
        bodies=False,
        current_only=True,
        timeout=view.timeout,
    )
    if start not in groups or end not in groups:
        return None
    first = groups[start]
    return _Search(
        first.entity_id,
        groups[end].entity_id,
        revision=revision,
        steps={first.entity_id: 0},
        members={first.entity_id: first.member_ids},
        waiting=[first.entity_id],
    )


async def _relations_revision(view: EvidenceView) -> str:
    """Return a digest of the stated relationships that the caller may see now.

    Only the ids, types and ends are digested, so a change to a hidden passage or to
    the text of a relationship does not show here.
    """
    rows = await view.store.execute_read(
        asserted_relation_ends_query(),
        {
            "relation_types": sorted(
                relation.label for relation in view.schema.relations
            ),
            "scope_ids": sorted(view.resolved.node_ids),
            "all_documents": view.resolved.all_documents,
        },
        timeout=view.timeout,
    )
    return digest(
        sorted(
            (
                row["relation_id"],
                row["relation_type"],
                row["source_id"],
                row["target_id"],
            )
            for row in rows
        )
    )


async def _check(
    view: EvidenceView, search: _Search, *, view_id: str, scope: frozenset[str]
) -> None:
    """Check the view, then that no relationship that the search read has changed.

    Raises:
        ViewChangedError: The view or a relationship in scope changed since the search
            began.
    """
    await check_view(view, view_id=view_id, scope=scope)
    if await _relations_revision(view) != search.revision:
        raise ViewChangedError


async def _advance(view: EvidenceView, search: _Search, seconds: float | None) -> None:
    """Read on until every shortest chain is known, nothing is left, or time runs out.

    A read that fails leaves the search as it was before that read.
    """
    clock = asyncio.get_running_loop()
    stop = None if seconds is None else clock.time() + seconds
    while search.waiting:
        batch = search.waiting[:_READ_TOGETHER]
        await _read_step(view, search, batch)
        search.waiting = search.waiting[_READ_TOGETHER:]
        search.looked_at += len(batch)
        if not search.waiting and not search.found:
            reached = max(search.steps.values())
            if reached > search.steps[batch[0]]:
                search.waiting = sorted(
                    i for i, steps in search.steps.items() if steps == reached
                )
        if stop is not None and clock.time() >= stop:
            return


async def _read_step(
    view: EvidenceView, search: _Search, batch: Collection[str]
) -> None:
    """Add the relations of some entities to a search."""
    members: dict[str, list[str]] = {}

    async def ends_of(stored_ids: Collection[str]) -> dict[str, RelationEndpoint]:
        groups = await visible_groups(
            view.store,
            sorted(stored_ids),
            view.resolved,
            1,
            schema=view.schema,
            bodies=False,
            current_only=True,
            timeout=view.timeout,
        )
        members.update({g.entity_id: g.member_ids for g in groups.values()})
        return {
            stored_id: RelationEndpoint(
                stored_id=stored_id,
                entity_id=group.entity_id,
                name=group.name,
                label=group.label,
            )
            for stored_id, group in groups.items()
        }

    relations = await read_relations(
        view.store,
        view.resolved,
        view.schema,
        view.timeout,
        choice="either",
        ids=[stored for entity_id in batch for stored in search.members[entity_id]],
        ends_of=ends_of,
    )
    near_ones = set(batch)
    for relation in without_mirrors(relations):
        ends = (relation.source.entity_id, relation.target.entity_id)
        for near, far in (ends, ends[::-1]):
            if near not in near_ones:
                continue
            steps = search.steps[near] + 1
            if search.steps.setdefault(far, steps) == steps:
                search.members[far] = members[far]
                links = search.before.setdefault(far, {})
                links.setdefault(near, []).append(relation.relation_id)


def _unfinished(
    view: EvidenceView, place: Continuation, search: _Search, *, failed: bool
) -> RecordReply:
    """Return what is known so far, with a cursor that goes on from there."""
    reason = "a read failed" if failed else "it used up the time of one call"
    known = (
        f"The two are {counted(search.steps[search.end], 'step')} apart, and not every "
        "chain of that length is read yet."
        if search.found
        else "No chain was found so far. That does not show that there is none."
    )
    return RecordReply(
        view_id=view.view_id,
        text=(
            f"The search is not finished: {reason}. It read the relationships of "
            f"{counted(search.looked_at, 'entity')} and is "
            f"{counted(max(search.steps.values()), 'step')} away from the start. "
            f"{known} The cursor goes on from here and repeats nothing."
        ),
        total=0,
        next_cursor=view.keep(place),
        coverage=EvidenceCoverage.INTERRUPTED,
    )


async def _show(
    view: EvidenceView,
    place: Continuation,
    search: _Search,
    *,
    view_id: str,
    scope: frozenset[str],
    max_bytes: int | None,
    cursor: str | None,
) -> RecordReply:
    """Return the chains from a place on."""
    ways = _count_ways(search)
    total = ways[search.end]
    chains = [
        _chain(search, ways, number)
        for number in range(place.item, min(total, place.item + _CHAINS_TOGETHER))
    ]
    wanted = {
        (HandleKind.RELATIONSHIP, relation_id)
        for chain in chains
        for near, far in pairwise(chain)
        for relation_id in search.before[far][near]
    }
    loaded = await load_rows(view, sorted(wanted))
    await _check(view, search, view_id=view_id, scope=scope)
    known = {
        end.entity_id: end.name
        for relation in loaded.values()
        if isinstance(relation, DiscoveredRelation)
        for end in (relation.source, relation.target)
    }
    blocks = []
    for number, chain in enumerate(chains, start=place.item + 1):
        names = []
        for entity_id in chain:
            handle = view.handle(HandleKind.ENTITY, entity_id)
            name = known.get(entity_id)
            names.append(f"{name} [{handle}]" if name else handle)
        lines = [f"Chain {number}. Through: {'; '.join(names)}"]
        status = ItemStatus.OK
        documents: dict[str, None] = {}
        for step, (near, far) in enumerate(pairwise(chain), start=1):
            for relation_id in search.before[far][near]:
                key = (HandleKind.RELATIONSHIP, relation_id)
                row = row_block(view, *key, loaded.get(key))
                if row.status is not ItemStatus.OK:
                    status = ItemStatus.PARTIAL
                documents.update(dict.fromkeys(row.documents))
                lines.append(f"Step {step}: {row.text}")
        blocks.append(
            Block(
                f"chain {number}",
                status,
                "\n".join(lines),
                documents=tuple(documents),
            )
        )
    steps = counted(search.steps[search.end], "step")
    return deliver(
        view,
        place,
        blocks,
        total=total,
        head=lambda last: (
            f"Chains {place.item + 1} to {last} of {total}. The search is finished. "
            f"Every chain has {steps}, and no shorter one is stored. Arrows are as "
            "stored, so read each one by itself. A chain does not show a cause."
        ),
        max_bytes=max_bytes,
        cursor=cursor,
    )


def _count_ways(search: _Search) -> dict[str, int]:
    """Return how many shortest chains lead to each entity that is on one."""
    layers = [[search.end]]
    while layers[-1] != [search.start]:
        layers.append(sorted({i for far in layers[-1] for i in search.before[far]}))
    ways: dict[str, int] = defaultdict(int, {search.start: 1})
    for layer in reversed(layers[:-1]):
        for far in layer:
            ways[far] = sum(ways[near] for near in search.before[far])
    return ways


def _chain(search: _Search, ways: dict[str, int], number: int) -> list[str]:
    """Return the entities of the chain with a number, counted from zero."""
    chain = [search.end]
    while chain[-1] != search.start:
        for near in sorted(search.before[chain[-1]]):
            if number < ways[near]:
                chain.append(near)
                break
            number -= ways[near]
    return chain[::-1]
