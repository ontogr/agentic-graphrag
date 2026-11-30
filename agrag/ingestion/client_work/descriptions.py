"""List and apply client-written description summaries."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from agrag.common.data_models.client_enrichment import (
    ItemOutcome,
    ItemStatus,
    PendingItem,
)
from agrag.common.data_models.vector_record import VectorKind, VectorTarget
from agrag.common.fingerprint import fingerprint_of
from agrag.cypher.client_enrichment import (
    apply_description_summary_query,
    description_sources_by_id_query,
    pending_description_entities_query,
)
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.ingestion.vector_sync import VectorSync


class DescriptionResult(BaseModel):
    """A client summary of one entity's distinct source descriptions."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=2000)


def _outcome(item_id: str, status: ItemStatus, error: str = "") -> ItemOutcome:
    """Build one apply outcome."""
    return {"item_id": item_id, "status": status, "error": error}


def _version(entity_id: str, sources: list[str]) -> str:
    """Hash the inputs a summary is written from."""
    return fingerprint_of({"entity_id": entity_id, "description_sources": sources})


async def list_pending_descriptions(
    graph_store: GraphStore, *, limit: int
) -> list[PendingItem]:
    """List entities whose joined description awaits a client summary.

    Args:
        graph_store: Store to read.
        limit: Maximum number of entities to return.

    Returns:
        Items ordered by entity id, each carrying its distinct source texts.
    """
    rows = await graph_store.execute_read(
        pending_description_entities_query(), {"limit": limit}
    )
    items: list[PendingItem] = []
    for row in rows:
        entity_id = str(row["entity_id"])
        sources = [str(value) for value in row.get("description_sources") or []]
        items.append(
            {
                "item_id": entity_id,
                "content_version": _version(entity_id, sources),
                "input": {
                    "entity_id": entity_id,
                    "name": str(row.get("name") or ""),
                    "description_sources": sources,
                },
            }
        )
    return items


async def _mirror_committed(
    vector_sync: VectorSync | None, target: VectorTarget
) -> None:
    """Re-embed one committed entity in the external store when one is set."""
    if vector_sync is None:
        return
    failures = await vector_sync.sync_committed([target])
    if failures:
        raise RuntimeError(f"external vector sync failed: {failures[0].error_message}")


async def apply_description_summary(  # noqa: PLR0911
    graph_store: GraphStore,
    *,
    item_id: str,
    content_version: str,
    output: object,
    embedder: Embedder,
    vector_sync: VectorSync | None = None,
) -> ItemOutcome:
    """Apply a summary against its exact sources, then re-embed the entity.

    Args:
        graph_store: Store holding the entity.
        item_id: Entity id.
        content_version: Version the client saw when it listed the item.
        output: The client's result, validated here before any write.
        embedder: Local embedder used for the refreshed embedding text.
        vector_sync: Mirrors the applied summary into the external vector store
            when set.

    Returns:
        The durable outcome for this item.
    """
    try:
        UUID(item_id)
    except ValueError:
        return _outcome(item_id, ItemStatus.NOT_FOUND, "unknown entity id")
    try:
        result = DescriptionResult.model_validate(output)
    except Exception as exc:  # noqa: BLE001
        return _outcome(
            item_id,
            ItemStatus.FAILED,
            f"description must be 1 to 2000 characters: {exc}",
        )

    rows = await graph_store.execute_read(
        description_sources_by_id_query(), {"entity_id": item_id}
    )
    if not rows:
        return _outcome(item_id, ItemStatus.NOT_FOUND, "the entity no longer exists")
    row = rows[0]
    sources = [str(value) for value in row.get("sources") or []]
    if _version(item_id, sources) != content_version:
        return _outcome(item_id, ItemStatus.STALE, "the source descriptions changed")

    if row["state"] == "summarized":
        if row["description"] == result.description:
            await _mirror_committed(
                vector_sync, VectorTarget(kind=VectorKind.ENTITY, id=UUID(item_id))
            )
            return _outcome(item_id, ItemStatus.UNCHANGED)
        return _outcome(
            item_id,
            ItemStatus.FAILED,
            "this entity already has a different summary",
        )

    entities = await load_entities(graph_store, [UUID(item_id)])
    entity = entities.get(UUID(item_id))
    if entity is None:
        return _outcome(item_id, ItemStatus.NOT_FOUND, "the entity no longer exists")
    summarized = entity.model_copy(
        update={"properties": {**entity.properties, "description": result.description}}
    )
    try:
        vector = await embedder.embed_one(summarized.embedding_text)
    except Exception as exc:  # noqa: BLE001
        return _outcome(item_id, ItemStatus.FAILED, f"embedding failed: {exc}")

    written = await graph_store.execute_write(
        apply_description_summary_query(graph_store.vector_value("$vector")),
        {
            "entity_id": item_id,
            "expected_sources": sources,
            "description": result.description,
            "vector": vector,
        },
    )
    if not written or not written[0].get("updated"):
        return _outcome(
            item_id, ItemStatus.STALE, "the summary was applied concurrently"
        )
    await _mirror_committed(
        vector_sync, VectorTarget(kind=VectorKind.ENTITY, id=UUID(item_id))
    )
    return _outcome(item_id, ItemStatus.APPLIED)
