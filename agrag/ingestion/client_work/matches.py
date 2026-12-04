"""Store, list and apply client match-verification work."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Literal
from uuid import NAMESPACE_OID, UUID, uuid5

from pydantic import BaseModel, ConfigDict

from agrag.common.data_models.client_enrichment import (
    ItemOutcome,
    ItemStatus,
    PendingItem,
    UnverifiedPair,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.resolved_entity import BlockSource
from agrag.common.fingerprint import fingerprint_of
from agrag.common.graph_rows import node_properties
from agrag.cypher.client_enrichment import (
    lock_pair_inputs_query,
    pending_match_pairs_query,
    set_unverified_match_state_query,
    unverified_match_by_id_query,
    write_unverified_matches_query,
)
from agrag.cypher.entities import load_chunks_by_id_query
from agrag.cypher.resolution_read import (
    fetch_active_matches_among_ids_query,
    fetch_entity_cluster_memberships_query,
    load_resolved_entities_for_sync_query,
)
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.entities import load_entities
from agrag.ingestion.match_blocks import (
    acquire_match_write_lock,
    write_keep_apart_blocks,
)
from agrag.ingestion.resolve.candidate_source import fetch_persisted_neighbors
from agrag.ingestion.resolve.resolution import BUILTIN_RELATION_TYPES
from agrag.ingestion.resolved_embeddings import embed_resolved_entities
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    _PendingPairNoLongerPendingError,
    deactivate_match_and_rebuild,
    write_matches_and_rebuild,
)
from agrag.ingestion.vector_sync import VectorSync, parse_resolved_entity
from agrag.loaders.types import ErrorPolicy


class _PairInputsChangedError(Exception):
    """The pair's text or neighbors changed before its verdict was written."""


