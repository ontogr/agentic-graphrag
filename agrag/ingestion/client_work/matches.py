"""List and apply match questions that a client answers."""

from datetime import UTC, datetime
from uuid import UUID

from agrag.common.data_models.client_enrichment import (
    ItemOutcome,
    ItemStatus,
    PendingItem,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.match_question import (
    MatchAnswer,
    MatchCandidate,
    MatchQuestion,
)
from agrag.cypher.match_questions import (
    match_question_edges_query,
    pending_match_questions_query,
)
from agrag.cypher.resolution_read import (
    fetch_active_matches_among_ids_query,
    fetch_entity_cluster_memberships_query,
    load_resolved_entities_for_sync_query,
)
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.entities import load_entities
from agrag.ingestion.match_blocks import acquire_match_write_lock
from agrag.ingestion.match_questions import (
    content_version,
    question_rows,
    save_questions,
    view_questions,
)
from agrag.ingestion.resolved_embeddings import embed_resolved_entities
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    deactivate_match_and_rebuild,
    write_matches_and_rebuild,
)
from agrag.ingestion.vector_sync import VectorSync, parse_resolved_entity
from agrag.loaders.types import ErrorPolicy


class _QuestionChangedError(Exception):
    """The question was answered or its input changed before the write."""


def _outcome(item_id: str, status: ItemStatus, error: str = "") -> ItemOutcome:
    """Build one apply outcome."""
    return {"item_id": item_id, "status": status, "error": error}


async def _edges(
    graph_store: GraphStore | GraphStoreTransaction, entity_id: UUID
) -> list[dict[str, object]]:
    """Return the stored pairs that an entity asked."""
    rows = await graph_store.execute_read(
        match_question_edges_query(), {"ids": [str(entity_id)]}
    )
    return [row for row in rows if str(row["entity_id"]) == str(entity_id)]


def _question(entity_id: UUID, rows: list[dict[str, object]]) -> MatchQuestion | None:
    """Build the pending question of an entity from its stored pairs."""
    candidates = [
        MatchCandidate(
            entity_id=UUID(str(row["candidate_id"])),
            similarity=float(str(row["similarity"] or 0.0)),
        )
        for row in rows
        if row["state"] == "pending" and row["recheck"]
    ]
    if not candidates:
        return None
    return MatchQuestion(entity_id=entity_id, candidates=candidates)


async def list_pending_matches(
    graph_store: GraphStore, *, limit: int, schema: GraphSchema
) -> list[PendingItem]:
    """List pending questions with their input and content version.

    Args:
        graph_store: Store to read.
        limit: Maximum number of questions to return.
        schema: Names the type each entity is shown as.

    Returns:
        One item per asking entity, the most similar candidates first.
    """
    rows = await graph_store.execute_read(
        pending_match_questions_query(), {"limit": limit}
    )
    ids = [UUID(str(row["entity_id"])) for row in rows]
    questions = [
        question
        for entity_id in ids
        if (question := _question(entity_id, await _edges(graph_store, entity_id)))
    ]
    return [
        {
            "item_id": str(question.entity_id),
            "content_version": content_version(view),
            "input": view,
        }
        for question, view in await view_questions(
            graph_store, questions, schema=schema
        )
    ]


