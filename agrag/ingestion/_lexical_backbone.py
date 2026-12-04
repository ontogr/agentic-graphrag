"""Pure record construction for the Document/HAS_PART lexical backbone.

This module is internal. ``Graph.add`` and ``Graph.update`` call these
functions to turn already-built ``Document``/``Chunk`` objects into
``NodeRecord``/``RelationRecord`` writes. Nothing here touches ``GraphStore``.
"""

from datetime import UTC, datetime
from uuid import UUID

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.document import Document
from agrag.common.data_models.graph_record import NodeRecord, RelationRecord
from agrag.common.data_models.structure import HAS_PART
from agrag.ingestion.merge import next_chunk_id, part_edge_id


def distinct_documents(documents: list[Document]) -> list[Document]:
    """Return each document once, keeping first-occurrence order.

    Args:
        documents: The documents seen while chunking one ``add()`` call,
            possibly repeating the same document across batches.

    Returns:
        One entry per distinct stable document key.
    """
    seen: set[str] = set()
    unique_documents: list[Document] = []
    for document in documents:
        if document.resolved_document_key in seen:
            continue
        seen.add(document.resolved_document_key)
        unique_documents.append(document)
    return unique_documents


def build_document_record(document: Document) -> NodeRecord:
    """Return document as a GraphStore write record for its Document node."""
    return document.to_node_record()


def build_has_part_records(
    document_node_id: UUID, node_ids: list[UUID], *, version_id: str
) -> list[RelationRecord]:
    now = datetime.now(UTC).isoformat()
    return [
        RelationRecord(
            id=part_edge_id(document_node_id, node_id, version_id),
            type=HAS_PART,
            start_id=document_node_id,
            end_id=node_id,
            properties={
                "valid_at": now,
                "invalid_at": None,
                "version_id": version_id,
            },
        )
        for node_id in node_ids
    ]


def build_next_chunk_records(chunks: list[Chunk]) -> list[RelationRecord]:
    by_document: dict[UUID, list[Chunk]] = {}
    for chunk in chunks:
        by_document.setdefault(chunk.document_node_id, []).append(chunk)

    records: list[RelationRecord] = []
    for document_chunks in by_document.values():
        ordered = sorted(document_chunks, key=lambda chunk: chunk.index)
        for previous, current in zip(ordered, ordered[1:], strict=False):
            if previous.id is None or current.id is None:
                raise ValueError(
                    "Chunk.id must be set before building NEXT_CHUNK records."
                )
            records.append(
                RelationRecord(
                    id=next_chunk_id(previous.id, current.id),
                    type="NEXT_CHUNK",
                    start_id=previous.id,
                    end_id=current.id,
                    properties={},
                )
            )
    return records
