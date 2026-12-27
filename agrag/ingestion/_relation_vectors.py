"""Store the texts of relationships and keep them current.

The graph search compares each relationship with the question through its texts:
the names of its ends, the same names with their types, the schema meaning of the
type, and each quote. This module makes the texts that are missing and records them
on the relationship. The vectors go on the relationship in the graph, or into the
external store when one is used, and the relationship then lists only their ids.
"""

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from agrag.common.data_models.discovery import DiscoveredRelation
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.relation import (
    current_text_ids,
    listed_text_ids,
    relation_text_id,
    stored_text,
    vectors_of_stored_texts,
)
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.data_models.vector_record import (
    VectorKind,
    VectorRecord,
    VectorRepairCounts,
)
from agrag.cypher.discovery import (
    all_relation_texts_query,
    listed_relation_texts_query,
    relation_texts_of_members_query,
    relations_needing_texts_query,
)
from agrag.cypher.entity_groups import entity_group_ids_query
from agrag.cypher.relations import (
    mark_relation_texts_outdated_query,
    set_relation_texts_query,
)
from agrag.embedding.base import Embedder
from agrag.evidence._shared import ResolvedScope
from agrag.evidence.discovery import read_relations, relation_view_texts
from agrag.graphdb.base import GraphStore
from agrag.observability import record_stage_failure
from agrag.vectordb.base import VectorStore


_LOGGER = logging.getLogger(__name__)
# Relationships that are read, embedded and written together. A failure keeps the
# batches that were already written.
_RELATIONS_PER_BATCH = 64
# The batch size and page size of the external store.
_IDS_PER_BATCH = 256
_MARKED_IDS_PER_BATCH = 1000
_IDS_PER_PAGE = 1000


async def refresh_relation_vectors(
    graph_store: GraphStore,
    embedder: Embedder,
    schema: GraphSchema,
    *,
    vector_store: VectorStore | None,
    entity_ids: Collection[UUID] = (),
) -> bool:
    """Make and store the texts of the relationships that need them.

    A relationship needs texts when it stores none, when one of its entries is marked
    out of date, or when one of its ends is in the match group of an entity in
    ``entity_ids``. The texts that a relationship needs are compared with the stored
    ones, and a relationship with nothing to change is not written. Each text is
    embedded once for the call. A quote or a mark that was written after the read
    stays, and the next refresh handles it.

    With ``vector_store``, the vectors go into its relation collection, and the
    relationship lists their ids. The texts that a relationship no longer lists are
    deleted from that collection.

    Args:
        graph_store: The graph that holds the relationships.
        embedder: Embeds the texts that are missing.
        schema: The graph schema. Its relation meanings are part of the texts.
        vector_store: The external vector store of the graph, or None.
        entity_ids: Entities whose match groups are also checked, because a shown
            name can change without a change to a group.

    Returns:
        False when a failure was logged and the rest of the call was skipped, True
        otherwise. A failure is not raised, so the caller keeps its result.
    """
    try:
        await _refresh(graph_store, embedder, schema, vector_store, entity_ids)
    except Exception:
        _LOGGER.warning("Relation texts could not be refreshed", exc_info=True)
        return False
    return True


@dataclass(frozen=True)
class _Pending:
    """One relationship that the refresh writes, with the texts it needs."""

    item: DiscoveredRelation
    state: Mapping[str, Any]
    needed: dict[UUID, str]
    present: set[UUID]
    known: dict[UUID, list[float]]


async def _refresh(
    graph_store: GraphStore,
    embedder: Embedder,
    schema: GraphSchema,
    vector_store: VectorStore | None,
    entity_ids: Collection[UUID],
) -> None:
    """Refresh the relationships of the call, batch by batch."""
    group_ids = await _group_member_ids(graph_store, entity_ids)
    candidates = await graph_store.execute_read(
        relations_needing_texts_query(),
        {
            "relation_types": [relation.label for relation in schema.relations],
            "scope_ids": [],
            "all_documents": True,
            "group_ids": group_ids,
        },
    )
    if not candidates:
        return
    read = {str(row["relation_id"]): row for row in candidates}
    scope = ResolvedScope(all_documents=True, node_ids=frozenset(), unmatched=())
    relations = await read_relations(
        graph_store, scope, schema, None, choice="id", ids=list(read)
    )
    vectors_by_text: dict[str, list[float]] = {}
    for start in range(0, len(relations), _RELATIONS_PER_BATCH):
        pending = [
            entry
            for item in relations[start : start + _RELATIONS_PER_BATCH]
            if (entry := _needing_texts(item, read[item.relation_id], vector_store))
            is not None
        ]
        if not pending:
            continue
        missing = list(
            dict.fromkeys(
                text
                for entry in pending
                for text_id, text in entry.needed.items()
                if text_id not in entry.present and text not in vectors_by_text
            )
        )
        if missing:
            vectors_by_text.update(
                zip(missing, await embedder.embed(missing), strict=True)
            )
        await _write_batch(graph_store, vector_store, pending, vectors_by_text)