async def apply_match_answer(  # noqa: PLR0911
    graph_store: GraphStore,
    *,
    item_id: str,
    content_version_seen: str,
    output: object,
    schema: GraphSchema,
    embedder: Embedder,
    vector_sync: VectorSync | None = None,
) -> ItemOutcome:
    """Apply one client answer to the question of one entity.

    A chosen candidate is matched, and a keep apart block still refuses it. A
    candidate that was not chosen is only marked as asked, and an active match
    with it is deactivated.

    Args:
        graph_store: Store holding the question and its entities.
        item_id: The asking entity's id.
        content_version_seen: Version the client saw when it listed the item.
        output: The client's result, validated here before any write.
        schema: Active schema, used when rebuilding a resolved entity.
        embedder: Embeds the rebuilt resolved entities after the graph write.
        vector_sync: Synchronizes external vectors and removes replaced vectors.

    Returns:
        The durable outcome for this item.
    """
    try:
        entity_id = UUID(item_id)
    except ValueError:
        return _outcome(item_id, ItemStatus.NOT_FOUND, "unknown question id")
    try:
        answer = MatchAnswer.model_validate(output)
    except ValueError as exc:
        return _outcome(
            item_id, ItemStatus.FAILED, f"same must be a list of numbers: {exc}"
        )

    rows = await _edges(graph_store, entity_id)
    if not rows:
        return _outcome(item_id, ItemStatus.NOT_FOUND, "the question no longer exists")
    question = _question(entity_id, rows)
    if question is None:
        return await _replay(
            graph_store,
            item_id,
            answer,
            [r for r in rows if r["content_version"] == content_version_seen],
            embedder=embedder,
            vector_sync=vector_sync,
        )
    views = await view_questions(graph_store, [question], schema=schema)
    if not views or content_version(views[0][1]) != content_version_seen:
        return _outcome(item_id, ItemStatus.STALE, "the question has changed")
    question, shown = views[0]
    valid = range(1, len(question.candidates) + 1)
    if unknown := sorted(set(answer.same) - set(valid)):
        return _outcome(
            item_id,
            ItemStatus.FAILED,
            f"numbers {unknown} are not on the list; valid: {list(valid)}",
        )
    chosen = sorted(set(answer.same))

    async def close(transaction: GraphStoreTransaction) -> None:
        current = _question(entity_id, await _edges(transaction, entity_id))
        now = (
            await view_questions(transaction, [current], schema=schema)
            if current
            else []
        )
        if not now or content_version(now[0][1]) != content_version_seen:
            raise _QuestionChangedError
        await save_questions(transaction, question_rows((question, shown), chosen))

    rejected = [
        item.entity_id
        for number, item in enumerate(question.candidates, 1)
        if number not in chosen
    ]
    active = await graph_store.execute_read(
        fetch_active_matches_among_ids_query(),
        {"ids": [str(entity_id), *map(str, rejected)], "job_id": None},
    )
    to_deactivate = [
        UUID(str(row["match_id"]))
        for row in active
        if str(entity_id) in (str(row["entity_a_id"]), str(row["entity_b_id"]))
    ]
    refused = False
    try:
        if chosen:
            members = await load_entities(
                graph_store,
                [entity_id, *(question.candidates[n - 1].entity_id for n in chosen)],
            )
            rebuild = await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=entity_id,
                        entity_b_id=question.candidates[n - 1].entity_id,
                        comparator="client",
                        similarity=question.candidates[n - 1].similarity,
                        decided_at=datetime.now(UTC),
                    )
                    for n in chosen
                ],
                graph_store=graph_store,
                schema=schema,
                members=list(members.values()),
                vector_sync=vector_sync,
                pending_check=close,
            )
            refused = bool(rebuild.refused_decisions)
            await embed_resolved_entities(
                rebuild.resolved_entities,
                embedder=embedder,
                graph_store=graph_store,
                error_policy=ErrorPolicy.RAISE,
                vector_sync=vector_sync,
            )
        else:

            async def close_alone(transaction: GraphStoreTransaction) -> None:
                await acquire_match_write_lock(transaction)
                await close(transaction)

            await graph_store.run_in_transaction(close_alone)
    except _QuestionChangedError:
        return _outcome(item_id, ItemStatus.STALE, "the question has changed")
    for match_id in to_deactivate:
        rebuilt = await deactivate_match_and_rebuild(
            match_id,
            graph_store=graph_store,
            schema=schema,
            vector_sync=vector_sync,
        )
        await embed_resolved_entities(
            rebuilt.resolved_entities,
            embedder=embedder,
            graph_store=graph_store,
            error_policy=ErrorPolicy.RAISE,
            vector_sync=vector_sync,
        )
    if refused:
        return _outcome(
            item_id, ItemStatus.FAILED, "a match would join entities kept apart"
        )
    return _outcome(item_id, ItemStatus.APPLIED)


async def _replay(
    graph_store: GraphStore,
    item_id: str,
    answer: MatchAnswer,
    rows: list[dict[str, object]],
    *,
    embedder: Embedder,
    vector_sync: VectorSync | None,
) -> ItemOutcome:
    """Judge an answer to a question that is already answered."""
    if not rows:
        return _outcome(item_id, ItemStatus.STALE, "the question has changed")
    chosen = sorted(
        int(str(row["number"])) for row in rows if row["verdict"] == "match"
    )
    if sorted(set(answer.same)) != chosen:
        return _outcome(
            item_id,
            ItemStatus.FAILED,
            f"this question was already answered as {chosen}",
        )
    # An earlier submission may have stopped before the vectors were written.
    memberships = await graph_store.execute_read(
        fetch_entity_cluster_memberships_query(), {"ids": [item_id], "job_id": None}
    )
    resolved_rows = await graph_store.execute_read(
        load_resolved_entities_for_sync_query(),
        {"ids": list({str(m["resolved_id"]) for m in memberships})},
    )
    await embed_resolved_entities(
        [
            entity
            for row in resolved_rows
            if (entity := parse_resolved_entity(row.get("resolved"))) is not None
        ],
        embedder=embedder,
        graph_store=graph_store,
        error_policy=ErrorPolicy.RAISE,
        vector_sync=vector_sync,
    )
    return _outcome(item_id, ItemStatus.UNCHANGED)
