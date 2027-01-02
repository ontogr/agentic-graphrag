"""Non-destructive match persistence and resolved-entity computation."""

from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from itertools import combinations
from typing import Any
from uuid import NAMESPACE_OID, UUID, uuid5

from pydantic import BaseModel, Field

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.entity_group import EntityGroup, GroupMember
from agrag.common.data_models.graph_record import RelationRecord, UpsertResult
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.resolved_entity import (
    RESOLVED_AS,
    RESOLVED_ENTITY_LABEL,
    BlockSource,
    MatchBlock,
    MatchRecord,
    ResolvedEntity,
)
from agrag.cypher.cutover_job_write import add_component_seeds_query
from agrag.cypher.match_blocks import list_keep_apart_query
from agrag.cypher.relations import mark_relation_texts_query
from agrag.cypher.resolution_read import (
    fetch_active_match_neighbors_query,
    fetch_active_matches_among_ids_query,
    fetch_committed_component_decided_at_query,
    fetch_entities_with_open_evidence_query,
    fetch_entity_cluster_memberships_query,
    fetch_match_endpoints_query,
    fetch_matches_among_ids_query,
    fetch_passage_positions_query,
    fetch_visible_nodes_query,
    list_matches_query,
)
from agrag.cypher.resolution_write import (
    deactivate_match_query,
    delete_entities_query,
    delete_merge_aliases_for_entities_query,
    delete_resolved_entities_query,
    replace_component_resolved_entities_query,
    upsert_matches_query,
)
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.errors import GraphStoreFenceError
from agrag.graphdb.serialize import parse_entity_node
from agrag.ingestion.match_blocks import (
    acquire_match_write_lock,
    admit_decisions,
    fetch_blocked_partners,
    write_keep_apart_blocks,
)
from agrag.ingestion.merge import compute_merge


class Component(BaseModel):
    """One active-match component reached from a set of seeds.

    Attributes:
        members: Node property dicts keyed by entity id.
        seeds: Ids of the supplied seeds that lie in this component.
    """

    members: dict[str, dict[str, Any]]
    seeds: list[str]


async def fetch_active_component_members(
    transaction: GraphStoreTransaction,
    seed_ids: Sequence[str],
) -> list[Component]:
    """Return each active-match component reached from the seeds, once.

    All seeds grow together: each step reads the neighbours of every open
    frontier in one query, so the number of reads follows the depth of the
    components and not the number of seeds. The reached edges are then split
    into components in memory, so seeds that share a component are reported on
    it once.

    Args:
        transaction: The transaction to read in.
        seed_ids: Ids of the entities to start from.

    Returns:
        One component per distinct component of visible seeds, in seed order.
        A visible seed with no matches is a component of one. An invisible
        seed has no component.
    """
    ordered_seeds = list(dict.fromkeys(seed_ids))
    params: dict[str, Any] = {"ids": ordered_seeds}
    nodes = {
        str(row["id"]): row["member"]
        for row in await transaction.execute_read(fetch_visible_nodes_query(), params)
    }
    visible_seeds = [seed_id for seed_id in ordered_seeds if seed_id in nodes]
    adjacent: dict[str, set[str]] = defaultdict(set)
    reached = set(visible_seeds)
    frontier = set(visible_seeds)
    while frontier:
        rows = await transaction.execute_read(
            fetch_active_match_neighbors_query(),
            {"ids": sorted(frontier)},
        )
        frontier = set()
        for row in rows:
            neighbor_id = str(row["neighbor_id"])
            adjacent[str(row["id"])].add(neighbor_id)
            nodes[neighbor_id] = row["member"]
            if neighbor_id not in reached:
                reached.add(neighbor_id)
                frontier.add(neighbor_id)
    component_of: dict[str, int] = {}
    member_sets: list[set[str]] = []
    for seed_id in visible_seeds:
        if seed_id in component_of:
            continue
        index = len(member_sets)
        component_of[seed_id] = index
        members = {seed_id}
        stack = [seed_id]
        while stack:
            for neighbor_id in adjacent[stack.pop()]:
                if neighbor_id not in component_of:
                    component_of[neighbor_id] = index
                    members.add(neighbor_id)
                    stack.append(neighbor_id)
        member_sets.append(members)
    seeds: list[list[str]] = [[] for _ in member_sets]
    for seed_id in visible_seeds:
        seeds[component_of[seed_id]].append(seed_id)
    return [
        Component(
            members={member_id: nodes[member_id] for member_id in sorted(members)},
            seeds=seeds[index],
        )
        for index, members in enumerate(member_sets)
    ]


