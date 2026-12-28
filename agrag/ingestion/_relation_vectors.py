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
    OUT_OF_DATE_MARK,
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
) -> Exception | None:
    """Make and store the texts of the relationships that need them.

    A relationship needs texts when it stores none, when one of its entries is marked
    out of date, or when one of its ends is in the match group of an entity in
    ``entity_ids``. The texts that a relationship needs are compared with the stored
    ones, and a relationship with nothing to change is not written. Each text is
    embedded once for the call. A quote or a mark that was written after the read
    stays, and the next refresh handles it.

    With ``vector_store``, the vectors go into its relation collection, and the
    relationship lists their ids. A new id is listed as out of date before its record
    is written, so that a deletion finds every record although a later write fails.
    The texts that a relationship no longer lists are deleted from that collection.

    Args:
        graph_store: The graph that holds the relationships.
        embedder: Embeds the texts that are missing.
        schema: The graph schema. Its relation meanings are part of the texts.
        vector_store: The external vector store of the graph, or None.
        entity_ids: Entities whose match groups are also checked, because a shown
            name can change without a change to a group.

    Returns:
        The failure when one was logged and the rest of the call was skipped, else
        None. A failure is not raised, so the caller keeps its result. It is a
        ``PartialRelationWriteError`` when records were written that the graph could not
        list as current.
    """
    try:
        await _refresh(graph_store, embedder, schema, vector_store, entity_ids)
    except Exception as exc:
        _LOGGER.warning("Relation texts could not be refreshed", exc_info=True)
        return exc
    return None


