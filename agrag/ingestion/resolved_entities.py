"""Non-destructive match persistence and resolved-entity computation."""

from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import Any
from uuid import NAMESPACE_OID, UUID, uuid5

from pydantic import BaseModel, Field

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.entity_group import EntityGroup, GroupMember
from agrag.common.data_models.graph_record import (
    DeferredWrites,
    RelationRecord,
    UpsertResult,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.resolved_entity import (
    RESOLVED_AS,
    RESOLVED_ENTITY_LABEL,
    BlockSource,
    MatchBlock,
    MatchRecord,
    ResolvedEntity,
)
from agrag.common.data_models.vector_record import VectorKind
from agrag.cypher.cutover_job_write import add_component_seeds_query
from agrag.cypher.match_blocks import list_keep_apart_query
from agrag.cypher.resolution_read import (
    fetch_active_match_neighbors_query,
    fetch_committed_component_decided_at_query,
    fetch_entities_with_open_evidence_query,
    fetch_entity_cluster_memberships_query,
    fetch_match_endpoints_query,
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
from agrag.ingestion._deferred import run_staged_transaction
from agrag.ingestion.match_blocks import (
    acquire_match_write_lock,
    admit_decisions,
    fetch_blocked_partners,
    write_keep_apart_blocks,
)
from agrag.ingestion.merge import compute_merge
from agrag.ingestion.resolve.resolver import ResolvedMatch
from agrag.ingestion.resolve.zone_classifier import DIGIT_TOKEN_PATTERN
from agrag.ingestion.vector_sync import VectorSync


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
    job_id: str | None,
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
        job_id: The in-flight job's id, or None outside a job.

    Returns:
        One component per distinct component of visible seeds, in seed order.
        A visible seed with no matches is a component of one. An invisible
        seed has no component.
    """
    ordered_seeds = list(dict.fromkeys(seed_ids))
    params: dict[str, Any] = {"ids": ordered_seeds, "job_id": job_id}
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
            {"ids": sorted(frontier), "job_id": job_id},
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


class ResolvedEntityWriteError(Exception):
    """A job wrote its match edges but not the resolved entity built from them.

    The edges carry the job's tag. Committing the job would publish matches
    whose resolved entity is missing, so the job must fail as a whole under
    every error policy.
    """


# A job that hits one of these can no longer commit consistently, so a
# pending-phase handler re-raises it under every error policy instead of
# recording a stage failure and letting the job commit.
_JOB_LEVEL_ERRORS: tuple[type[Exception], ...] = (
    GraphStoreFenceError,
    ResolvedEntityWriteError,
)


class MatchDecision(BaseModel):
    """A confirmed non-exact entity match ready to persist.

    Attributes:
        entity_a_id: Id of the first matched entity.
        entity_b_id: Id of the second matched entity.
        comparator: Name of the comparator that confirmed the match.
        score: Comparator score, if available.
        reasoning: Comparator reasoning, if available.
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
    removed_entity_ids: list[UUID] = Field(default_factory=list)
    refused_decisions: list[MatchDecision] = Field(default_factory=list)


class DeactivationResult(BaseModel):
    """Resolved entities created after a match correction and stale ids removed.

    ``still_connected_pairs`` lists endpoint pairs that remain joined through
    other active matches after the deactivation.
    """

    resolved_entities: list[ResolvedEntity]
    removed_entity_ids: list[UUID]
    still_connected_pairs: list[tuple[UUID, UUID]] = Field(default_factory=list)


class PruningResult(BaseModel):
    """Ids removed by deletion-triggered pruning, and the groups left to rebuild.

    Attributes:
        removed_entity_ids: The entities that were deleted.
        removed_resolved_entity_ids: The groups that lost every member.
        seed_ids: The remaining members of the groups the deleted entities
            belonged to. The caller rebuilds those groups.
    """

    removed_entity_ids: list[UUID]
    removed_resolved_entity_ids: list[UUID]
    seed_ids: list[UUID]


def decisions_by_component(
    matches: list[ResolvedMatch], mention_to_entity: dict[int, UUID]
) -> list[list[MatchDecision]]:
    """Map resolution evidence to raw ids and group it by connected component."""
    decisions: list[MatchDecision] = []
    seen_match_ids: set[UUID] = set()
    for match in matches:
        left_id = mention_to_entity.get(match.left_index)
        right_id = mention_to_entity.get(match.right_index)
        if left_id is None or right_id is None or left_id == right_id:
            continue
        match_id = match_id_for(left_id, right_id)
        if match_id in seen_match_ids:
            continue
        seen_match_ids.add(match_id)
        decisions.append(
            MatchDecision(
                entity_a_id=left_id,
                entity_b_id=right_id,
                comparator=match.comparator,
                score=match.score,
                reasoning=match.reasoning,
                decided_at=match.decided_at,
                similarity=match.similarity,
                batch_id=match.batch_id,
            )
        )

    return match_decision_components(decisions)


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


async def compute_resolved_entity(
    members: list[Entity],
    schema: GraphSchema,
) -> ResolvedEntity:
    """Compute a resolved entity from its current member data only."""
    if len(members) < 2:
        raise ValueError("A resolved entity requires at least two members")
    members = sorted(members, key=lambda member: str(member.id))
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
            for member in members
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
    pending_job_id: str | None = None,
    deferred: DeferredWrites | None = None,
    vector_sync: VectorSync | None = None,
    model_blocks: Sequence[tuple[UUID, UUID]] = (),
    pending_check: Callable[[GraphStoreTransaction], Awaitable[None]] | None = None,
    all_or_nothing: bool = False,
    on_written: Callable[[GraphStoreTransaction], Awaitable[None]] | None = None,
) -> RebuildResult:
    """Persist admitted matches and rebuild each component they change.

    Decisions that would join a keep apart pair, or groups with different
    number tokens, are refused before any edge is written. The refetch after
    the admitted writes can return parts that are no longer connected, and
    each part gets its own resolved entity.

    Outside a job, the checks, matches and resolved entities are written in
    one transaction. For a job's writes they use two transactions, with the
    resolved-entity summaries between them so a slow summary does not hold
    the job's lock.

    With ``all_or_nothing``, the admission check runs before any write, and
    a refused decision leaves the store unchanged.

    Args:
        decisions: The confirmed matches to persist.
        graph_store: Where matches and resolved entities are written.
        schema: The schema the members belong to.
        members: The component members the resolved node is computed from.
        pending_job_id: The in-flight Cutover Job's id, tagging the writes
            until that job commits. None writes untagged rows.
        deferred: Receives writes over committed rows. Required when
            ``pending_job_id`` is set.
        vector_sync: Removes stale resolved-entity vectors when set.
        model_blocks: Fresh no-match pairs to record as model blocks before
            the admission check runs.
        pending_check: Runs in that transaction under the match write lock,
            before the first write. It raises to abort the write.
        all_or_nothing: When True and a decision is refused, nothing is
            written. The result then holds only ``refused_decisions``. Not
            for a job's writes.
        on_written: Runs in the same transaction after the resolved entities
            are written. It is skipped when nothing was written. Not for a
            job's writes.

    Returns:
        The rebuilt resolved entities, the derived ids replaced, and the
        decisions the admission check refused.

    Raises:
        ValueError: No decisions are supplied, a decision references a
            member outside the supplied component, or ``pending_job_id`` is
            set and ``deferred`` is None, or ``pending_job_id`` is set with
            ``all_or_nothing`` or ``on_written``.
        GraphStoreFenceError: The job no longer holds a live lease. Raised under
            every error policy.
        ResolvedEntityWriteError: A job's matches were written but its
            resolved entity was not. The caller must fail the job.
    """
    if not decisions:
        raise ValueError("At least one match decision is required")
    if pending_job_id is not None and deferred is None:
        raise ValueError("deferred is required when pending_job_id is set")
    if pending_job_id is not None and (all_or_nothing or on_written is not None):
        raise ValueError(
            "all_or_nothing and on_written are not supported for a job's writes"
        )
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
    decided_at = max(decision.decided_at for decision in decisions)

    async def prepare(  # noqa: PLR0912
        transaction: GraphStoreTransaction, staged: DeferredWrites | None
    ) -> tuple[list[list[Entity]], list[MatchDecision]]:
        await acquire_match_write_lock(transaction)
        if pending_check is not None:
            await pending_check(transaction)
        if model_blocks and not all_or_nothing:
            await write_keep_apart_blocks(
                transaction,
                model_blocks,
                block_source=BlockSource.MODEL,
                pending_job_id=pending_job_id,
            )
        seed_ids = list(
            dict.fromkeys(
                str(entity_id)
                for decision in decisions
                for entity_id in (decision.entity_a_id, decision.entity_b_id)
            )
        )
        components = await fetch_active_component_members(
            transaction, seed_ids, pending_job_id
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
        group_of: dict[UUID, set[UUID]] = {}
        for group in groups:
            for member_id in group:
                group_of[member_id] = group
        blocked_partners = await fetch_blocked_partners(
            transaction, list(group_of), pending_job_id=pending_job_id
        )
        for first_id, second_id in model_blocks:
            blocked_partners.setdefault(first_id, set()).add(second_id)
            blocked_partners.setdefault(second_id, set()).add(first_id)
        digit_tokens: dict[UUID, frozenset[str]] = {
            member_id: frozenset(DIGIT_TOKEN_PATTERN.findall(entity.name))
            for member_id, entity in entity_by_id.items()
        }
        admitted, refused = admit_decisions(
            decisions,
            group_of=group_of,
            blocked_partners=blocked_partners,
            digit_tokens=digit_tokens,
        )
        if all_or_nothing:
            if refused:
                return [], refused
            if model_blocks:
                await write_keep_apart_blocks(
                    transaction,
                    model_blocks,
                    block_source=BlockSource.MODEL,
                    pending_job_id=pending_job_id,
                )
        for decision in admitted:
            first_id, second_id = sorted(
                (decision.entity_a_id, decision.entity_b_id), key=str
            )
            match_params = {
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
                "pending_job_id": pending_job_id,
            }
            match_rows = await transaction.execute_write(
                upsert_matches_query(), match_params
            )
            if not match_rows:
                raise ValueError("Cannot rebuild a match whose entities do not exist")
            if staged is not None and match_rows[0].get("written") is False:
                staged.add(
                    upsert_matches_query(),
                    {**match_params, "pending_job_id": None},
                )
        admitted_seeds = list(
            dict.fromkeys(
                str(entity_id)
                for decision in admitted
                for entity_id in (decision.entity_a_id, decision.entity_b_id)
            )
        )
        components = await fetch_active_component_members(
            transaction, admitted_seeds, pending_job_id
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
        staged: DeferredWrites | None,
        computed: list[tuple[ResolvedEntity, list[Entity]]],
        refused: list[MatchDecision],
    ) -> RebuildResult:
        if pending_job_id is not None:
            await acquire_match_write_lock(transaction)
        removed: list[UUID] = []
        resolved_entities: list[ResolvedEntity] = []
        for resolved, part in computed:
            removed.extend(
                await _write_resolved_entity(
                    transaction,
                    resolved,
                    part,
                    pending_job_id=pending_job_id,
                    decided_at=decided_at,
                    deferred=staged,
                )
            )
            resolved_entities.append(resolved)
        return RebuildResult(
            resolved_entities=resolved_entities,
            removed_entity_ids=list(dict.fromkeys(removed)),
            refused_decisions=refused,
        )

    if pending_job_id is None:

        async def write(
            transaction: GraphStoreTransaction, staged: DeferredWrites | None
        ) -> RebuildResult:
            parts, refused = await prepare(transaction, staged)
            computed = [
                (
                    await compute_resolved_entity(part, schema),
                    part,
                )
                for part in parts
                if len(part) >= 2
            ]
            result = await persist(transaction, staged, computed, refused)
            if on_written is not None and computed:
                await on_written(transaction)
            return result

        result = await run_staged_transaction(graph_store, write, deferred=deferred)
    else:
        # A job's fenced writes hold the job's lock until their transaction
        # ends, and lease renewal waits for that lock. The summary runs
        # between two transactions instead of inside one.
        parts, refused = await run_staged_transaction(
            graph_store, prepare, deferred=deferred
        )
        try:
            computed = [
                (
                    await compute_resolved_entity(part, schema),
                    part,
                )
                for part in parts
                if len(part) >= 2
            ]

            async def write_resolved(
                transaction: GraphStoreTransaction, staged: DeferredWrites | None
            ) -> RebuildResult:
                return await persist(transaction, staged, computed, refused)

            result = await run_staged_transaction(
                graph_store, write_resolved, deferred=deferred
            )
        except GraphStoreFenceError:
            raise
        except Exception as exc:
            raise ResolvedEntityWriteError(
                f"Job {pending_job_id} wrote matches but not their resolved entity"
            ) from exc
    if vector_sync is not None:
        await vector_sync.delete_absent(
            VectorKind.RESOLVED_ENTITY, result.removed_entity_ids
        )
    return result


async def rebuild_resolved_entities(
    seed_ids: list[UUID],
    *,
    graph_store: GraphStore,
    schema: GraphSchema,
    vector_sync: VectorSync | None = None,
) -> list[RebuildResult]:
    """Rebuild the resolved entity of each committed component from its seeds.

    The matches already exist, so no match decision is written or changed.
    The resolved nodes and their ``RESOLVED_AS`` memberships are rebuilt,
    each membership carrying the newest committed match time when one
    exists. Each component is read as it stands now, replacing whatever
    resolved entities its members belonged to. A seed whose entity is
    gone is skipped. A component with fewer than two members gets no
    resolved entity, and the resolved entity its seed belonged to is removed
    when nothing else is left in it; its id is reported. Safe to run again on
    the same seeds.

    Args:
        seed_ids: One member id per component to rebuild. Seeds that share a
            component rebuild it once.
        graph_store: Where the components are read and rewritten.
        schema: The schema the members belong to.
        vector_sync: Removes vectors for resolved entities that no longer exist.

    Returns:
        One result per rebuilt component, in seed order.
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
                transaction, [str(seed_id)], None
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
                removed_ids = _uuid_list(
                    await transaction.execute_write(
                        replace_component_resolved_entities_query(),
                        {
                            "member_ids": [str(member.id) for member in members],
                            "pending_job_id": None,
                        },
                    ),
                    "removed_resolved_entity_ids",
                )
                return (
                    RebuildResult(resolved_entities=[], removed_entity_ids=removed_ids),
                    members,
                )
            decided_at_rows = await transaction.execute_read(
                fetch_committed_component_decided_at_query(),
                {"member_ids": [str(member.id) for member in members]},
            )
            decided_at_values = [
                datetime.fromisoformat(str(row["decided_at"]))
                for row in decided_at_rows
                if row.get("decided_at") is not None
            ]
            resolved = await compute_resolved_entity(members, schema)
            removed_ids = await _write_resolved_entity(
                transaction,
                resolved,
                members,
                pending_job_id=None,
                decided_at=max(decided_at_values, default=None),
            )
            return (
                RebuildResult(
                    resolved_entities=[resolved],
                    removed_entity_ids=removed_ids,
                ),
                members,
            )

        await graph_store.register_relation_types([RESOLVED_AS])
        result, members = await graph_store.run_in_transaction(rebuild)
        rebuilt_member_ids.update(member.id for member in members)
        if not result.resolved_entities and not result.removed_entity_ids:
            continue
        results.append(result)
        if vector_sync is not None:
            await vector_sync.delete_absent(
                VectorKind.RESOLVED_ENTITY, result.removed_entity_ids
            )
    return results


async def _write_resolved_entity(
    transaction: GraphStoreTransaction,
    resolved: ResolvedEntity,
    members: list[Entity],
    *,
    pending_job_id: str | None,
    decided_at: datetime | None,
    deferred: DeferredWrites | None = None,
) -> list[UUID]:
    """Replace the resolved entity of one component inside an open transaction.

    Args:
        transaction: The transaction the writes join.
        resolved: The resolved entity computed from ``members``.
        members: The component's current members.
        pending_job_id: The in-flight Cutover Job's id, or None outside a job.
        decided_at: When the newest match was decided, stored on each
            membership edge. None stores no timestamp.
        deferred: Receives the writes over committed rows. Required when
            ``pending_job_id`` is set.

    Returns:
        The resolved entity ids this replacement removed.
    """
    job_uuid = UUID(pending_job_id) if pending_job_id is not None else None
    removed_rows = await transaction.execute_write(
        replace_component_resolved_entities_query(),
        {
            "member_ids": [str(member.id) for member in members],
            "pending_job_id": pending_job_id,
        },
    )
    removed_entity_ids = [
        UUID(str(entity_id))
        for row in removed_rows
        if isinstance(row, dict)
        for entity_id in row.get("removed_resolved_entity_ids", [])
    ]
    _raise_for_write_failure(
        await transaction.upsert_nodes(
            RESOLVED_ENTITY_LABEL,
            [resolved.to_node_record()],
            pending_job_id=job_uuid,
            deferred=deferred,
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
            ],
            pending_job_id=job_uuid,
            deferred=deferred,
        )
    )
    return list(dict.fromkeys(removed_entity_ids))


async def deactivate_match_and_rebuild(  # noqa: PLR0915
    match_id: UUID,
    *,
    graph_store: GraphStore,
    schema: GraphSchema,
    vector_sync: VectorSync | None = None,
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
                transaction,
                [(first, second)],
                block_source=block_source,
                pending_job_id=None,
            )
        reached_components = await fetch_active_component_members(
            transaction, [str(endpoint_id) for endpoint_id in endpoints], None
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
        replacement_rows = await transaction.execute_write(
            replace_component_resolved_entities_query(),
            {
                "member_ids": [str(member_id) for member_id in all_member_ids],
                "pending_job_id": None,
            },
        )
        removed_entity_ids = [
            UUID(str(entity_id))
            for row in replacement_rows
            if isinstance(row, dict)
            for entity_id in row.get("removed_resolved_entity_ids", [])
        ]
        rebuilt: list[ResolvedEntity] = []
        for members in sorted(
            components.values(),
            key=lambda component: min(str(member.id) for member in component),
        ):
            if len(members) < 2:
                continue
            resolved = await compute_resolved_entity(members, schema)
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
        rebuilt_ids = {entity.id for entity in rebuilt}
        return DeactivationResult(
            resolved_entities=rebuilt,
            removed_entity_ids=[
                entity_id
                for entity_id in dict.fromkeys(removed_entity_ids)
                if entity_id not in rebuilt_ids
            ],
            still_connected_pairs=still_connected_pairs,
        )

    await graph_store.register_relation_types([RESOLVED_AS])
    result = await graph_store.run_in_transaction(deactivate)
    if vector_sync is not None:
        await vector_sync.delete_absent(
            VectorKind.RESOLVED_ENTITY, result.removed_entity_ids
        )
    return result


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
    vector_sync: VectorSync | None = None,
) -> PruningResult:
    """Delete candidates with no open-chunk evidence and report their groups.

    A candidate mentioned by any chunk with an open HAS_PART edge keeps its
    node. Any other candidate is deleted with its incident edges, and its merge
    aliases are deleted too, so re-ingesting a pruned name starts clean instead
    of colliding with an alias that points at a missing node.

    A group that loses every member is deleted. The remaining members of the
    other groups are returned as ``seed_ids``, and the caller rebuilds those
    groups. They are first recorded on the job that prunes, so a run that stops
    after the delete can still find the groups.

    Only the supplied candidates are ever deleted. Evidence is checked per
    candidate id, never with a graph-wide scan.
    """
    unique_ids = list(dict.fromkeys(candidate_entity_ids))
    empty = PruningResult(
        removed_entity_ids=[], removed_resolved_entity_ids=[], seed_ids=[]
    )
    if not unique_ids:
        return empty
    evidenced_rows = await graph_store.execute_read(
        fetch_entities_with_open_evidence_query(),
        {"ids": [str(entity_id) for entity_id in unique_ids], "job_id": None},
    )
    evidenced = set(_uuid_list(evidenced_rows, "id"))
    orphans = {str(item) for item in unique_ids if item not in evidenced}
    if not orphans:
        return empty
    membership_rows = await graph_store.execute_read(
        fetch_entity_cluster_memberships_query(),
        {"ids": sorted(orphans), "job_id": None},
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
    deleted_rows = await graph_store.execute_write(
        delete_entities_query(), {"ids": sorted(orphans)}
    )
    removed = _uuid_list(deleted_rows, "entity_id")
    await graph_store.execute_write(
        delete_merge_aliases_for_entities_query(),
        {"ids": [str(entity_id) for entity_id in removed]},
    )
    if vector_sync is not None:
        await vector_sync.delete_absent(VectorKind.ENTITY, unique_ids)
    # The delete checks the evidence again, so an entity can survive it.
    survivors = sorted(orphans - {str(entity_id) for entity_id in removed})
    return PruningResult(
        removed_entity_ids=removed,
        removed_resolved_entity_ids=[UUID(item) for item in emptied],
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
