"""Keep apart blocks, admission checks, and their graph writes."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import NAMESPACE_OID, UUID, uuid5

from agrag.common.data_models.resolved_entity import BlockSource
from agrag.cypher.match_blocks import (
    MATCH_LOCK_ID,
    acquire_match_write_lock_query,
    delete_keep_apart_query,
    fetch_keep_apart_query,
    upsert_keep_apart_query,
)
from agrag.graphdb.base import GraphStore, GraphStoreTransaction


if TYPE_CHECKING:
    from agrag.ingestion.resolved_entities import MatchDecision


async def acquire_match_write_lock(transaction: GraphStoreTransaction) -> None:
    """Acquire the graph's shared lock before reading or changing matches.

    Neo4j holds the lock record's write lock until the transaction commits.
    FalkorDB runs one transaction at a time within a store instance, so this
    lock does not order writers in separate processes there. Take this lock
    before a job fence: the lock order is the match lock, then the job lock.
    """
    await transaction.execute_write(
        acquire_match_write_lock_query(), {"id": str(MATCH_LOCK_ID)}
    )


def keep_apart_id(entity_a_id: UUID, entity_b_id: UUID) -> UUID:
    """Return the order-independent id of a pair's keep apart block."""
    first, second = sorted((entity_a_id, entity_b_id), key=str)
    return uuid5(NAMESPACE_OID, f"keep_apart:{first}:{second}")


def admit_decisions(
    decisions: list[MatchDecision],
    *,
    group_of: dict[UUID, set[UUID]],
    blocked_partners: dict[UUID, set[UUID]],
    digit_tokens: dict[UUID, frozenset[str]],
) -> tuple[list[MatchDecision], list[MatchDecision]]:
    """Split decisions into admitted and refused, preserving input order.

    A decision is refused when its two current groups already contain a
    blocked pair, or when the groups hold different number tokens. Groups are
    shared set objects: an admitted decision merges its two groups in place so
    later decisions in the same call see the updated membership.

    Args:
        decisions: Match decisions to check, in the order they were decided.
        group_of: Current committed component for each entity.
        blocked_partners: Keep apart partners for each entity.
        digit_tokens: Number tokens from each entity's name.

    Returns:
        The admitted decisions and the refused decisions, each in input order.
    """
    admitted: list[MatchDecision] = []
    refused: list[MatchDecision] = []
    for decision in decisions:
        left_group = group_of.get(decision.entity_a_id)
        right_group = group_of.get(decision.entity_b_id)
        if left_group is None or right_group is None or left_group is right_group:
            admitted.append(decision)
            continue
        smaller, larger = (
            (left_group, right_group)
            if len(left_group) <= len(right_group)
            else (right_group, left_group)
        )
        if any(
            partner in larger
            for member in smaller
            for partner in blocked_partners.get(member, ())
        ):
            refused.append(decision)
            continue
        left_tokens = {
            tokens
            for member in left_group
            if (tokens := digit_tokens.get(member)) and tokens
        }
        right_tokens = {
            tokens
            for member in right_group
            if (tokens := digit_tokens.get(member)) and tokens
        }
        if left_tokens and right_tokens and len(left_tokens | right_tokens) > 1:
            refused.append(decision)
            continue
        admitted.append(decision)
        merged = left_group | right_group
        for member in merged:
            group_of[member] = merged
    return admitted, refused


async def write_keep_apart_blocks(
    txn: GraphStoreTransaction,
    pairs: Sequence[tuple[UUID, UUID]],
    *,
    block_source: BlockSource,
    pending_job_id: str | None,
    reason: str | None = None,
) -> None:
    """Upsert keep apart blocks for each pair in an open transaction.

    A user block replaces a model block, while a model block leaves an
    existing user block unchanged. Blocks written by a job carry its id so
    commit publishes them and rollback removes them.

    Args:
        txn: The transaction to write in.
        pairs: Entity id pairs to keep apart.
        block_source: Whether the block comes from a user or the model.
        pending_job_id: The in-flight job's id, or None outside a job.
        reason: Optional explanation to store with the block.
    """
    for first_id, second_id in pairs:
        first, second = sorted((first_id, second_id), key=str)
        if first == second:
            continue
        await txn.execute_write(
            upsert_keep_apart_query(),
            {
                "entity_a_id": str(first),
                "entity_b_id": str(second),
                "block_id": str(keep_apart_id(first, second)),
                "source": block_source.value,
                "reason": reason,
                "created_at": datetime.now(UTC).isoformat(),
                "pending_job_id": pending_job_id,
            },
        )


async def write_model_blocks(
    graph_store: GraphStore,
    pairs: Sequence[tuple[UUID, UUID]],
    *,
    pending_job_id: str | None = None,
) -> None:
    """Write standalone model rejections under the match-write lock.

    Args:
        graph_store: The graph holding the entities.
        pairs: Entity id pairs the model refused to match.
        pending_job_id: The in-flight job's id, or None for a committed block.
    """
    if not pairs:
        return

    async def write(transaction: GraphStoreTransaction) -> None:
        await acquire_match_write_lock(transaction)
        await write_keep_apart_blocks(
            transaction,
            pairs,
            block_source=BlockSource.MODEL,
            pending_job_id=pending_job_id,
        )

    await graph_store.run_in_transaction(write)


async def fetch_blocked_partners(
    graph_store: GraphStore | GraphStoreTransaction,
    entity_ids: Sequence[UUID],
    *,
    pending_job_id: str | None = None,
) -> dict[UUID, set[UUID]]:
    """Return keep apart partners among the given entities."""
    if not entity_ids:
        return {}
    rows = await graph_store.execute_read(
        fetch_keep_apart_query(),
        {
            "entity_ids": [str(entity_id) for entity_id in entity_ids],
            "pending_job_id": pending_job_id,
        },
    )
    partners: dict[UUID, set[UUID]] = {}
    for row in rows:
        try:
            first = UUID(str(row["entity_a_id"]))
            second = UUID(str(row["entity_b_id"]))
        except (KeyError, TypeError, ValueError):
            continue
        partners.setdefault(first, set()).add(second)
        partners.setdefault(second, set()).add(first)
    return partners


async def lift_keep_apart(
    graph_store: GraphStore, entity_a_id: UUID, entity_b_id: UUID
) -> bool:
    """Delete the block on a pair so a later call may match it again.

    Args:
        graph_store: The graph that holds the block.
        entity_a_id: One endpoint of the pair.
        entity_b_id: The other endpoint.

    Returns:
        Whether a block was removed.
    """
    first, second = sorted((entity_a_id, entity_b_id), key=str)

    async def delete(transaction: GraphStoreTransaction) -> bool:
        await acquire_match_write_lock(transaction)
        rows = await transaction.execute_write(
            delete_keep_apart_query(),
            {
                "entity_a_id": str(first),
                "entity_b_id": str(second),
                "block_id": str(keep_apart_id(first, second)),
            },
        )
        return bool(rows)

    return await graph_store.run_in_transaction(delete)