def _needing_texts(
    item: DiscoveredRelation,
    state: Mapping[str, Any],
    vector_store: VectorStore | None,
) -> _Pending | None:
    """Return the texts of a relationship that need a write, or None when it has none.

    With no ``vector_store``, the vectors that the graph holds are kept. With one, the
    relationship lists ids, so a text is present when its id is listed as current.
    """
    needed = {
        relation_text_id(item.relation_id, text): text
        for texts in relation_view_texts(item).values()
        for text in texts
    }
    stored = state["texts"] or []
    if vector_store is None:
        known = vectors_of_stored_texts(stored)
        present = set(known)
    else:
        known = {}
        present = current_text_ids(stored)
    if len(stored) == len(needed) and present == set(needed):
        return None
    return _Pending(item, state, needed, present, known)


async def _write_batch(
    graph_store: GraphStore,
    vector_store: VectorStore | None,
    pending: Sequence[_Pending],
    vectors_by_text: Mapping[str, list[float]],
) -> None:
    """Write the texts of one batch and delete the records that it unlists.

    With ``vector_store``, the new records are written before the ids are listed. A
    relationship that the write skips keeps its old list, so the records that were
    written for it are deleted when nothing lists them.
    """
    rows: list[dict[str, Any]] = []
    records: list[VectorRecord] = []
    for entry in pending:
        texts: list[str] = []
        for text_id, text in entry.needed.items():
            if vector_store is None:
                vector = (
                    entry.known[text_id]
                    if text_id in entry.known
                    else vectors_by_text[text]
                )
                texts.append(stored_text(text_id, vector))
                continue
            texts.append(stored_text(text_id))
            if text_id not in entry.present:
                records.append(
                    VectorRecord(
                        id=text_id,
                        vector=vectors_by_text[text],
                        labels=[entry.item.relation_type],
                        text=text,
                    )
                )
        rows.append(
            {
                "source_id": entry.item.source.stored_id,
                "relation_id": entry.item.relation_id,
                "quotes": entry.state["quotes"],
                "before": [
                    stored.split(" ")[0] for stored in entry.state["texts"] or []
                ],
                "texts": texts,
            }
        )
    if vector_store is not None and records:
        await vector_store.upsert(VectorKind.RELATION, records)
    written = {
        str(row["relation_id"])
        for row in await graph_store.execute_write(
            set_relation_texts_query(), {"relation_texts": rows}
        )
    }
    if vector_store is None:
        return
    unlisted: list[UUID] = []
    for entry in pending:
        if entry.item.relation_id in written:
            unlisted.extend(
                listed_text_ids(entry.state["texts"] or []) - set(entry.needed)
            )
        else:
            unlisted.extend(
                text_id for text_id in entry.needed if text_id not in entry.present
            )
    await delete_unlisted_relation_texts(graph_store, vector_store, unlisted)


async def listed_relation_text_ids(
    graph_store: GraphStore, entity_ids: Collection[UUID]
) -> list[UUID]:
    """Return every text id that a relationship at a matched group lists.

    The ids are read before a commit, so they are known after it even when the
    relationship is gone. Ids marked out of date are included.

    Args:
        graph_store: The graph that holds the relationships.
        entity_ids: Entities whose match groups are searched for relationship ends.

    Returns:
        The text ids, in ascending order.
    """
    member_ids = await _group_member_ids(graph_store, entity_ids)
    rows = await graph_store.execute_read(
        relation_texts_of_members_query(), {"member_ids": member_ids}
    )
    ids: set[UUID] = set()
    for row in rows:
        ids |= listed_text_ids(row["texts"])
    return sorted(ids)


async def mark_relation_texts_outdated(
    graph_store: GraphStore, text_ids: Collection[UUID]
) -> None:
    """Mark every stored text of the relationships that list one of ``text_ids``.

    The marked entries keep their ids and lose their vectors. Their ids are then not
    current, so ``delete_unlisted_relation_texts`` can remove their records.

    Args:
        graph_store: The graph that holds the relationships.
        text_ids: Text ids that the relationships list.
    """
    ids = [str(text_id) for text_id in text_ids]
    for start in range(0, len(ids), _MARKED_IDS_PER_BATCH):
        await graph_store.execute_write(
            mark_relation_texts_outdated_query(),
            {"text_ids": ids[start : start + _MARKED_IDS_PER_BATCH]},
        )