class MatchResult(BaseModel):
    """A client verdict on one stored pair."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["match", "no_match", "uncertain"]
    reasoning: str = ""


def unverified_pair_id(a_id: UUID, b_id: UUID) -> UUID:
    """Return the order-independent id of a stored unverified pair."""
    first, second = sorted((a_id, b_id), key=str)
    return uuid5(NAMESPACE_OID, f"UNVERIFIED_MATCH:{first}:{second}")


def pairs_from_resolution(
    batch: object,
    mention_to_entity: Mapping[int, UUID],
    *,
    similarity_by_pair: Mapping[tuple[int, int], float] | None = None,
) -> list[UnverifiedPair]:
    """Map a resolution batch's undecided pairs to stable entity ids.

    Args:
        batch: A ``BatchResolution`` holding ``result`` and ``persisted_ids``.
        mention_to_entity: Final entity id for each mention index.
        similarity_by_pair: Candidate similarity keyed by sorted index pair.

    Returns:
        Pairs with distinct endpoints, in the resolver's index order.
    """
    result = getattr(batch, "result", None)
    if result is None:
        return []
    entity_id_by_index = dict(mention_to_entity)
    entity_id_by_index.update(getattr(batch, "persisted_ids", {}) or {})
    pairs: list[UnverifiedPair] = []
    seen: set[UUID] = set()
    for left, right in getattr(result, "unresolved_pairs", []):
        a_id, b_id = entity_id_by_index.get(left), entity_id_by_index.get(right)
        if a_id is None or b_id is None or a_id == b_id:
            continue
        pair_id = unverified_pair_id(a_id, b_id)
        if pair_id in seen:
            continue
        seen.add(pair_id)
        key = (min(left, right), max(left, right))
        pairs.append(
            UnverifiedPair(
                entity_a_id=a_id,
                entity_b_id=b_id,
                similarity=(similarity_by_pair or {}).get(key, 0.0),
            )
        )
    return pairs


async def _active_match_id(
    store_or_transaction: GraphStore | GraphStoreTransaction,
    a_id: UUID,
    b_id: UUID,
) -> str | None:
    rows = await store_or_transaction.execute_read(
        fetch_active_matches_among_ids_query(),
        {"ids": [str(a_id), str(b_id)], "job_id": None},
    )
    return str(rows[0]["match_id"]) if rows else None


async def store_unverified_matches(
    graph_store: GraphStore,
    pairs: Sequence[UnverifiedPair],
    *,
    pending_job_id: str | None = None,
    reopen_uncertain: bool = False,
) -> int:
    """Write undecided pairs for clients, without resetting checked pairs.

    Args:
        graph_store: Store holding the two entities of each pair.
        pairs: Undecided pairs to store.
        pending_job_id: In-flight job id when the write runs inside a job.
        reopen_uncertain: Reopen checked uncertain pairs during explicit review.

    Returns:
        The number of pairs submitted.
    """
    if not pairs:
        return 0
    await graph_store.execute_write(
        write_unverified_matches_query(),
        {
            "pairs": [
                {
                    "id": str(unverified_pair_id(pair.entity_a_id, pair.entity_b_id)),
                    "entity_a_id": str(
                        min(pair.entity_a_id, pair.entity_b_id, key=str)
                    ),
                    "entity_b_id": str(
                        max(pair.entity_a_id, pair.entity_b_id, key=str)
                    ),
                    "similarity": pair.similarity,
                    "comparator": pair.comparator,
                    "created_at": pair.created_at.isoformat(),
                }
                for pair in pairs
            ],
            "job_id": pending_job_id,
            "reopen_uncertain": reopen_uncertain,
        },
    )
    return len(pairs)


def _outcome(item_id: str, status: ItemStatus, error: str = "") -> ItemOutcome:
    """Build one apply outcome."""
    return {"item_id": item_id, "status": status, "error": error}


async def _pair_facts(
    graph_store: GraphStore | GraphStoreTransaction,
    a_id: UUID,
    b_id: UUID,
    similarity: float,
) -> dict[str, object]:
    """Collect the text and neighbor context one pair's verdict depends on."""
    entities = await load_entities(graph_store, [a_id, b_id])
    chunk_ids = [
        entities[entity_id].source_chunk_ids[0]
        for entity_id in (a_id, b_id)
        if entity_id in entities and entities[entity_id].source_chunk_ids
    ]
    chunk_rows = await graph_store.execute_read(
        load_chunks_by_id_query(),
        {"ids": [str(chunk_id) for chunk_id in chunk_ids], "job_id": None},
    )
    texts = {
        str(node_properties(row["n"]).get("id")): str(
            node_properties(row["n"]).get("text", "")
        )
        for row in chunk_rows
        if "n" in row
    }
    context_by_id: dict[UUID, str] = {}
    for entity_id in (a_id, b_id):
        entity = entities.get(entity_id)
        first_chunk = (
            entity.source_chunk_ids[0]
            if entity is not None and entity.source_chunk_ids
            else None
        )
        context_by_id[entity_id] = (
            texts.get(str(first_chunk), "") if first_chunk is not None else ""
        )
    neighbors = await fetch_persisted_neighbors(
        [a_id, b_id],
        graph_store=graph_store,
        exclude_relation_types=BUILTIN_RELATION_TYPES,
    )
    return {
        "pair": [str(a_id), str(b_id)],
        "similarity": similarity,
        "entities": [
            {
                "id": str(entity_id),
                "name": entities[entity_id].name if entity_id in entities else "",
                "context": context_by_id[entity_id],
                "neighbors": neighbors.get(entity_id, []),
            }
            for entity_id in (a_id, b_id)
        ],
    }


async def list_pending_matches(
    graph_store: GraphStore, *, limit: int
) -> list[PendingItem]:
    """List pending pairs with their input and content version.

    Args:
        graph_store: Store to read.
        limit: Maximum number of pairs to return.

    Returns:
        Items ordered by stored similarity, highest first.
    """
    rows = await graph_store.execute_read(pending_match_pairs_query(), {"limit": limit})
    items: list[PendingItem] = []
    for row in rows:
        a_id, b_id = UUID(str(row["entity_a_id"])), UUID(str(row["entity_b_id"]))
        similarity = float(row["similarity"] or 0.0)
        facts = await _pair_facts(graph_store, a_id, b_id, similarity)
        items.append(
            {
                "item_id": str(row["pair_id"]),
                "content_version": fingerprint_of(facts),
                "input": facts,
            }
        )
    return items