# A job that hits one of these can no longer commit consistently, so a
# pending-phase handler re-raises it under every error policy instead of
# recording a stage failure and letting the job commit.
_JOB_LEVEL_ERRORS: tuple[type[Exception], ...] = (GraphStoreFenceError,)


class MatchDecision(BaseModel):
    """A confirmed non-exact entity match ready to persist.

    Attributes:
        entity_a_id: Id of the first matched entity.
        entity_b_id: Id of the second matched entity.
        comparator: Name of the rule that confirmed the match.
        score: Match score, if available.
        reasoning: Match reasoning, if available.
        decided_at: Time when the match was confirmed.
        similarity: Candidate similarity, if available.
        batch_id: Resolution batch id, if available.
    """

    entity_a_id: UUID
    entity_b_id: UUID
    comparator: str
    score: float | None = None
    reasoning: str | None = None
    decided_at: datetime
    similarity: float | None = None
    batch_id: UUID | None = None


MatchComponent = tuple[list[MatchDecision], list[Entity]]
"""One connected component: its match decisions and its raw member entities."""


class RebuildResult(BaseModel):
    """Derived entities created and match decisions that were refused."""

    resolved_entities: list[ResolvedEntity] = Field(default_factory=list)
    refused_decisions: list[MatchDecision] = Field(default_factory=list)


class DeactivationResult(BaseModel):
    """Resolved entities created after a match correction.

    ``still_connected_pairs`` lists endpoint pairs that remain joined through
    other active matches after the deactivation.
    """

    resolved_entities: list[ResolvedEntity]
    still_connected_pairs: list[tuple[UUID, UUID]] = Field(default_factory=list)


class PruningResult(BaseModel):
    """Ids removed by deletion-triggered pruning, and the groups left to rebuild.

    Attributes:
        removed_entity_ids: The entities that were deleted.
        seed_ids: The remaining members of the groups the deleted entities
            belonged to. The caller rebuilds those groups.
    """

    removed_entity_ids: list[UUID]
    seed_ids: list[UUID]


def match_decision_components(
    decisions: list[MatchDecision],
) -> list[list[MatchDecision]]:
    """Group persisted match decisions by their connected raw component."""
    parent: dict[UUID, UUID] = {}

    def find(entity_id: UUID) -> UUID:
        parent.setdefault(entity_id, entity_id)
        if parent[entity_id] != entity_id:
            parent[entity_id] = find(parent[entity_id])
        return parent[entity_id]

    for decision in decisions:
        left_root = find(decision.entity_a_id)
        right_root = find(decision.entity_b_id)
        if left_root != right_root:
            parent[right_root] = left_root

    components: dict[UUID, list[MatchDecision]] = defaultdict(list)
    for decision in decisions:
        components[find(decision.entity_a_id)].append(decision)
    ordered_components = sorted(
        components.values(),
        key=lambda component: min(
            str(entity_id)
            for decision in component
            for entity_id in (decision.entity_a_id, decision.entity_b_id)
        ),
    )
    return [
        sorted(
            component,
            key=lambda decision: str(
                match_id_for(decision.entity_a_id, decision.entity_b_id)
            ),
        )
        for component in ordered_components
    ]


def match_id_for(entity_a_id: UUID, entity_b_id: UUID) -> UUID:
    """Return the order-independent deterministic id for an entity match."""
    first, second = sorted((entity_a_id, entity_b_id), key=str)
    return uuid5(NAMESPACE_OID, f"MATCHES:{first}:{second}")


async def _in_text_order(
    transaction: GraphStoreTransaction, members: list[Entity]
) -> list[Entity]:
    """Return the members in the order their first passages appear in the text.

    A member's place is its earliest committed passage, by document key and
    chunk index. A member with no committed passage goes last. Ties are broken
    by id.
    """
    rows = await transaction.execute_read(
        fetch_passage_positions_query(),
        {"ids": [str(member.id) for member in members]},
    )
    first_passage: dict[UUID, tuple[str, int]] = {}
    for row in rows:
        entity_id = UUID(str(row["entity_id"]))
        position = (str(row["document_key"]), int(row["chunk_index"]))
        current = first_passage.get(entity_id)
        if current is None or position < current:
            first_passage[entity_id] = position
    return sorted(
        members,
        key=lambda member: (
            member.id not in first_passage,
            first_passage.get(member.id, ("", 0)),
            str(member.id),
        ),
    )


