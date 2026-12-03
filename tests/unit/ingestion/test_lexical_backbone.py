"""Tests for the pure document dedupe and NEXT_CHUNK record helpers.

Every function here is pure: no GraphStore mocking, plain data in and
RelationRecord/NodeRecord out.
"""

import hashlib
from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.document import (
    Document,
    DocumentFamily,
    SourceFormat,
)
from agrag.common.data_models.provenance import TextProvenance
from agrag.ingestion._lexical_backbone import (
    build_next_chunk_records,
    distinct_documents,
)


def _doc(
    *, uri: str = "u", document_key: str | None = None, title: str = "t"
) -> Document:
    return Document(
        text="hello",
        title=title,
        uri=uri,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        # content_hash tracks uri so distinct uris also get distinct
        # resolved ids, matching what a real loader would produce.
        content_hash=uri,
        loader_name="text",
        char_count=5,
        line_count=1,
        document_key=document_key,
    )


def _chunk(
    document_id: UUID,
    text: str = "hello",
    index: int = 0,
    start: int = 0,
) -> Chunk:
    return Chunk(
        id=uuid4(),
        document_node_id=document_id,
        index=index,
        text=text,
        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        provenance=TextProvenance(char_start=start, char_end=start + len(text)),
    )


class TestDistinctDocuments:
    """distinct_documents dedupes by resolved_id, keeping first occurrence."""

    def test_deduplicates_by_resolved_id(self) -> None:
        """The same document appearing twice yields one entry."""
        first = _doc(document_key="shared", title="first")
        second = _doc(document_key="shared", title="second")
        result = distinct_documents([first, second])
        assert result == [first]
        assert result[0].title == "first"


class TestBuildNextChunkRecords:
    """build_next_chunk_records links adjacent chunks per document."""

    def test_chain_orders_sections_and_tables_within_each_document(self) -> None:
        """Each chain follows chunk order across sections and tables."""
        document_id = uuid4()
        chunks = [
            _chunk(document_id, f"c{i}", index=i).model_copy(
                update={"section_ids": [uuid4()]}
            )
            for i in range(4)
        ]
        chunks[2] = chunks[2].model_copy(update={"content_kind": "table"})
        isolated = _chunk(uuid4(), "other")

        records = build_next_chunk_records(
            [chunks[3], chunks[0], isolated, chunks[2], chunks[1]]
        )

        assert [(r.start_id, r.end_id) for r in records] == [
            (chunks[0].id, chunks[1].id),
            (chunks[1].id, chunks[2].id),
            (chunks[2].id, chunks[3].id),
        ]
        assert build_next_chunk_records([isolated, *chunks]) == records
        assert len({record.id for record in records}) == 3

    def test_rejects_unresolved_chunk_ids(self) -> None:
        """An unresolved adjacent chunk cannot produce a deterministic edge."""
        document_id = uuid4()
        chunk = _chunk(document_id, index=0).model_copy(update={"id": None})

        with pytest.raises(ValueError, match="Chunk.id"):
            build_next_chunk_records([chunk, _chunk(document_id, index=1)])
