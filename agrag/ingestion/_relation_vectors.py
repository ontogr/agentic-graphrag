"""Store the texts of relationships in the graph and keep them current.

The graph search compares each relationship with the question through its texts:
the names of its ends, the same names with their types, the schema meaning of the
type, and each quote. This module makes the texts that are missing and writes them
on the relationship, so a search reads them instead of embedding them again.
"""

import logging
from collections.abc import Collection
from uuid import UUID

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.relation import (
    relation_text_id,
    stored_text,
    vectors_of_stored_texts,
)
from agrag.cypher.discovery import relations_needing_texts_query
from agrag.cypher.entity_groups import entity_group_ids_query
from agrag.cypher.relations import set_relation_texts_query
from agrag.embedding.base import Embedder
from agrag.evidence._shared import ResolvedScope
from agrag.evidence.discovery import read_relations, relation_view_texts
from agrag.graphdb.base import GraphStore
from agrag.vectordb.base import VectorStore


_LOGGER = logging.getLogger(__name__)
# Relationships that are read, embedded and written together. A failure keeps the
# batches that were already written.
_RELATIONS_PER_BATCH = 64


async def refresh_relation_vectors(
    graph_store: GraphStore,
    embedder: Embedder,
    schema: GraphSchema,
    *,
    vector_store: VectorStore | None,
    entity_ids: Collection[UUID] | None = None,
) -> None:
    """Make and store the texts of the relationships that need them.

    A relationship needs texts when it stores none, when one of its entries is out of
    date, or when one of its ends is in the match group of an entity in
    ``entity_ids``. The texts that a relationship needs are compared with the stored
    ones, and a relationship with nothing to change is not written. Each text is
    embedded once for the call. A quote that changed after the read leaves the
    relationship out of date, and the next refresh makes its texts again.

    Nothing is stored when ``vector_store`` is given, because the search then embeds
    the relation texts itself. A failure is logged as a warning and not raised, so
    the caller keeps its result.

    Args:
        graph_store: The graph that holds the relationships.
        embedder: Embeds the texts that the graph does not store.
        schema: The graph schema. Its relation meanings are part of the texts.
        vector_store: The external vector store of the graph, or None.
        entity_ids: The entities whose match groups are checked. None checks every
            relationship of the graph. An empty collection checks only the
            relationships that need texts.
    """
    if vector_store is not None:
        return
    try:
        await _refresh(graph_store, embedder, schema, entity_ids)
    except Exception:
        _LOGGER.warning("Relation texts could not be refreshed", exc_info=True)


async def _refresh(
    graph_store: GraphStore,
    embedder: Embedder,
    schema: GraphSchema,
    entity_ids: Collection[UUID] | None,
) -> None:
    """Refresh the relationships of the call, batch by batch."""
    group_ids = (
        await _group_member_ids(graph_store, entity_ids)
        if entity_ids is not None
        else []
    )
    candidates = await graph_store.execute_read(
        relations_needing_texts_query(),
        {
            "relation_types": [relation.label for relation in schema.relations],
            "scope_ids": [],
            "all_documents": True,
            "all_relations": entity_ids is None,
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
        pending = []
        for item in relations[start : start + _RELATIONS_PER_BATCH]:
            state = read[item.relation_id]
            needed = {
                relation_text_id(item.relation_id, text): text
                for texts in relation_view_texts(item).values()
                for text in texts
            }
            stored = state["texts"] or []
            known = vectors_of_stored_texts(stored)
            if len(stored) == len(needed) and known.keys() == needed.keys():
                continue
            pending.append((item, state, needed, known))
        missing = list(
            dict.fromkeys(
                text
                for _, _, needed, known in pending
                for text_id, text in needed.items()
                if text_id not in known and text not in vectors_by_text
            )
        )
        if missing:
            vectors_by_text.update(
                zip(missing, await embedder.embed(missing), strict=True)
            )
        rows = [
            {
                "source_id": item.source.stored_id,
                "relation_id": item.relation_id,
                "quotes": state["quotes"],
                "texts": [
                    stored_text(
                        text_id,
                        known[text_id] if text_id in known else vectors_by_text[text],
                    )
                    for text_id, text in needed.items()
                ],
            }
            for item, state, needed, known in pending
        ]
        if rows:
            await graph_store.execute_write(
                set_relation_texts_query(), {"relation_texts": rows}
            )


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