async def compute_resolved_entity(
    members: list[Entity],
    schema: GraphSchema,
) -> ResolvedEntity:
    """Compute a resolved entity from its current member data only.

    The description joins the members in the order given, so callers pass the
    members in text order. The stored member ids are sorted by id.
    """
    if len(members) < 2:
        raise ValueError("A resolved entity requires at least two members")
    labels = {member.label for member in members}
    if len(labels) != 1:
        raise ValueError("Resolved entity members must share a label")
    plan = await compute_merge(
        existing_entities=members,
        mentions=[],
        schema=schema,
    )
    group = EntityGroup(
        members=[
            GroupMember(
                id=member.id,
                name=member.name,
                passage_count=len(member.source_chunk_ids),
            )
            for member in sorted(members, key=lambda member: str(member.id))
        ]
    )
    return ResolvedEntity(
        id=uuid5(
            NAMESPACE_OID,
            "RESOLVED:"
            + ":".join(sorted(map(str, labels)))
            + ":"
            + ":".join(sorted(str(member.id) for member in members)),
        ),
        label=plan.survivor.label,
        name=group.shown_name,
        properties=plan.survivor.properties,
        member_ids=sorted((member.id for member in members), key=str),
    )


async def _remove_memberships(
    transaction: GraphStoreTransaction, member_ids: list[str]
) -> None:
    """Remove the members from their resolved entities and mark their relations.

    A change of a group can change a shown name, so the stored texts of the
    relationships at the members are marked to be checked. The mark is its own
    statement because members that are matched for the first time have no
    membership to remove.

    Args:
        transaction: The transaction the writes join.
        member_ids: The entities whose group changes.
    """
    parameters = {"member_ids": member_ids}
    await transaction.execute_write(
        replace_component_resolved_entities_query(), parameters
    )
    await transaction.execute_write(
        mark_relation_texts_query(of_members=True), parameters
    )


async def _upsert_match(
    transaction: GraphStoreTransaction, decision: MatchDecision
) -> None:
    """Record one match edge inside an open transaction, active again if it existed.

    Raises:
        ValueError: One of the two entities does not exist.
    """
    first_id, second_id = sorted((decision.entity_a_id, decision.entity_b_id), key=str)
    match_rows = await transaction.execute_write(
        upsert_matches_query(),
        {
            "entity_a_id": str(first_id),
            "entity_b_id": str(second_id),
            "match_id": str(match_id_for(first_id, second_id)),
            "comparator": decision.comparator,
            "score": decision.score,
            "reasoning": decision.reasoning,
            "decided_at": decision.decided_at.isoformat(),
            "similarity": decision.similarity,
            "batch_id": str(decision.batch_id)
            if decision.batch_id is not None
            else None,
        },
    )
    if not match_rows:
        raise ValueError("Cannot rebuild a match whose entities do not exist")


def _connected_sets(
    nodes: set[UUID], adjacency: dict[UUID, set[UUID]]
) -> list[set[UUID]]:
    """Split nodes into connected sets, following only edges between those nodes.

    The sets come back ordered by their smallest id.
    """
    remaining = set(nodes)
    sets: list[set[UUID]] = []
    while remaining:
        start = min(remaining, key=str)
        connected = {start}
        stack = [start]
        while stack:
            for neighbor in adjacency[stack.pop()] & nodes:
                if neighbor not in connected:
                    connected.add(neighbor)
                    stack.append(neighbor)
        sets.append(connected)
        remaining -= connected
    return sets