class PartialRelationWriteError(Exception):
    """A write stopped between the external store and the graph listing.

    Attributes:
        text_ids: The ids that the write was adding or replacing. The graph still
            lists them, so a later refresh or cleanup handles their records.
    """

    def __init__(self, text_ids: Sequence[UUID], cause: Exception) -> None:
        """Keep the ids and name the failure."""
        super().__init__(f"relation records were not written: {cause}")
        self.text_ids = list(text_ids)

    def stage_failure(self) -> StageFailure:
        """Record the failure in the shape that write results report."""
        trace_id, span_id = record_stage_failure(self)
        return StageFailure(
            item_id=",".join(str(text_id) for text_id in self.text_ids),
            error_type=type(self).__name__,
            error_message=str(self),
            trace_id=trace_id,
            span_id=span_id,
        )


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
    """Write the texts of one batch and delete the records that it replaces.

    Raises:
        PartialRelationWriteError: A failure left the external store and the graph
            listing out of step for some ids.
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
        stored_entries = list(entry.state["texts"] or [])
        if vector_store is not None:
            # Replaced ids stay listed until their records are deleted.
            texts.extend(
                f"{OUT_OF_DATE_MARK}{text_id}"
                for text_id in sorted(
                    listed_text_ids(stored_entries) - set(entry.needed)
                )
            )
        rows.append(
            {
                "source_id": entry.item.source.stored_id,
                "relation_id": entry.item.relation_id,
                "quotes": entry.state["quotes"],
                "stored": stored_entries,
                "before": [stored.split(" ")[0] for stored in stored_entries],
                "texts": texts,
            }
        )
    if vector_store is None:
        await _set_texts(graph_store, rows)
        return
    changed = [record.id for record in records]
    for entry in pending:
        stored = entry.state["texts"] or []
        changed.extend(listed_text_ids(stored) - set(entry.needed))
    try:
        await _write_external(graph_store, vector_store, pending, rows, records)
    except Exception as exc:
        if not changed:
            raise
        raise PartialRelationWriteError(changed, exc) from exc


async def _write_external(
    graph_store: GraphStore,
    vector_store: VectorStore,
    pending: Sequence[_Pending],
    rows: list[dict[str, Any]],
    records: list[VectorRecord],
) -> None:
    """Write one batch to the external store and the graph.

    The new ids are listed as out of date, then their records are written, then
    the ids are listed as current. A relationship that changed in between is
    skipped. Replaced ids leave the listing after their records are deleted.
    """
    if records:
        records = await _list_before_writing(graph_store, rows, records)
        if records:
            await vector_store.upsert(VectorKind.RELATION, records)
    written = await _set_texts(graph_store, rows)
    if records:
        await _mark_missing_records(graph_store, vector_store, records)
    await delete_unlisted_relation_texts(
        graph_store, vector_store, _replaced_ids(pending, written)
    )
    cleared: list[dict[str, Any]] = []
    for row in rows:
        kept = [t for t in row["texts"] if not t.startswith(OUT_OF_DATE_MARK)]
        if row["relation_id"] in written and len(kept) < len(row["texts"]):
            cleared.append({**row, "before": row["texts"], "texts": kept})
    if cleared:
        await _set_texts(graph_store, cleared)


def _replaced_ids(pending: Sequence[_Pending], written: set[str]) -> list[UUID]:
    """Return the ids that a batch write no longer needs.

    A written relationship gives up its old texts. A skipped one gives up the texts
    that the batch made for it.
    """
    replaced: list[UUID] = []
    for entry in pending:
        if entry.item.relation_id in written:
            replaced.extend(
                listed_text_ids(entry.state["texts"] or []) - set(entry.needed)
            )
        else:
            replaced.extend(
                text_id for text_id in entry.needed if text_id not in entry.present
            )
    return replaced


async def _set_texts(
    graph_store: GraphStore, rows: Sequence[Mapping[str, Any]]
) -> set[str]:
    """Store the texts of the unchanged relationships and return their ids."""
    written = await graph_store.execute_write(
        set_relation_texts_query(), {"relation_texts": list(rows)}
    )
    return {str(row["relation_id"]) for row in written}


async def _list_before_writing(
    graph_store: GraphStore,
    rows: list[dict[str, Any]],
    records: Sequence[VectorRecord],
) -> list[VectorRecord]:
    """List the ids of new records as out of date, and keep the records to write.

    Each row of a relationship that gets records then expects the entries that this
    write leaves. A relationship that changed since it was read keeps its old list,
    and its records are not written.
    """
    new_ids = {str(record.id) for record in records}
    marks: list[dict[str, Any]] = []
    for row in rows:
        before = set(row["before"])
        added = [
            f"{OUT_OF_DATE_MARK}{text_id}"
            for text_id in row["texts"]
            if text_id in new_ids
            and not before & {text_id, f"{OUT_OF_DATE_MARK}{text_id}"}
        ]
        if added:
            marks.append({**row, "texts": [*row["stored"], *added]})
    written = await _set_texts(graph_store, marks) if marks else set()
    marked = {mark["relation_id"]: mark["texts"] for mark in marks}
    skipped: set[str] = set()
    for row in rows:
        relation_id = row["relation_id"]
        if relation_id in written:
            row["before"] = [entry.split(" ")[0] for entry in marked[relation_id]]
        elif relation_id in marked:
            skipped.update(row["texts"])
    return [record for record in records if str(record.id) not in skipped]


async def _mark_missing_records(
    graph_store: GraphStore,
    vector_store: VectorStore,
    records: Sequence[VectorRecord],
) -> None:
    """Mark the relationships of listed records that the store no longer holds.

    A cleanup that read the graph before the records were listed may delete them.
    """
    record_ids = [record.id for record in records]
    found = await vector_store.fetch(VectorKind.RELATION, record_ids)
    await mark_relation_texts_outdated(graph_store, set(record_ids) - set(found))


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

    A candidate that a relationship lists as current stays. A candidate that another
    refresh listed during the deletion is marked out of date, so that the next
    refresh writes its record again.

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
        listed = await _current_among(graph_store, batch)
        unlisted = [text_id for text_id in batch if text_id not in listed]
        if unlisted:
            await vector_store.delete(VectorKind.RELATION, unlisted)
            deleted += len(unlisted)
            await mark_relation_texts_outdated(
                graph_store, await _current_among(graph_store, unlisted)
            )
    return deleted


async def _current_among(
    graph_store: GraphStore, text_ids: Sequence[UUID]
) -> set[UUID]:
    """Return the ids among ``text_ids`` that a relationship lists as current."""
    rows = await graph_store.execute_read(
        listed_relation_texts_query(), {"ids": [str(text_id) for text_id in text_ids]}
    )
    current: set[UUID] = set()
    for row in rows:
        current |= current_text_ids(row["texts"])
    return current & set(text_ids)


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
    makes its texts again. It also makes the texts of relationships that store none or
    hold entries that are out of date. With ``prune``, the records that no
    relationship lists are deleted.

    Args:
        graph_store: The graph that holds the relationships.
        embedder: Embeds the texts that are missing.
        schema: The graph schema.
        vector_store: The external store that holds the relation records.
        prune: Delete the records that no relationship lists as current.

    Returns:
        The checked, missing, upserted and pruned counts. ``missing`` counts the texts
        that had no current record when the repair began, whether the store lacked
        the record or the graph did not list the text. After a failed refresh the
        counts hold only the texts that are known by then, the failure is in the
        counts, and nothing is pruned.
    """
    stored = await _store_ids(vector_store)
    listed, current = await _all_texts(graph_store)
    healthy = current & stored
    await mark_relation_texts_outdated(graph_store, current - stored)
    failure: Exception | None = None
    try:
        await _refresh(graph_store, embedder, schema, vector_store, ())
    except Exception as exc:  # noqa: BLE001
        failure = exc
    _, after = await _all_texts(graph_store)
    # After a failure, a listed text that was not made again is still missing.
    checked = after if failure is None else after | listed
    missing = checked - healthy
    counts = VectorRepairCounts(checked=len(checked), missing=len(missing))
    counts.upserted = await _count_stored(vector_store, after - healthy)
    if failure is not None:
        trace_id, span_id = record_stage_failure(failure)
        counts.failures.append(
            StageFailure(
                item_id=",".join(str(text_id) for text_id in sorted(missing)),
                error_type=type(failure).__name__,
                error_message=str(failure),
                trace_id=trace_id,
                span_id=span_id,
            )
        )
        return counts
    if prune:
        counts.pruned = await delete_unlisted_relation_texts(
            graph_store, vector_store, stored - after
        )
    return counts


async def _all_texts(graph_store: GraphStore) -> tuple[set[UUID], set[UUID]]:
    """Return every text id that relationships list, and those listed as current."""
    rows = await graph_store.execute_read(all_relation_texts_query(), {})
    listed: set[UUID] = set()
    current: set[UUID] = set()
    for row in rows:
        listed |= listed_text_ids(row["texts"])
        current |= current_text_ids(row["texts"])
    return listed, current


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