async def apply_match_verdict(  # noqa: PLR0911, PLR0912, PLR0915
    graph_store: GraphStore,
    *,
    item_id: str,
    content_version: str,
    output: object,
    schema: GraphSchema,
    embedder: Embedder,
    vector_sync: VectorSync | None = None,
) -> ItemOutcome:
    """Apply one client verdict, preserving any existing keep apart block.

    A ``match`` goes through the shared match writer, so a pair that would
    join blocked groups is still refused. A ``no_match`` records a model
    block. An ``uncertain`` verdict only closes the item.

    Args:
        graph_store: Store holding the pair and its entities.
        item_id: Stored pair id.
        content_version: Version the client saw when it listed the item.
        output: The client's result, validated here before any write.
        schema: Active schema, used when rebuilding a resolved entity.
        embedder: Embeds the rebuilt resolved entities after the graph write.
        vector_sync: Synchronizes external vectors and removes replaced vectors.

    Returns:
        The durable outcome for this item.
    """
    try:
        pair_id = UUID(item_id)
    except ValueError:
        return _outcome(item_id, ItemStatus.NOT_FOUND, "unknown pair id")
    try:
        result = MatchResult.model_validate(output)
    except Exception as exc:  # noqa: BLE001
        return _outcome(
            item_id,
            ItemStatus.FAILED,
            "verdict must be match, no_match or uncertain; "
            f"reasoning must be text: {exc}",
        )

    rows = await graph_store.execute_read(
        unverified_match_by_id_query(), {"pair_id": str(pair_id)}
    )
    if not rows:
        return _outcome(item_id, ItemStatus.NOT_FOUND, "the pair no longer exists")
    row = rows[0]
    a_id, b_id = UUID(str(row["entity_a_id"])), UUID(str(row["entity_b_id"]))
    similarity = float(row["similarity"] or 0.0)
    facts = await _pair_facts(graph_store, a_id, b_id, similarity)
    if fingerprint_of(facts) != content_version:
        return _outcome(item_id, ItemStatus.STALE, "the pair's inputs have changed")

    if row["state"] == "checked":
        same = (
            row["verdict"] == result.verdict
            and (row["reasoning"] or "") == result.reasoning
        )
        if same:
            if result.verdict != "uncertain":
                memberships = await graph_store.execute_read(
                    fetch_entity_cluster_memberships_query(),
                    {"ids": [str(a_id), str(b_id)], "job_id": None},
                )
                resolved_ids = list(
                    {str(membership["resolved_id"]) for membership in memberships}
                )
                resolved_rows = await graph_store.execute_read(
                    load_resolved_entities_for_sync_query(), {"ids": resolved_ids}
                )
                entities = [
                    entity
                    for resolved_row in resolved_rows
                    if (entity := parse_resolved_entity(resolved_row.get("resolved")))
                    is not None
                ]
                await embed_resolved_entities(
                    entities,
                    embedder=embedder,
                    graph_store=graph_store,
                    error_policy=ErrorPolicy.RAISE,
                    vector_sync=vector_sync,
                )
            return _outcome(item_id, ItemStatus.UNCHANGED)
        return _outcome(
            item_id,
            ItemStatus.FAILED,
            f"this pair was already checked as {row['verdict']}",
        )

    async def recheck(transaction: GraphStoreTransaction) -> None:
        await transaction.execute_write(
            lock_pair_inputs_query(), {"ids": [str(a_id), str(b_id)]}
        )
        current = await _pair_facts(transaction, a_id, b_id, similarity)
        if fingerprint_of(current) != content_version:
            raise _PairInputsChangedError

    if result.verdict == "match":
        members = await load_entities(graph_store, [a_id, b_id])
        member_list = [
            members[member_id] for member_id in (a_id, b_id) if member_id in members
        ]
        if len(member_list) != 2:
            return _outcome(item_id, ItemStatus.STALE, "an endpoint no longer exists")
        try:
            rebuild = await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=a_id,
                        entity_b_id=b_id,
                        comparator="client",
                        reasoning=result.reasoning,
                        similarity=similarity,
                        decided_at=datetime.now(UTC),
                    )
                ],
                graph_store=graph_store,
                schema=schema,
                members=member_list,
                llm_enabled=False,
                vector_sync=vector_sync,
                pending_pair_id=str(pair_id),
                pending_check=recheck,
            )
        except _PendingPairNoLongerPendingError:
            return _outcome(
                item_id, ItemStatus.STALE, "the pair was checked concurrently"
            )
        except _PairInputsChangedError:
            return _outcome(item_id, ItemStatus.STALE, "the pair's inputs have changed")
        if rebuild.refused_decisions:
            return _outcome(
                item_id,
                ItemStatus.FAILED,
                "the match would join entities kept apart",
            )
        await embed_resolved_entities(
            rebuild.resolved_entities,
            embedder=embedder,
            graph_store=graph_store,
            error_policy=ErrorPolicy.RAISE,
            vector_sync=vector_sync,
        )
        return _outcome(item_id, ItemStatus.APPLIED)
    if result.verdict == "no_match":
        active = await _active_match_id(graph_store, a_id, b_id)
        if active:

            async def recheck_match(transaction: GraphStoreTransaction) -> None:
                await recheck(transaction)
                if await _active_match_id(transaction, a_id, b_id) != active:
                    raise _PairInputsChangedError

            try:
                rebuilt = await deactivate_match_and_rebuild(
                    UUID(active),
                    graph_store=graph_store,
                    schema=schema,
                    block_source=BlockSource.MODEL,
                    llm_enabled=False,
                    vector_sync=vector_sync,
                    pending_pair_id=str(pair_id),
                    pending_reasoning=result.reasoning,
                    pending_check=recheck_match,
                )
            except _PendingPairNoLongerPendingError:
                return _outcome(
                    item_id, ItemStatus.STALE, "the pair was checked concurrently"
                )
            except _PairInputsChangedError:
                return _outcome(
                    item_id, ItemStatus.STALE, "the pair's inputs have changed"
                )
            await embed_resolved_entities(
                rebuilt.resolved_entities,
                embedder=embedder,
                graph_store=graph_store,
                error_policy=ErrorPolicy.RAISE,
                vector_sync=vector_sync,
            )
            return _outcome(item_id, ItemStatus.APPLIED)

        async def write_no_match(transaction: GraphStoreTransaction) -> bool:
            await acquire_match_write_lock(transaction)
            pending_rows = await transaction.execute_read(
                unverified_match_by_id_query(), {"pair_id": str(pair_id)}
            )
            if not pending_rows or pending_rows[0]["state"] != "pending":
                raise _PendingPairNoLongerPendingError
            await recheck(transaction)
            if await _active_match_id(transaction, a_id, b_id) is not None:
                raise _PairInputsChangedError
            await write_keep_apart_blocks(
                transaction,
                [(a_id, b_id)],
                block_source=BlockSource.MODEL,
                pending_job_id=None,
            )
            updated = await transaction.execute_write(
                set_unverified_match_state_query(),
                {
                    "pair_id": str(pair_id),
                    "verdict": result.verdict,
                    "reasoning": result.reasoning,
                    "checked_at": datetime.now(UTC).isoformat(),
                },
            )
            if not updated or not updated[0].get("updated"):
                raise _PendingPairNoLongerPendingError
            return True

        try:
            await graph_store.run_in_transaction(write_no_match)
        except _PendingPairNoLongerPendingError:
            return _outcome(
                item_id, ItemStatus.STALE, "the pair was checked concurrently"
            )
        except _PairInputsChangedError:
            return _outcome(item_id, ItemStatus.STALE, "the pair's inputs have changed")
        return _outcome(item_id, ItemStatus.APPLIED)

    async def close_uncertain(transaction: GraphStoreTransaction) -> None:
        await acquire_match_write_lock(transaction)
        await recheck(transaction)
        updated = await transaction.execute_write(
            set_unverified_match_state_query(),
            {
                "pair_id": str(pair_id),
                "verdict": result.verdict,
                "reasoning": result.reasoning,
                "checked_at": datetime.now(UTC).isoformat(),
            },
        )
        if not updated or not updated[0].get("updated"):
            raise _PendingPairNoLongerPendingError

    try:
        await graph_store.run_in_transaction(close_uncertain)
    except _PendingPairNoLongerPendingError:
        return _outcome(item_id, ItemStatus.STALE, "the pair was checked concurrently")
    except _PairInputsChangedError:
        return _outcome(item_id, ItemStatus.STALE, "the pair's inputs have changed")
    return _outcome(item_id, ItemStatus.APPLIED)