async def _relink_remaining_parts(
    transaction: GraphStoreTransaction,
    orphan_ids: set[UUID],
    kept_ids: set[UUID],
) -> None:
    """Link the kept members that only the orphans connected, inside a transaction.

    Two kept members are joined when they lie in one component of active matches
    among the orphans and kept members, but not in one component of active matches
    among the kept members alone. The new match copies the comparator and decided
    time of the latest active match the orphans held in that component. A pair
    with an inactive match is never linked again, and neither is a pair the
    keep apart blocks separate. Matches are written only between parts of the
    same component, so nothing is linked that was not already connected.
    """
    rows = await transaction.execute_read(
        fetch_matches_among_ids_query(),
        {"ids": sorted(str(entity_id) for entity_id in orphan_ids | kept_ids)},
    )
    adjacency: dict[UUID, set[UUID]] = defaultdict(set)
    inactive_pairs: set[frozenset[UUID]] = set()
    removed_links: list[MatchDecision] = []
    for row in rows:
        first_id = UUID(str(row["entity_a_id"]))
        second_id = UUID(str(row["entity_b_id"]))
        if not row["active"]:
            inactive_pairs.add(frozenset((first_id, second_id)))
            continue
        adjacency[first_id].add(second_id)
        adjacency[second_id].add(first_id)
        if first_id in orphan_ids or second_id in orphan_ids:
            removed_links.append(
                MatchDecision(
                    entity_a_id=first_id,
                    entity_b_id=second_id,
                    comparator=str(row["comparator"]),
                    decided_at=datetime.fromisoformat(str(row["decided_at"])),
                )
            )
    if not removed_links:
        return
    blocked_partners = await fetch_blocked_partners(
        transaction, sorted(kept_ids, key=str)
    )
    for component in _connected_sets(orphan_ids | kept_ids, adjacency):
        if not component & orphan_ids:
            continue
        parts = _connected_sets(component & kept_ids, adjacency)
        if len(parts) < 2:
            continue
        latest = max(
            (link for link in removed_links if link.entity_a_id in component),
            key=lambda link: link.decided_at,
        )
        group_of: dict[UUID, set[UUID]] = {
            member_id: part for part in parts for member_id in part
        }
        for first_part, second_part in combinations(parts, 2):
            first_member = next(iter(first_part))
            second_member = next(iter(second_part))
            if group_of[first_member] is group_of[second_member]:
                continue
            pair = next(
                (
                    (first_id, second_id)
                    for first_id in sorted(first_part, key=str)
                    for second_id in sorted(second_part, key=str)
                    if frozenset((first_id, second_id)) not in inactive_pairs
                ),
                None,
            )
            if pair is None:
                continue
            decision = MatchDecision(
                entity_a_id=pair[0],
                entity_b_id=pair[1],
                comparator=latest.comparator,
                decided_at=latest.decided_at,
            )
            admitted, _ = admit_decisions(
                [decision],
                group_of=group_of,
                blocked_partners=blocked_partners,
                names={},
            )
            for admitted_decision in admitted:
                await _upsert_match(transaction, admitted_decision)


def _raise_for_write_failure(result: UpsertResult | None) -> None:
    """Raise when a graph-store bulk write reports isolated failures."""
    if result is None or not result.failures:
        return
    failures = "; ".join(
        f"{failure.id}: {failure.error_message}" for failure in result.failures
    )
    raise RuntimeError(f"Could not rebuild resolved entity: {failures}")