async def delete_unlisted_relation_texts(
    graph_store: GraphStore,
    vector_store: VectorStore,
    candidate_ids: Collection[UUID],
) -> int:
    """Delete the records of the candidates that no relationship lists as current.

    A candidate that a relationship lists as current stays, so a text that another
    refresh wrote in the meantime is not lost.

    Args:
        graph_store: The graph that holds the relationships.
        vector_store: The external store that holds the relation records.
        candidate_ids: Text ids that may be unlisted.

    Returns:
        The number of records deleted.
    """
    candidates = list(dict.fromkeys(candidate_ids))
    deleted = 0
    for start in range(0, len(candidates), _IDS_PER_BATCH):
        batch = candidates[start : start + _IDS_PER_BATCH]
        rows = await graph_store.execute_read(
            listed_relation_texts_query(),
            {"ids": [str(text_id) for text_id in batch]},
        )
        listed: set[UUID] = set()
        for row in rows:
            listed |= current_text_ids(row["texts"])
        unlisted = [text_id for text_id in batch if text_id not in listed]
        if unlisted:
            await vector_store.delete(VectorKind.RELATION, unlisted)
            deleted += len(unlisted)
    return deleted


async def repair_relation_vectors(
    graph_store: GraphStore,
    embedder: Embedder,
    schema: GraphSchema,
    vector_store: VectorStore,
    *,
    prune: bool = False,
) -> VectorRepairCounts:
    """Restore the relation records that the relationships list but the store lacks.

    A listed text without a record marks its relationship out of date, and the refresh
    makes its texts again. With ``prune``, the records that no relationship lists are
    deleted.

    Args:
        graph_store: The graph that holds the relationships.
        embedder: Embeds the texts that are missing.
        schema: The graph schema.
        vector_store: The external store that holds the relation records.
        prune: Delete the records that no relationship lists as current.

    Returns:
        The checked, missing, upserted and pruned counts. A failed refresh is a
        failure in the counts, and nothing is pruned then.
    """
    stored = await _store_ids(vector_store)
    rows = await graph_store.execute_read(all_relation_texts_query(), {})
    current: set[UUID] = set()
    for row in rows:
        current |= current_text_ids(row["texts"])
    missing = current - stored
    counts = VectorRepairCounts(checked=len(current), missing=len(missing))
    await mark_relation_texts_outdated(graph_store, missing)
    try:
        await _refresh(graph_store, embedder, schema, vector_store, ())
        counts.upserted = await _count_stored(vector_store, missing)
    except Exception as exc:  # noqa: BLE001
        trace_id, span_id = record_stage_failure(exc)
        counts.failures.append(
            StageFailure(
                item_id=",".join(str(text_id) for text_id in sorted(missing)),
                error_type=type(exc).__name__,
                error_message=str(exc),
                trace_id=trace_id,
                span_id=span_id,
            )
        )
        return counts
    if prune:
        counts.pruned = await delete_unlisted_relation_texts(
            graph_store, vector_store, stored - current
        )
    return counts


async def _store_ids(vector_store: VectorStore) -> set[UUID]:
    """Return every id in the relation collection of the external store."""
    ids: set[UUID] = set()
    after: UUID | None = None
    while True:
        page = await vector_store.list_ids(
            VectorKind.RELATION, after=after, limit=_IDS_PER_PAGE
        )
        ids.update(page)
        if len(page) < _IDS_PER_PAGE:
            return ids
        after = page[-1]


async def _count_stored(vector_store: VectorStore, ids: Collection[UUID]) -> int:
    """Return how many of the ids have a record in the relation collection."""
    found = 0
    candidates = list(ids)
    for start in range(0, len(candidates), _IDS_PER_BATCH):
        batch = candidates[start : start + _IDS_PER_BATCH]
        found += len(await vector_store.fetch(VectorKind.RELATION, batch))
    return found


async def _group_member_ids(
    graph_store: GraphStore, entity_ids: Collection[UUID]
) -> list[str]:
    """Return the stored ids of the entities in the match groups of ``entity_ids``."""
    rows = await graph_store.execute_read(
        entity_group_ids_query(),
        {"ids": [str(entity_id) for entity_id in entity_ids]},
    )
    ids: set[str] = set()
    for row in rows:
        ids.add(str(row["entity_id"]))
        ids.update(str(member) for member in row["member_ids"] or [])
        ids.update(str(member) for member in row["group_member_ids"] or [])
    return sorted(ids)