async def write_matches_and_rebuild(  # noqa: PLR0915
    decisions: list[MatchDecision],
    *,
    graph_store: GraphStore,
    schema: GraphSchema,
    members: list[Entity],
    model_blocks: Sequence[tuple[UUID, UUID]] = (),
    remove_pairs: Sequence[tuple[UUID, UUID]] = (),
    pending_check: Callable[[GraphStoreTransaction], Awaitable[None]] | None = None,
    all_or_nothing: bool = False,
    on_written: Callable[[GraphStoreTransaction], Awaitable[None]] | None = None,
) -> RebuildResult:
    """Persist admitted matches, remove others, and rebuild the groups they change.

    Each decision is checked against the group it would join. A decision that
    would join a keep apart pair, or a group whose names carry conflicting
    numbers, is refused before any edge is written. Matches between the two ends
    of a ``remove_pairs`` entry are deactivated. The check then uses the groups
    as they are without those matches, so two ends that stay connected through
    another entity remain one group.

    The checks, matches, removals and resolved entities are written in one
    transaction. Each group that still has two or more entities gets a resolved
    entity. An entity left alone has none.

    With ``all_or_nothing``, the admission check runs before any write, and
    a refused decision leaves the store unchanged.

    Args:
        decisions: The confirmed matches to persist. May be empty when
            ``remove_pairs`` is given.
        graph_store: Where matches and resolved entities are written.
        schema: The schema the members belong to.
        members: The component members the resolved node is computed from.
        model_blocks: Fresh no-match pairs to record as model blocks before
            the admission check runs.
        remove_pairs: Pairs of entities whose active match this call
            deactivates, in either direction.
        pending_check: Runs in that transaction under the match write lock,
            before the first write. It raises to abort the write.
        all_or_nothing: When True and a decision is refused, nothing is
            written. The result then holds only ``refused_decisions``.
        on_written: Runs last in the same transaction, after the resolved
            entities are written. It is skipped when a decision was refused and
            no resolved entity was rebuilt.

    Returns:
        The rebuilt resolved entities and the decisions the admission check
        refused.

    Raises:
        ValueError: No decisions and no removed pairs are supplied, or a
            decision references a member outside the supplied component.
    """
    if not decisions and not remove_pairs:
        raise ValueError("At least one match decision or removed pair is required")
    members = sorted(members, key=lambda member: str(member.id))
    member_ids = {member.id for member in members}
    if any(
        decision.entity_a_id not in member_ids or decision.entity_b_id not in member_ids
        for decision in decisions
    ):
        raise ValueError(
            "Every match decision must reference a supplied component member"
        )

    await graph_store.register_relation_types([RESOLVED_AS])
    decided_at = max((decision.decided_at for decision in decisions), default=None)
    removed = {frozenset(pair) for pair in remove_pairs}

    async def prepare(  # noqa: PLR0912, PLR0915
        transaction: GraphStoreTransaction,
    ) -> tuple[list[list[Entity]], list[MatchDecision]]:
        await acquire_match_write_lock(transaction)
        if pending_check is not None:
            await pending_check(transaction)
        if model_blocks and not all_or_nothing:
            await write_keep_apart_blocks(
                transaction, model_blocks, block_source=BlockSource.MODEL
            )
        decision_ids = [
            str(entity_id)
            for decision in decisions
            for entity_id in (decision.entity_a_id, decision.entity_b_id)
        ]
        removed_ids = [str(entity_id) for pair in remove_pairs for entity_id in pair]
        components = await fetch_active_component_members(
            transaction, [*decision_ids, *removed_ids]
        )
        entity_by_id = {member.id: member for member in members}
        groups: list[set[UUID]] = []
        for component in components:
            group: set[UUID] = set()
            for node in component.members.values():
                entity = parse_entity_node(node)
                if entity is None:
                    continue
                entity_by_id[entity.id] = entity
                group.add(entity.id)
            groups.append(group)
        component_ids = {member_id for group in groups for member_id in group}
        removed_matches: list[UUID] = []
        if removed:
            active = await transaction.execute_read(
                fetch_active_matches_among_ids_query(),
                {"ids": sorted(str(member_id) for member_id in component_ids)},
            )
            adjacency: dict[UUID, set[UUID]] = defaultdict(set)
            for row in active:
                first_id = UUID(str(row["entity_a_id"]))
                second_id = UUID(str(row["entity_b_id"]))
                if frozenset((first_id, second_id)) in removed:
                    removed_matches.append(UUID(str(row["match_id"])))
                    continue
                adjacency[first_id].add(second_id)
                adjacency[second_id].add(first_id)
            groups = _connected_sets(component_ids, adjacency)
        group_of: dict[UUID, set[UUID]] = {}
        for group in groups:
            for member_id in group:
                group_of[member_id] = group
        blocked_partners = await fetch_blocked_partners(transaction, list(group_of))
        for first_id, second_id in model_blocks:
            blocked_partners.setdefault(first_id, set()).add(second_id)
            blocked_partners.setdefault(second_id, set()).add(first_id)
        admitted, refused = admit_decisions(
            decisions,
            group_of=group_of,
            blocked_partners=blocked_partners,
            names={key: entity.name for key, entity in entity_by_id.items()},
        )
        if all_or_nothing:
            if refused:
                return [], refused
            if model_blocks:
                await write_keep_apart_blocks(
                    transaction, model_blocks, block_source=BlockSource.MODEL
                )
        for match_id in removed_matches:
            await transaction.execute_write(
                deactivate_match_query(), {"match_id": str(match_id)}
            )
        for decision in admitted:
            await _upsert_match(transaction, decision)
        # Not only when a match was removed: an earlier write that stopped partway
        # can have removed the match and left the memberships.
        if remove_pairs:
            await _remove_memberships(
                transaction,
                [str(member_id) for member_id in sorted(component_ids, key=str)],
            )
        admitted_seeds = [
            str(entity_id)
            for decision in admitted
            for entity_id in (decision.entity_a_id, decision.entity_b_id)
        ]
        components = await fetch_active_component_members(
            transaction, [*admitted_seeds, *removed_ids]
        )
        parts: dict[frozenset[UUID], list[Entity]] = {}
        for component in components:
            part_ids: set[UUID] = set()
            for node in component.members.values():
                entity = parse_entity_node(node)
                if entity is None:
                    continue
                entity_by_id[entity.id] = entity
                part_ids.add(entity.id)
            key = frozenset(part_ids)
            if key not in parts:
                parts[key] = sorted(
                    (entity_by_id[member_id] for member_id in key),
                    key=lambda member: str(member.id),
                )
        return list(parts.values()), refused

    async def persist(
        transaction: GraphStoreTransaction,
        computed: list[tuple[ResolvedEntity, list[Entity]]],
        refused: list[MatchDecision],
    ) -> RebuildResult:
        resolved_entities: list[ResolvedEntity] = []
        for resolved, part in computed:
            await _write_resolved_entity(
                transaction,
                resolved,
                part,
                decided_at=decided_at,
            )
            resolved_entities.append(resolved)
        return RebuildResult(
            resolved_entities=resolved_entities,
            refused_decisions=refused,
        )

    async def write(transaction: GraphStoreTransaction) -> RebuildResult:
        parts, refused = await prepare(transaction)
        computed = [
            (
                await compute_resolved_entity(
                    await _in_text_order(transaction, part), schema
                ),
                part,
            )
            for part in parts
            if len(part) >= 2
        ]
        result = await persist(transaction, computed, refused)
        if on_written is not None and (computed or not refused):
            await on_written(transaction)
        return result

    return await graph_store.run_in_transaction(write)


async def rebuild_resolved_entities(
    seed_ids: list[UUID],
    *,
    graph_store: GraphStore,
    schema: GraphSchema,
) -> list[RebuildResult]:
    """Rebuild the resolved entity of each committed component from its seeds.

    The matches already exist, so no match decision is written or changed.
    The resolved nodes and their ``RESOLVED_AS`` memberships are rebuilt,
    each membership carrying the newest committed match time when one
    exists. Each component is read as it stands now, replacing whatever
    resolved entities its members belonged to. A seed whose entity is
    gone is skipped. A component with fewer than two members gets no
    resolved entity, and the resolved entity its seed belonged to is removed
    when nothing else is left in it. Safe to run again on the same seeds.

    Args:
        seed_ids: One member id per component to rebuild. Seeds that share a
            component rebuild it once.
        graph_store: Where the components are read and rewritten.
        schema: The schema the members belong to.

    Returns:
        One result per component that still has a resolved entity, in seed
        order.
    """
    results: list[RebuildResult] = []
    rebuilt_member_ids: set[UUID] = set()
    for seed_id in dict.fromkeys(seed_ids):
        if seed_id in rebuilt_member_ids:
            continue

        async def rebuild(
            transaction: GraphStoreTransaction,
            seed_id: UUID = seed_id,
        ) -> tuple[RebuildResult, list[Entity]]:
            components = await fetch_active_component_members(
                transaction, [str(seed_id)]
            )
            members = sorted(
                {
                    entity.id: entity
                    for component in components
                    for node in component.members.values()
                    if (entity := parse_entity_node(node)) is not None
                }.values(),
                key=lambda member: str(member.id),
            )
            if len(members) < 2:
                await _remove_memberships(
                    transaction, [str(member.id) for member in members]
                )
                return RebuildResult(), members
            decided_at_rows = await transaction.execute_read(
                fetch_committed_component_decided_at_query(),
                {"member_ids": [str(member.id) for member in members]},
            )
            decided_at_values = [
                datetime.fromisoformat(str(row["decided_at"]))
                for row in decided_at_rows
                if row.get("decided_at") is not None
            ]
            resolved = await compute_resolved_entity(
                await _in_text_order(transaction, members), schema
            )
            await _write_resolved_entity(
                transaction,
                resolved,
                members,
                decided_at=max(decided_at_values, default=None),
            )
            return RebuildResult(resolved_entities=[resolved]), members

        await graph_store.register_relation_types([RESOLVED_AS])
        result, members = await graph_store.run_in_transaction(rebuild)
        rebuilt_member_ids.update(member.id for member in members)
        if not result.resolved_entities:
            continue
        results.append(result)
    return results


async def _write_resolved_entity(
    transaction: GraphStoreTransaction,
    resolved: ResolvedEntity,
    members: list[Entity],
    *,
    decided_at: datetime | None,
) -> None:
    """Replace the resolved entity of one component inside an open transaction.

    Args:
        transaction: The transaction the writes join.
        resolved: The resolved entity computed from ``members``.
        members: The component's current members.
        decided_at: When the newest match was decided, stored on each
            membership edge. None stores no timestamp.
    """
    await _remove_memberships(transaction, [str(member.id) for member in members])
    _raise_for_write_failure(
        await transaction.upsert_nodes(
            RESOLVED_ENTITY_LABEL, [resolved.to_node_record()]
        )
    )
    _raise_for_write_failure(
        await transaction.upsert_relations(
            [
                RelationRecord(
                    id=uuid5(NAMESPACE_OID, f"RESOLVED_AS:{member.id}:{resolved.id}"),
                    type=RESOLVED_AS,
                    start_id=member.id,
                    end_id=resolved.id,
                    properties=(
                        {}
                        if decided_at is None
                        else {"decided_at": decided_at.isoformat()}
                    ),
                )
                for member in members
            ]
        )
    )


async def deactivate_match_and_rebuild(  # noqa: PLR0915
    match_id: UUID,
    *,
    graph_store: GraphStore,
    schema: GraphSchema,
    block_source: BlockSource | None = None,
) -> DeactivationResult:
    """Deactivate a match and rebuild the components it separated.

    When ``block_source`` is set, the two endpoints also get a keep apart
    block in the same transaction, so later adds and re-evaluations cannot
    restore the match. Re-evaluation leaves ``block_source`` unset.
    """

    async def deactivate(transaction: GraphStoreTransaction) -> DeactivationResult:  # noqa: PLR0912
        await acquire_match_write_lock(transaction)
        endpoint_rows = await transaction.execute_read(
            fetch_match_endpoints_query(), {"match_id": str(match_id)}
        )
        if not endpoint_rows:
            raise ValueError(f"Match {match_id} does not exist")
        endpoints: list[UUID] = []
        for row in endpoint_rows:
            for key in ("a", "b"):
                entity = parse_entity_node(row.get(key))
                if entity is not None:
                    endpoints.append(entity.id)
        if len(set(endpoints)) != 2:
            raise ValueError(f"Match {match_id} has invalid endpoints")
        if not await transaction.execute_write(
            deactivate_match_query(), {"match_id": str(match_id)}
        ):
            raise ValueError(f"Match {match_id} does not exist")
        if block_source is not None:
            first, second = sorted(set(endpoints), key=str)
            await write_keep_apart_blocks(
                transaction, [(first, second)], block_source=block_source
            )
        reached_components = await fetch_active_component_members(
            transaction, [str(endpoint_id) for endpoint_id in endpoints]
        )
        components: dict[frozenset[UUID], list[Entity]] = {}
        for reached in reached_components:
            members = [
                entity
                for node in reached.members.values()
                if (entity := parse_entity_node(node)) is not None
            ]
            if members:
                components[frozenset(member.id for member in members)] = members
        endpoint_set = set(endpoints)
        first, second = sorted(endpoint_set, key=str)
        still_connected_pairs = [
            (first, second)
            for members in components.values()
            if endpoint_set <= {member.id for member in members}
        ][:1]
        all_member_ids = sorted(
            {member.id for members in components.values() for member in members},
            key=str,
        )
        await _remove_memberships(
            transaction, [str(member_id) for member_id in all_member_ids]
        )
        rebuilt: list[ResolvedEntity] = []
        for members in sorted(
            components.values(),
            key=lambda component: min(str(member.id) for member in component),
        ):
            if len(members) < 2:
                continue
            resolved = await compute_resolved_entity(
                await _in_text_order(transaction, members), schema
            )
            _raise_for_write_failure(
                await transaction.upsert_nodes(
                    RESOLVED_ENTITY_LABEL, [resolved.to_node_record()]
                )
            )
            _raise_for_write_failure(
                await transaction.upsert_relations(
                    [
                        RelationRecord(
                            id=uuid5(
                                NAMESPACE_OID,
                                f"RESOLVED_AS:{member.id}:{resolved.id}",
                            ),
                            type=RESOLVED_AS,
                            start_id=member.id,
                            end_id=resolved.id,
                            properties={},
                        )
                        for member in sorted(members, key=lambda member: str(member.id))
                    ]
                )
            )
            rebuilt.append(resolved)
        return DeactivationResult(
            resolved_entities=rebuilt,
            still_connected_pairs=still_connected_pairs,
        )

    await graph_store.register_relation_types([RESOLVED_AS])
    return await graph_store.run_in_transaction(deactivate)


def _uuid_list(rows: object, key: str) -> list[UUID]:
    """Parse string ids out of graph-store rows, skipping unreadable ones."""
    parsed: list[UUID] = []
    if not isinstance(rows, list):
        return parsed
    for row in rows:
        if not isinstance(row, dict):
            continue
        value = row.get(key)
        if isinstance(value, list):
            for item in value:
                try:
                    parsed.append(UUID(str(item)))
                except ValueError:
                    continue
        elif value is not None:
            try:
                parsed.append(UUID(str(value)))
            except ValueError:
                continue
    return parsed


async def prune_orphaned_entities(
    candidate_entity_ids: list[UUID],
    *,
    graph_store: GraphStore,
) -> PruningResult:
    """Delete candidates with no open-chunk evidence and report their groups.

    A candidate mentioned by any chunk with an open HAS_PART edge keeps its
    node. Any other candidate is deleted with its incident edges, and its merge
    aliases are deleted too, so re-ingesting a pruned name starts clean instead
    of colliding with an alias that points at a missing node.

    Before the delete, remaining members that only the deleted entities
    connected are matched to each other, so a group stays together when the
    entity that linked it is removed. The relink and the delete run in one
    transaction under the match write lock. Pairs kept apart, and pairs with an
    inactive match, are never matched.

    A group that loses every member is deleted. The remaining members of the
    other groups are returned as ``seed_ids``, and the caller rebuilds those
    groups. They are first recorded on the job that prunes, so a run that stops
    after the delete can still find the groups.

    Only the supplied candidates are ever deleted. Evidence is checked per
    candidate id, never with a graph-wide scan.
    """
    unique_ids = list(dict.fromkeys(candidate_entity_ids))
    empty = PruningResult(removed_entity_ids=[], seed_ids=[])
    if not unique_ids:
        return empty
    evidenced_rows = await graph_store.execute_read(
        fetch_entities_with_open_evidence_query(),
        {"ids": [str(entity_id) for entity_id in unique_ids]},
    )
    evidenced = set(_uuid_list(evidenced_rows, "id"))
    orphans = {str(item) for item in unique_ids if item not in evidenced}
    if not orphans:
        return empty
    membership_rows = await graph_store.execute_read(
        fetch_entity_cluster_memberships_query(),
        {"ids": sorted(orphans)},
    )
    remaining = {
        str(row["resolved_id"]): [
            str(member) for member in row["member_ids"] if str(member) not in orphans
        ]
        for row in membership_rows
    }
    seed_ids = list(dict.fromkeys(m for members in remaining.values() for m in members))
    if seed_ids:
        await graph_store.execute_write(
            add_component_seeds_query(),
            {"entity_ids": sorted(orphans), "seed_ids": seed_ids},
        )
    emptied = [resolved_id for resolved_id, members in remaining.items() if not members]
    if emptied:
        await graph_store.execute_write(
            delete_resolved_entities_query(), {"ids": emptied}
        )

    async def relink_and_delete(transaction: GraphStoreTransaction) -> list[UUID]:
        await acquire_match_write_lock(transaction)
        await _relink_remaining_parts(
            transaction,
            {UUID(item) for item in orphans},
            {UUID(item) for item in seed_ids},
        )
        deleted_rows = await transaction.execute_write(
            delete_entities_query(), {"ids": sorted(orphans)}
        )
        return _uuid_list(deleted_rows, "entity_id")

    removed = await graph_store.run_in_transaction(relink_and_delete)
    await graph_store.execute_write(
        delete_merge_aliases_for_entities_query(),
        {"ids": [str(entity_id) for entity_id in removed]},
    )
    # The delete checks the evidence again, so an entity can survive it.
    survivors = sorted(orphans - {str(entity_id) for entity_id in removed})
    return PruningResult(
        removed_entity_ids=removed,
        seed_ids=[UUID(item) for item in [*seed_ids, *survivors]],
    )


PAGE_SIZE_DEFAULT = 100
PAGE_SIZE_MAX = 500


def _page_size(limit: int) -> int:
    """Clamp a requested page size to the supported range."""
    return min(max(limit, 1), PAGE_SIZE_MAX)


async def list_matches(
    graph_store: GraphStore,
    *,
    entity_id: UUID | None = None,
    limit: int = PAGE_SIZE_DEFAULT,
    after_key: tuple[str, str] | None = None,
) -> list[MatchRecord]:
    """Return committed match records in decided-time order.

    Args:
        graph_store: The graph holding the match edges.
        entity_id: When set, only matches touching this entity are returned.
        limit: Maximum rows, between 1 and 500. Defaults to 100.
        after_key: Keyset cursor ``(decided_at, id)`` from the last row of a
            previous page, or None for the first page.

    Returns:
        The match records, in ascending decided-time and id order.
    """
    params: dict[str, object] = {
        "entity_id": str(entity_id) if entity_id is not None else None,
        "after_decided_at": after_key[0] if after_key is not None else None,
        "after_id": after_key[1] if after_key is not None else None,
        "limit": _page_size(limit),
    }
    rows = await graph_store.execute_read(list_matches_query(), params)
    return [MatchRecord.model_validate(row) for row in rows if isinstance(row, dict)]


async def list_match_blocks(
    graph_store: GraphStore,
    *,
    limit: int = PAGE_SIZE_DEFAULT,
    after_key: tuple[str, str] | None = None,
) -> list[MatchBlock]:
    """Return committed keep apart blocks in creation-time order.

    Args:
        graph_store: The graph holding the blocks.
        limit: Maximum rows, between 1 and 500. Defaults to 100.
        after_key: Keyset cursor ``(created_at, id)`` from the last row of a
            previous page, or None for the first page.

    Returns:
        The keep apart blocks, in ascending creation-time and id order.
    """
    params: dict[str, object] = {
        "after_created_at": after_key[0] if after_key is not None else None,
        "after_id": after_key[1] if after_key is not None else None,
        "limit": _page_size(limit),
    }
    rows = await graph_store.execute_read(list_keep_apart_query(), params)
    return [MatchBlock.model_validate(row) for row in rows if isinstance(row, dict)]
